"""InMemorySandboxExecutor — mock sandbox backend (E1 + E2).

Replaces the Docker-based ephemeral container execution with an
in-memory executor suitable for testing, ``mas-lab`` benchmarks, and
local development.

Features:
- Full ``SandboxContract`` implementation
- Lifecycle phase tracking (E2): CREATED → READY → RUNNING → PAUSED → STOPPED → DESTROYED
- Command execution simulation via a pluggable handler
- Access log for audit
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from mas.runtime.contracts.sandbox_contract import (
    SandboxContract,
    SandboxPolicy,
    SandboxViolation,
)


# ===================================================================
# E2: Sandbox lifecycle phases
# ===================================================================


class SandboxPhase(str, Enum):
    """Sandbox lifecycle phase (E2).

    State machine::

        CREATED → READY → RUNNING → PAUSED → RUNNING (resume)
                                   → STOPPED → DESTROYED
                          RUNNING → STOPPED
                          READY   → DESTROYED (skip start)
    """
    CREATED   = "created"
    READY     = "ready"
    RUNNING   = "running"
    PAUSED    = "paused"
    STOPPED   = "stopped"
    DESTROYED = "destroyed"


# Valid transitions
_VALID_TRANSITIONS: dict[SandboxPhase, set[SandboxPhase]] = {
    SandboxPhase.CREATED:   {SandboxPhase.READY, SandboxPhase.DESTROYED},
    SandboxPhase.READY:     {SandboxPhase.RUNNING, SandboxPhase.DESTROYED},
    SandboxPhase.RUNNING:   {SandboxPhase.PAUSED, SandboxPhase.STOPPED},
    SandboxPhase.PAUSED:    {SandboxPhase.RUNNING, SandboxPhase.STOPPED},
    SandboxPhase.STOPPED:   {SandboxPhase.DESTROYED},
    SandboxPhase.DESTROYED: set(),
}


@dataclass
class SandboxEvent:
    """Record of a lifecycle or access event."""
    timestamp: float
    event_type: str          # lifecycle | path_check | cmd_check | net_check
    detail: Dict[str, Any] = field(default_factory=dict)


# ===================================================================
# E1: InMemorySandboxExecutor
# ===================================================================


class InMemorySandboxExecutor(SandboxContract):
    """In-memory sandbox executor — testing and local development.

    Provides full ``SandboxContract`` compliance with an
    in-memory filesystem simulation and lifecycle phase tracking.

    Parameters
    ----------
    policy:
        The sandbox policy to enforce. Defaults to ``SandboxPolicy.copilot()``.
    command_handler:
        Optional callback ``(cmd: str) -> str`` for simulating command execution.
        Defaults to returning a placeholder string.
    """

    plugin_id: str = "sandbox:in_memory@v1"

    def __init__(
        self,
        policy: Optional[SandboxPolicy] = None,
        command_handler: Optional[Callable[[str], str]] = None,
    ) -> None:
        self._policy = policy or SandboxPolicy.copilot()
        self._phase = SandboxPhase.CREATED
        self._event_log: List[SandboxEvent] = []
        self._fs: Dict[str, str] = {}        # virtual filesystem
        self._command_handler = command_handler or (lambda cmd: f"[mock] {cmd}")
        self._created_at = time.time()
        self._transition(SandboxPhase.READY)

    # ----------------------------------------------------------------
    # Lifecycle (E2)
    # ----------------------------------------------------------------

    @property
    def phase(self) -> SandboxPhase:
        return self._phase

    @property
    def event_log(self) -> List[SandboxEvent]:
        return list(self._event_log)

    def start(self) -> None:
        """Transition READY → RUNNING."""
        self._transition(SandboxPhase.RUNNING)

    def pause(self) -> None:
        """Transition RUNNING → PAUSED."""
        self._transition(SandboxPhase.PAUSED)

    def resume(self) -> None:
        """Transition PAUSED → RUNNING."""
        self._transition(SandboxPhase.RUNNING)

    def stop(self) -> None:
        """Transition RUNNING|PAUSED → STOPPED."""
        self._transition(SandboxPhase.STOPPED)

    def destroy(self) -> None:
        """Transition to DESTROYED — cleanup."""
        self._transition(SandboxPhase.DESTROYED)
        self._fs.clear()

    def _transition(self, target: SandboxPhase) -> None:
        valid = _VALID_TRANSITIONS.get(self._phase, set())
        if target not in valid:
            raise RuntimeError(
                f"Invalid sandbox transition: {self._phase.value} → {target.value}. "
                f"Valid targets: {sorted(t.value for t in valid)}"
            )
        self._record("lifecycle", {"from": self._phase.value, "to": target.value})
        self._phase = target

    # ----------------------------------------------------------------
    # SandboxContract interface
    # ----------------------------------------------------------------

    def get_policy(self) -> SandboxPolicy:
        return self._policy

    def check_path(self, path: str, mode: str = "read") -> bool:
        self._record("path_check", {"path": path, "mode": mode})

        if self._policy.isolation == "COPILOT":
            return True

        # root_jail enforcement
        if self._policy.root_jail:
            import os.path
            abs_path = os.path.abspath(path)
            jail = os.path.abspath(self._policy.root_jail)
            if not abs_path.startswith(jail + os.sep) and abs_path != jail:
                return self._handle_violation(
                    f"Path {path} is outside root_jail {jail}",
                    tool="filesystem",
                )

        # write check
        if mode == "write" and self._policy.writable_root:
            import os.path
            abs_path = os.path.abspath(path)
            writable = os.path.abspath(self._policy.writable_root)
            if not abs_path.startswith(writable + os.sep) and abs_path != writable:
                return self._handle_violation(
                    f"Write to {path} denied — outside writable_root {writable}",
                    tool="filesystem",
                )

        return True

    def check_command(self, command: str) -> bool:
        self._record("cmd_check", {"command": command})
        if self._policy.isolation == "ISOLATED":
            return self._handle_violation(
                "Command execution blocked in ISOLATED mode",
                tool="shell",
            )
        return True

    def check_network(self, host: str, port: Optional[int] = None) -> bool:
        self._record("net_check", {"host": host, "port": port})

        if self._policy.egress_allow is None:
            return True  # unrestricted

        _port = port or 443
        for rule in self._policy.egress_allow:
            if (rule.host == "*" or rule.host == host) and (
                rule.port is None or rule.port == _port
            ):
                return True

        return self._handle_violation(
            f"Network access to {host}:{_port} not in egress allowlist",
            tool="network",
        )

    def on_pre_tool_call(
        self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any
    ) -> Optional[Dict[str, Any]]:
        """Enforce sandbox policy on tool calls.

        Inspects known tool argument patterns and checks
        path / command / network as appropriate.
        """
        # Check filesystem tools
        path = arguments.get("path") or arguments.get("file_path")
        if path:
            mode = "write" if "write" in tool_name.lower() else "read"
            if not self.check_path(str(path), mode):
                return {"sandbox_blocked": True, "reason": f"Path denied: {path}"}

        # Check shell tools
        command = arguments.get("command") or arguments.get("cmd")
        if command:
            if not self.check_command(str(command)):
                return {"sandbox_blocked": True, "reason": f"Command denied: {command}"}

        return None  # proceed

    # ----------------------------------------------------------------
    # Virtual filesystem (for testing)
    # ----------------------------------------------------------------

    def write_file(self, path: str, content: str) -> None:
        """Write a file to the virtual filesystem."""
        self.check_path(path, mode="write")
        self._fs[path] = content

    def read_file(self, path: str) -> Optional[str]:
        """Read from the virtual filesystem."""
        self.check_path(path, mode="read")
        return self._fs.get(path)

    def execute_command(self, command: str) -> str:
        """Execute a command via the pluggable handler."""
        self.check_command(command)
        return self._command_handler(command)

    # ----------------------------------------------------------------
    # Internal helpers
    # ----------------------------------------------------------------

    def _handle_violation(self, reason: str, tool: str = "") -> bool:
        if self._policy.on_violation == "raise":
            raise SandboxViolation(reason=reason, tool=tool)
        # "deny" or "warn" — return False
        return False

    def _record(self, event_type: str, detail: Dict[str, Any]) -> None:
        self._event_log.append(SandboxEvent(
            timestamp=time.time(),
            event_type=event_type,
            detail=detail,
        ))

    def lifecycle_summary(self) -> Dict[str, Any]:
        """Export lifecycle summary for evidence."""
        transitions = [
            e for e in self._event_log if e.event_type == "lifecycle"
        ]
        return {
            "current_phase": self._phase.value,
            "transition_count": len(transitions),
            "transitions": [
                {"from": t.detail["from"], "to": t.detail["to"]}
                for t in transitions
            ],
            "total_events": len(self._event_log),
            "fs_file_count": len(self._fs),
        }

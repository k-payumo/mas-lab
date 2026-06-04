"""Sandbox Contract — isolation policy declaration and enforcement boundary.

Paper reference: §C1 (Authorization Bypass), §C5 (Deadlock prevention via
resource scoping), and the new §8 (Isolation Envelope).

Framing
-------
The *sandbox* answers the question: **what is the agent allowed to touch?**
This is orthogonal to *what the LLM is allowed to ask for* (Mealy machine).
The sandbox operates one layer below: even if the Mealy machine permits a tool
call, the sandbox can still deny it because the requested path is outside the
workspace root, the network target is not in the egress allowlist, or the
isolation mode prohibits writes.

Three isolation modes
---------------------
``ISOLATED``
    Full namespace isolation (intended for Linux ``clone(CLONE_NEWPID |
    CLONE_NEWNET | CLONE_NEWNS)`` + OverlayFS).  Python-level enforcement:
    absolute path jail, no network, readonly base + ephemeral writable layer.
    Use case: PR agent running unsupervised in its own Git worktree branch.

``OVERLAY``
    Unprivileged overlay — agent can read the full workspace but writes land in
    a separate ephemeral layer (tmpfs or a named directory).  Network allowed
    only on the explicit egress allowlist.  Use case: code review agent that
    comments but must not modify production files.

``COPILOT``
    Human-in-the-loop collaborative mode.  Path and network restrictions are
    documented but not enforced at Python level (HITL enforces at the semantic
    level via HITLPlugin).  The sandbox still records all access attempts for
    audit.  Use case: pair-programming assistant where the user confirms each
    write.

Hook integration
----------------
``SandboxPlugin.on_pre_tool_call`` is the enforcement chokepoint.  Before any
``FilesystemTool``, ``ShellTool``, or network tool executes, the sandbox
validates the arguments against the policy.  Denied calls raise
``SandboxViolation`` (policy=="raise") or return a structured deny response.
"""
from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.base import (  # noqa: F401
    BasePlugin,  # L3->L3
    GovernanceContract,
    PolicyViolation,
    Cardinality,
)

# ---------------------------------------------------------------------------
# Enums and data types
# ---------------------------------------------------------------------------

class IsolationLevel(str, Enum):
    """Isolation operating mode.

    Use as a key in OASF flavour overlays::

        sandbox:
          isolation: OVERLAY
          root_jail: /workspace/pr-branch-42
          egress_allow: ["api.github.com:443", "pypi.org:443"]
    """
    ISOLATED = "ISOLATED"   # full namespace / container
    OVERLAY  = "OVERLAY"    # read-only base + ephemeral writes
    COPILOT  = "COPILOT"    # permissive + HITL semantic gate


@dataclass
class EgressRule:
    """Single egress network rule."""
    host: str                        # exact host or '*' wildcard
    port: Optional[int] = None       # None = any port
    protocol: str = "tcp"            # tcp | udp


@dataclass
class SandboxPolicy:
    """Declarative isolation policy document.

    Constructed from flavour YAML and passed to ``SandboxPlugin``.

    Args:
        isolation:     Isolation level (ISOLATED / OVERLAY / COPILOT).
        root_jail:     Absolute path that the agent may not escape.
                       ``None`` means unrestricted (COPILOT default).
        writable_root: Directory where writes are allowed.
                       Under OVERLAY, writes are redirected here.
                       Must be inside or equal to root_jail.
        readonly_paths: Additional path prefixes that are always read-only
                        even within ``root_jail``.
        egress_allow:  Allowlist of (host, port) pairs for outbound net.
                       Empty list = no network.  ``None`` = unrestricted.
        blocked_env_vars: Environment variable names the agent may not read.
        max_file_size_bytes: Ceiling on single-file read/write size.
        on_violation:  "raise" | "deny" | "warn".
    """
    isolation: IsolationLevel = IsolationLevel.COPILOT
    root_jail: Optional[str] = None
    writable_root: Optional[str] = None
    readonly_paths: List[str] = field(default_factory=list)
    egress_allow: Optional[List[EgressRule]] = None
    blocked_env_vars: List[str] = field(default_factory=lambda: [
        "AWS_SECRET_ACCESS_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "DATABASE_URL",
    ])
    max_file_size_bytes: int = 10 * 1024 * 1024  # 10 MiB
    on_violation: str = "raise"  # "raise" | "deny" | "warn"

    # ---- convenience constructors ----------------------------------------

    @classmethod
    def isolated(cls, root_jail: str, writable_root: Optional[str] = None) -> "SandboxPolicy":
        """Full isolation: agent locked to root_jail, no network."""
        return cls(
            isolation=IsolationLevel.ISOLATED,
            root_jail=root_jail,
            writable_root=writable_root or root_jail,
            egress_allow=[],           # no network by default
            on_violation="raise",
        )

    @classmethod
    def overlay(cls, root_jail: str, writable_root: str,
                egress_allow: Optional[List[EgressRule]] = None) -> "SandboxPolicy":
        """Overlay mode: read anywhere inside root_jail, write only to writable_root."""
        return cls(
            isolation=IsolationLevel.OVERLAY,
            root_jail=root_jail,
            writable_root=writable_root,
            egress_allow=egress_allow or [],
            on_violation="raise",
        )

    @classmethod
    def copilot(cls) -> "SandboxPolicy":
        """Permissive copilot mode — logs but does not block."""
        return cls(isolation=IsolationLevel.COPILOT, on_violation="warn")


class SandboxViolation(PermissionError):
    """Raised when a sandbox policy is violated and on_violation=='raise'."""
    def __init__(self, reason: str, tool: str = "", detail: str = "") -> None:
        self.reason = reason
        self.tool = tool
        self.detail = detail
        super().__init__(f"[sandbox] {reason}" + (f": {detail}" if detail else ""))


# ---------------------------------------------------------------------------
# Abstract contract
# ---------------------------------------------------------------------------

class SandboxContract(GovernanceContract, BasePlugin):
    """Abstract sandbox isolation contract.  Taxonomy: GovernanceContract.

    Enforces SPATIAL CONSTRAINTS on what the agent may touch (filesystem
    paths, shell commands, network targets).  Orthogonal to Petri net
    flow control — sandbox is about access scope, not throughput.

    Registered as ``"sandbox"`` in ContractRegistry (auto-registration via
    ``GovernanceContract.__init_subclass__``).

    Implementors must override ``check_path``, ``check_command``,
    ``check_network``, and ``get_policy``.

    Concrete implementation → ``mas.runtime.plugins.sandbox_plugin.SandboxPlugin``.

    Hooks consumed by the runtime
    ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
    ``on_pre_tool_call(tool_name, arguments)``
        Inspects path/command/network arguments from known tools
        (``read_file``, ``write_file``, ``run_command``, HTTP tools) and
        calls the appropriate ``check_*`` method.  Unknown tools are passed
        through (open world assumption; restrict via Mealy allowlist).
    """

    contract_id = "sandbox"
    cardinality = Cardinality.AT_MOST_ONE

    @abstractmethod
    def get_policy(self) -> SandboxPolicy:
        """Return the active sandboxing policy."""

    @abstractmethod
    def check_path(self, path: str, mode: str = "read") -> bool:
        """Return True if access to path is permitted.

        Args:
            path: Filesystem path as provided to the tool (may be relative).
            mode: ``"read"`` or ``"write"``.
        Raises:
            SandboxViolation if policy==``"raise"`` and access is denied.
        """

    @abstractmethod
    def check_command(self, command: str) -> bool:
        """Return True if the shell command is permitted.

        Raises:
            SandboxViolation if policy==``"raise"`` and command is blocked.
        """

    @abstractmethod
    def check_network(self, host: str, port: Optional[int] = None) -> bool:
        """Return True if an outbound connection is permitted.

        Raises:
            SandboxViolation if policy==``"raise"`` and egress is denied.
        """

    @abstractmethod
    def on_pre_tool_call(
        self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any
    ) -> Optional[Dict[str, Any]]:
        """Enforce sandbox policy for all tool calls.

        Returns:
            ``None`` to proceed, or a deny dict
            ``{"sandbox_blocked": True, "reason": str}`` (when policy==``"deny"``).
        Raises:
            SandboxViolation when policy==``"raise"``.
        """

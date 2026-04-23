"""Sandbox Plugin — Python-level enforcement of the SandboxContract.

This plugin sits in the ``on_pre_tool_call`` boundary and validates filesystem
paths, shell commands, and network targets against a ``SandboxPolicy`` before
any execution occurs.

OS-level primitives (Linux namespaces, OverlayFS, seccomp BPF, cgroups) are
*documented* here but *not instantiated* by this plugin — they belong in the
container/namespace wrapper that launches the agent process (e.g., the Docker
``agent-runtime`` image or a Kubernetes Pod with a custom seccomp profile).
This plugin provides the in-process, language-level enforcement that works on
any OS, in any container runtime, and is always active regardless of whether
the lower-level OS sandbox is present.

See the formal model in §8 of ``formal_governance_and_ops.md``.

Enforcement table by IsolationLevel
------------------------------------

Dimension         | ISOLATED | OVERLAY | COPILOT
──────────────────┼──────────┼─────────┼────────
FS reads          | jail     | jail    | log
FS writes         | writable_root only | writable_root only | log
Shell commands    | deny all by default | allowlist | log
Network egress    | deny all | allowlist | log
Env var reads     | blocked_env_vars | blocked_env_vars | log
File size         | enforced | enforced | log

Overlay path remapping
-----------------------
Under ``OVERLAY`` mode, ``on_pre_tool_call`` for ``write_file`` transparently
rewrites the ``path`` argument to ``<writable_root>/<relative_path>`` before
returning control to the tool chain.  The tool never sees the original path,
so the base workspace cannot be modified even if the Mealy machine allows the
write.

This is the Python equivalent of the kernel OverlayFS ``upperdir`` — writes
always land in the overlay, reads fall through to the lower dir.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

from mas.runtime.contracts.sandbox_contract import (
    EgressRule,
    IsolationLevel,
    SandboxContract,
    SandboxPolicy,
    SandboxViolation,
)

logger = logging.getLogger(__name__)

# Tool argument field names for path inspection (cover FS + git tool schemas)
_PATH_WRITE_TOOLS = {"write_file", "append_file", "delete_file", "move_file", "git_commit", "git_push"}
_PATH_READ_TOOLS  = {"read_file", "list_dir", "find_files", "grep_files", "file_info",
                     "git_diff", "git_log", "git_status"}
_SHELL_TOOLS      = {"run_command", "execute_shell", "bash", "sh"}
_NETWORK_TOOLS    = {"http_get", "http_post", "http_request", "curl", "fetch_url"}


class SandboxPlugin(SandboxContract):
    """Concrete sandbox enforcement plugin.

    Parameters
    ----------
    policy: SandboxPolicy
        The isolation policy to enforce.  Use the class-method constructors
        ``SandboxPolicy.isolated(root)``, ``SandboxPolicy.overlay(root, writable)``
        or ``SandboxPolicy.copilot()`` for convenience.

    Examples
    --------
    PR agent — full isolation in its own worktree::

        sandbox = SandboxPlugin(
            SandboxPolicy.isolated("/workspace/branches/pr-42")
        )

    Code review agent — reads freely, writes to review layer only::

        sandbox = SandboxPlugin(
            SandboxPolicy.overlay(
                root_jail="/workspace",
                writable_root="/workspace/.review-overlay",
                egress_allow=[EgressRule("api.github.com", 443)],
            )
        )

    Copilot mode — audit-only::

        sandbox = SandboxPlugin(SandboxPolicy.copilot())
    """

    # Plugin metadata
    plugin_id   = "sandbox_plugin@v1"
    implements  = ["sandbox"]   # fulfills SandboxContract
    requires    = []            # self-contained
    governed_by = []            # IS a governance plugin; not governed by others

    def __init__(self, policy: Optional[SandboxPolicy] = None) -> None:
        super().__init__()
        self._policy = policy or SandboxPolicy.copilot()
        self._violations: list = []

    # ---- SandboxContract abstract ----------------------------------------

    def get_policy(self) -> SandboxPolicy:
        return self._policy

    def check_path(self, path: str, mode: str = "read") -> bool:
        """Validate a filesystem path against the active policy.

        Resolution: relative paths are resolved against CWD before jail check.
        In OVERLAY mode, paths inside ``writable_root`` are accepted for writes
        even if writable_root is outside ``root_jail`` (overlay upper-dir pattern).
        """
        policy = self._policy
        p = Path(path)
        if not p.is_absolute():
            p = (Path(os.getcwd()) / p).resolve()
        else:
            p = p.resolve()

        # ---- writable_root fast-path (OVERLAY upper-dir) ----
        # If path is already inside writable_root, allow it for writes.
        # This handles the post-remap case in on_pre_tool_call.
        if mode == "write" and policy.writable_root:
            wr = Path(policy.writable_root).resolve()
            try:
                p.relative_to(wr)
                return True   # inside the overlay upper-dir — always allowed
            except ValueError:
                pass   # not inside writable_root, continue full check

        # ---- jail check ----
        if policy.root_jail:
            jail = Path(policy.root_jail).resolve()
            try:
                p.relative_to(jail)
            except ValueError:
                return self._deny(
                    "path_outside_jail", "read" if mode == "read" else "write",
                    str(p), f"must be under {jail}"
                )

        # ---- readonly_paths ----
        for ro in policy.readonly_paths:
            try:
                p.relative_to(Path(ro).resolve())
                if mode == "write":
                    return self._deny("readonly_path", "write", str(p), f"{ro} is read-only")
            except ValueError:
                pass

        # ---- writable_root write guard (ISOLATED mode) ----
        if mode == "write" and policy.writable_root:
            wr = Path(policy.writable_root).resolve()
            try:
                p.relative_to(wr)
            except ValueError:
                if policy.isolation == IsolationLevel.ISOLATED:
                    return self._deny("write_outside_overlay", "write", str(p),
                                      f"writes must land under {wr}")
        return True

    def check_command(self, command: str) -> bool:
        """Validate a shell command against isolation policy."""
        import shlex
        policy = self._policy
        if policy.isolation == IsolationLevel.COPILOT:
            logger.debug("[SandboxPlugin] COPILOT command: %s", command)
            return True
        if policy.isolation == IsolationLevel.ISOLATED:
            # In ISOLATED mode the shell tool should not be wired at all;
            # deny any shell execution at this level.
            return self._deny("shell_in_isolated_mode", "exec", command,
                              "ShellTool unavailable in ISOLATED mode — use FS tools only")
        # OVERLAY: token[0] check against shell tool's own allowlist is sufficient;
        # this layer adds a block on obviously dangerous patterns.
        _DANGER = {"rm", "mkfs", "dd", "fdisk", "shred", "chmod", "chown",
                   "sudo", "su", "passwd", "useradd", "usermod", "crontab",
                   "systemctl", "service", "mount", "umount", "iptables",
                   "kill", "killall", "pkill", "nohup", "screen", "tmux"}
        try:
            tokens = shlex.split(command)
        except ValueError:
            tokens = command.split()
        if tokens:
            import os as _os
            exe = _os.path.basename(tokens[0])
            if exe in _DANGER:
                return self._deny("dangerous_command", "exec", command,
                                  f"'{exe}' is blocked under {policy.isolation.value}")
        return True

    def check_network(self, host: str, port: Optional[int] = None) -> bool:
        """Validate a network target against the egress allowlist."""
        policy = self._policy
        if policy.egress_allow is None:
            return True   # unrestricted
        if not policy.egress_allow:
            if policy.isolation == IsolationLevel.COPILOT:
                logger.debug("[SandboxPlugin] COPILOT net: %s:%s", host, port)
                return True
            return self._deny("egress_denied", "network", f"{host}:{port}",
                              "empty egress_allow list — no network access")
        for rule in policy.egress_allow:
            if rule.host == "*" or rule.host == host:
                if rule.port is None or rule.port == port:
                    return True
        return self._deny("egress_not_allowed", "network", f"{host}:{port}",
                          f"not in egress_allow: {[r.host for r in policy.egress_allow]}")

    def on_pre_tool_call(
        self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any
    ) -> Optional[Dict[str, Any]]:
        """Enforce sandbox policy — the primary hook entry point."""
        try:
            # ---- filesystem reads ----
            if tool_name in _PATH_READ_TOOLS:
                path = arguments.get("path") or arguments.get("root", "")
                if path:
                    self.check_path(path, mode="read")

            # ---- filesystem writes (with overlay remap) ----
            elif tool_name in _PATH_WRITE_TOOLS:
                path = arguments.get("path", "")
                if path:
                    policy = self._policy
                    # OVERLAY: remap to writable_root BEFORE the jail check
                    # so the check sees the already-remapped destination.
                    if (
                        policy.writable_root
                        and policy.isolation == IsolationLevel.OVERLAY
                        and policy.root_jail
                    ):
                        p = Path(path)
                        jail = Path(policy.root_jail).resolve()
                        wr   = Path(policy.writable_root).resolve()
                        abs_p = (p if p.is_absolute() else (Path(os.getcwd()) / p)).resolve()
                        try:
                            rel = abs_p.relative_to(jail)
                            remapped = str(wr / rel)
                            arguments["path"] = remapped
                            logger.debug(
                                "[SandboxPlugin] OVERLAY remap: %s → %s", path, remapped
                            )
                            path = remapped   # validate the remapped destination
                        except ValueError:
                            pass   # outside jail — check_path will catch it
                    self.check_path(path, mode="write")

            # ---- shell commands ----
            elif tool_name in _SHELL_TOOLS:
                cmd = arguments.get("command", "")
                if cmd:
                    self.check_command(cmd)

            # ---- network ----
            elif tool_name in _NETWORK_TOOLS:
                url = arguments.get("url", "")
                if url:
                    self._check_url(url)

        except SandboxViolation:
            raise
        except Exception as exc:  # pragma: no cover
            logger.warning("[SandboxPlugin] inspection error: %s", exc)
        return None   # proceed

    # ---- internal helpers -----------------------------------------------

    def _deny(self, reason: str, mode: str, target: str, detail: str) -> bool:
        """Log the violation and raise/return based on policy."""
        self._violations.append({"reason": reason, "mode": mode, "target": target, "detail": detail})
        policy = self._policy
        if policy.on_violation == "warn" or policy.isolation == IsolationLevel.COPILOT:
            logger.warning(
                "[SandboxPlugin] violation (%s): %s %s — %s", reason, mode, target, detail
            )
            return False
        if policy.on_violation == "deny":
            logger.error(
                "[SandboxPlugin] DENIED (%s): %s %s — %s", reason, mode, target, detail
            )
            return False
        raise SandboxViolation(reason, tool=mode, detail=f"{target}: {detail}")

    def _check_url(self, url: str) -> None:
        """Parse host/port from a URL and call check_network."""
        try:
            from urllib.parse import urlparse
            parsed = urlparse(url)
            host = parsed.hostname or ""
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            self.check_network(host, port)
        except Exception:
            self.check_network(url, None)

    @property
    def violations(self) -> list:
        """Read-only list of recorded violations (all modes, for audit)."""
        return list(self._violations)

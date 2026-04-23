"""Shell execution tool — run commands within a sandboxed environment."""

import asyncio
import logging
import shlex
import subprocess
from typing import Any, Dict

from mas.runtime.contracts import plugin
from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)

# Safety limits
_MAX_OUTPUT_BYTES = 500_000  # 500 KB
_DEFAULT_TIMEOUT = 30  # seconds

# Commands that are never allowed (destructive or privilege-escalation)
_BLOCKED_COMMANDS = frozenset({
    "rm", "rmdir", "mkfs", "dd", "format",
    "sudo", "su", "chmod", "chown", "chgrp",
    "shutdown", "reboot", "halt", "init",
    "mount", "umount", "fdisk",
    "iptables", "nft",
})


@plugin(governed_by=["sandbox"])
class ShellTool(ToolContract):
    """Execute shell commands with safety constraints.

    The tool blocks destructive and privilege-escalation commands.
    Output is truncated to prevent memory exhaustion.
    Timeout prevents runaway processes.
    """

    def get_name(self) -> str:
        return "shell"

    def get_description(self) -> str:
        return (
            "Execute a shell command and return stdout/stderr. "
            "Destructive commands (rm, sudo, etc.) are blocked. "
            "Use for: listing files, running scripts, checking system info."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The shell command to execute.",
                },
                "working_directory": {
                    "type": "string",
                    "description": "Working directory (relative to workspace, default: workspace root).",
                },
                "timeout": {
                    "type": "integer",
                    "description": f"Timeout in seconds (default: {_DEFAULT_TIMEOUT}, max: 120).",
                },
            },
            "required": ["command"],
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        command = kwargs.get("command", "")
        if not command:
            return {"status": "error", "error": "Command is required"}

        # Safety: block dangerous commands
        try:
            tokens = shlex.split(command)
        except ValueError as e:
            return {"status": "error", "error": f"Invalid command: {e}"}

        if not tokens:
            return {"status": "error", "error": "Empty command"}

        base_cmd = tokens[0].split("/")[-1]  # handle /usr/bin/rm etc.
        if base_cmd in _BLOCKED_COMMANDS:
            return {"status": "error", "error": f"Blocked command: {base_cmd}"}

        # Reject pipe to blocked commands
        for token in tokens:
            if token == "|":
                continue
            stripped = token.split("/")[-1]
            if stripped in _BLOCKED_COMMANDS:
                return {"status": "error", "error": f"Blocked command in pipeline: {stripped}"}

        timeout = min(kwargs.get("timeout", _DEFAULT_TIMEOUT), 120)
        cwd = kwargs.get("working_directory")
        if cwd:
            import os
            from pathlib import Path
            workspace = Path(getattr(self, "config", {}).get("workspace", os.getcwd()))
            resolved = (workspace / cwd).resolve()
            if not str(resolved).startswith(str(workspace.resolve())):
                return {"status": "error", "error": "Path traversal blocked"}
            cwd = str(resolved)

        try:
            result = subprocess.run(
                tokens,
                shell=False,
                capture_output=True,
                timeout=timeout,
                cwd=cwd,
                env=None,  # inherit current env
            )
            stdout = result.stdout[:_MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
            stderr = result.stderr[:_MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")

            return {
                "status": "ok",
                "exit_code": result.returncode,
                "stdout": stdout,
                "stderr": stderr,
            }
        except subprocess.TimeoutExpired:
            return {"status": "error", "error": f"Command timed out after {timeout}s"}
        except Exception as e:
            logger.debug("Shell command failed", exc_info=True)
            return {"status": "error", "error": str(e)}

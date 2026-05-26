"""Shell tool — sandboxed command execution with an allowlist.

**Safety first**: only commands explicitly listed in the allowlist are
permitted. The agent must pass the exact command name (first token); the
allowlist is checked before any subprocess is spawned.

Default allowlist covers common read-only and build utilities.
"""

from __future__ import annotations

import subprocess
from typing import Any, Dict, List, Optional

from mas.runtime.contracts import ToolContract

# Default allowlist — extend via ShellTool(extra_allowed=["my-cmd"])
_DEFAULT_ALLOWED: List[str] = [
    # file inspection
    "cat", "head", "tail", "wc", "ls", "find", "stat", "file",
    # text processing
    "grep", "awk", "sed", "sort", "uniq", "cut", "tr", "diff", "jq", "yq",
    # env / process info
    "env", "printenv", "whoami", "id", "pwd", "date", "uname",
    # build / test
    "make", "task", "pytest", "python", "python3", "uv",
    # network read-only
    "curl", "wget", "ping", "dig", "nslookup",
    # git (delegate to GitTool for structured output; shell for raw)
    "git",
]


class ShellTool(ToolContract):
    """Run shell commands inside an allowlist-enforced sandbox.

    Exposes one tool: ``run_command``.

    Args:
        allowed_commands:  Override the full allowlist.
        extra_allowed:     Append extra commands to the default allowlist.
        blocked_commands:  Explicit denylist applied after the allowlist.
                           Useful for restricting otherwise-allowed commands
                           (e.g., block ``curl`` while keeping other defaults).
        working_dir:       Default working directory (overridable per-call).
        timeout:           Default timeout in seconds (default: 30).
        max_output_bytes:  Hard ceiling on combined stdout+stderr returned to the
                           LLM.  Output beyond this is truncated with a notice.
                           Default: 64 KiB.  Prevents accidental context flooding.
    """

    def __init__(
        self,
        allowed_commands: Optional[List[str]] = None,
        extra_allowed: Optional[List[str]] = None,
        blocked_commands: Optional[List[str]] = None,
        working_dir: Optional[str] = None,
        timeout: int = 30,
        max_output_bytes: int = 65_536,
    ) -> None:
        super().__init__()
        if allowed_commands is not None:
            self._allowlist = list(allowed_commands)
        else:
            self._allowlist = list(_DEFAULT_ALLOWED) + (extra_allowed or [])
        self._blocked = set(blocked_commands or [])
        self._working_dir = working_dir
        self._timeout = timeout
        self._max_output_bytes = max_output_bytes

    def get_name(self) -> str:
        return "run_command"

    def get_description(self) -> str:
        return (
            "Run a shell command inside an allowlist-enforced sandbox. "
            f"Permitted commands: {', '.join(sorted(self._allowlist))}."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": (
                        "Full shell command to run (first token must be in the allowlist). "
                        "Example: 'grep -r TODO src/'"
                    ),
                },
                "cwd": {
                    "type": "string",
                    "description": "Working directory for the command (optional).",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Timeout in seconds (optional, default: 30).",
                },
                "env_vars": {
                    "type": "object",
                    "description": "Additional environment variables as key-value pairs (optional).",
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["command"],
        }

    def execute(
        self,
        command: str,
        cwd: Optional[str] = None,
        timeout: Optional[int] = None,
        env_vars: Optional[Dict[str, str]] = None,
        **_: Any,
    ) -> Dict[str, Any]:
        import os
        import shlex

        tokens = shlex.split(command)
        if not tokens:
            return {"status": "error", "error": "Empty command."}

        executable = os.path.basename(tokens[0])
        if executable not in self._allowlist:
            return {
                "status": "error",
                "error": (
                    f"Command '{executable}' is not in the allowlist. "
                    f"Allowed: {', '.join(sorted(self._allowlist))}"
                ),
            }

        if executable in self._blocked:
            return {
                "status": "error",
                "error": f"Command '{executable}' is explicitly blocked.",
            }

        env = os.environ.copy()
        if env_vars:
            env.update(env_vars)

        effective_cwd = cwd or self._working_dir
        effective_timeout = timeout or self._timeout

        try:
            proc = subprocess.run(
                tokens,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                cwd=effective_cwd,
                env=env,
            )
            stdout = proc.stdout
            stderr = proc.stderr
            truncated = False
            combined = len(stdout.encode("utf-8", errors="replace")) + len(stderr.encode("utf-8", errors="replace"))
            if combined > self._max_output_bytes:
                # Truncate stdout first, then stderr to stay under the ceiling
                keep = self._max_output_bytes
                stdout = stdout.encode("utf-8", errors="replace")[:keep].decode("utf-8", errors="replace")
                stderr = stderr.encode("utf-8", errors="replace")[:max(0, keep - len(stdout.encode()))].decode("utf-8", errors="replace")
                stderr += f"\n[output truncated at {self._max_output_bytes} bytes]"
                truncated = True
            return {
                "status": "ok" if proc.returncode == 0 else "error",
                "stdout": stdout,
                "stderr": stderr,
                "returncode": proc.returncode,
                "command": command,
                "truncated": truncated,
            }
        except subprocess.TimeoutExpired:
            return {"status": "error", "error": f"Command timed out after {effective_timeout}s", "command": command}
        except Exception as exc:
            return {"status": "error", "error": str(exc), "command": command}

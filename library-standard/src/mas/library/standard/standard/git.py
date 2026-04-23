"""Git tool — status, diff, log, add, commit, checkout, branch.

Provides agents with safe, structured access to git repositories.
All operations are scoped to an explicit ``repo`` path to avoid accidents.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.contracts import ToolContract


def _run(args: List[str], cwd: str) -> Dict[str, Any]:
    """Run a git command and return structured output."""
    try:
        proc = subprocess.run(
            args,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return {
            "status": "ok" if proc.returncode == 0 else "error",
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
            "returncode": proc.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": "command timed out (30s)"}
    except FileNotFoundError:
        return {"status": "error", "error": "git executable not found"}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


class GitTool(ToolContract):
    """Composite tool provider for git operations.

    Exposes the following tools:

    * ``git_status``    — working tree status
    * ``git_diff``      — diff of unstaged or staged changes
    * ``git_log``       — recent commit history
    * ``git_add``       — stage files
    * ``git_commit``    — create a commit
    * ``git_checkout``  — checkout a branch or file
    * ``git_branch``    — list or create branches
    * ``git_show``      — show a commit or object
    """

    _TOOLS: List[Dict[str, Any]] = [
        {
            "name": "git_status",
            "description": "Show the working tree status of a git repository.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                },
                "required": ["repo"],
            },
        },
        {
            "name": "git_diff",
            "description": "Show diff of changes. By default shows unstaged changes; pass staged=true for staged.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                    "staged": {"type": "boolean", "default": False, "description": "Show staged (index) diff."},
                    "path": {"type": "string", "description": "Limit diff to a specific file or directory (optional)."},
                    "commit": {"type": "string", "description": "Diff against this commit ref instead of working tree (optional)."},
                },
                "required": ["repo"],
            },
        },
        {
            "name": "git_log",
            "description": "Show the recent commit history.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                    "n": {"type": "integer", "default": 10, "description": "Number of commits to show."},
                    "oneline": {"type": "boolean", "default": True, "description": "Use compact one-line format."},
                    "branch": {"type": "string", "description": "Branch or ref to log (optional, defaults to HEAD)."},
                },
                "required": ["repo"],
            },
        },
        {
            "name": "git_add",
            "description": "Stage files for the next commit.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of paths to stage. Use ['.'] to stage everything.",
                    },
                },
                "required": ["repo", "paths"],
            },
        },
        {
            "name": "git_commit",
            "description": "Create a commit with a message.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                    "message": {"type": "string", "description": "Commit message."},
                    "allow_empty": {"type": "boolean", "default": False, "description": "Allow commit with no changes."},
                },
                "required": ["repo", "message"],
            },
        },
        {
            "name": "git_checkout",
            "description": "Checkout a branch or restore a file to HEAD.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                    "target": {"type": "string", "description": "Branch name, commit ref, or file path."},
                    "create": {"type": "boolean", "default": False, "description": "Create a new branch (-b flag)."},
                },
                "required": ["repo", "target"],
            },
        },
        {
            "name": "git_branch",
            "description": "List existing branches or create a new one.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                    "name": {"type": "string", "description": "Name of the branch to create (omit to list branches)."},
                    "all": {"type": "boolean", "default": False, "description": "Show remote branches too (list mode only)."},
                },
                "required": ["repo"],
            },
        },
        {
            "name": "git_show",
            "description": "Show information about a git object (commit, tag, blob).",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Path to the git repository root."},
                    "ref": {"type": "string", "default": "HEAD", "description": "Commit ref or object to show."},
                    "stat": {"type": "boolean", "default": False, "description": "Show diffstat instead of full diff."},
                },
                "required": ["repo"],
            },
        },
    ]

    # ------------------------------------------------------------------
    # ToolContract API
    # ------------------------------------------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        return self._TOOLS

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        dispatch = {
            "git_status": self._status,
            "git_diff": self._diff,
            "git_log": self._log,
            "git_add": self._add,
            "git_commit": self._commit,
            "git_checkout": self._checkout,
            "git_branch": self._branch,
            "git_show": self._show,
        }
        handler = dispatch.get(tool_name)
        if handler is None:
            raise ValueError(f"GitTool: unknown tool '{tool_name}'")
        return handler(**arguments)

    # ------------------------------------------------------------------
    # Implementations
    # ------------------------------------------------------------------

    def _status(self, repo: str) -> Dict[str, Any]:
        result = _run(["git", "status", "--short", "--branch"], cwd=repo)
        return result

    def _diff(self, repo: str, staged: bool = False, path: Optional[str] = None, commit: Optional[str] = None) -> Dict[str, Any]:
        args = ["git", "diff"]
        if staged:
            args.append("--staged")
        if commit:
            args.append(commit)
        if path:
            args += ["--", path]
        return _run(args, cwd=repo)

    def _log(self, repo: str, n: int = 10, oneline: bool = True, branch: Optional[str] = None) -> Dict[str, Any]:
        args = ["git", "log", f"-{n}"]
        if oneline:
            args.append("--oneline")
        if branch:
            args.append(branch)
        return _run(args, cwd=repo)

    def _add(self, repo: str, paths: List[str]) -> Dict[str, Any]:
        return _run(["git", "add", "--"] + paths, cwd=repo)

    def _commit(self, repo: str, message: str, allow_empty: bool = False) -> Dict[str, Any]:
        args = ["git", "commit", "-m", message]
        if allow_empty:
            args.append("--allow-empty")
        return _run(args, cwd=repo)

    def _checkout(self, repo: str, target: str, create: bool = False) -> Dict[str, Any]:
        args = ["git", "checkout"]
        if create:
            args.append("-b")
        args.append(target)
        return _run(args, cwd=repo)

    def _branch(self, repo: str, name: Optional[str] = None, all: bool = False) -> Dict[str, Any]:
        if name:
            return _run(["git", "branch", name], cwd=repo)
        args = ["git", "branch"]
        if all:
            args.append("-a")
        return _run(args, cwd=repo)

    def _show(self, repo: str, ref: str = "HEAD", stat: bool = False) -> Dict[str, Any]:
        args = ["git", "show"]
        if stat:
            args.append("--stat")
        args.append(ref)
        return _run(args, cwd=repo)

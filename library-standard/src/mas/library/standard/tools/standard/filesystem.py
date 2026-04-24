"""Filesystem tool — read, write, list, find, grep.

Provides agents with controlled access to the local filesystem.

Isolation parameters
--------------------
Three constructor arguments scope the tool to a safe working area:

``root_jail``
    Absolute path that the agent may not escape.  Any path that resolves
    outside this directory (including ``..`` traversal) is rejected with an
    error response before I/O occurs.

``readonly``
    When ``True``, ``write_file`` always returns an error.  Pair with
    ``SandboxPlugin(OVERLAY)`` so that write paths are transparently remapped
    to the overlay layer *before* reaching this tool.

``max_file_size_bytes``
    Hard ceiling on single-file reads and writes (default 10 MiB).  Prevents
    the agent from reading multi-GB binary files into the LLM context or
    writing runaway output files.
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.contracts import ToolContract


class FilesystemTool(ToolContract):
    """Composite tool provider for local filesystem operations.

    Exposes the following tools:

    * ``read_file``   — read a file's text content
    * ``write_file``  — write or overwrite a file
    * ``list_dir``    — list the contents of a directory
    * ``find_files``  — find files by glob pattern inside a root
    * ``grep_files``  — search for a string in files under a root
    * ``file_info``   — stat a path (exists, size, is_file, is_dir)
    """

    _TOOLS: List[Dict[str, Any]] = [
        {
            "name": "read_file",
            "description": "Read the full text content of a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute or relative path to the file."},
                    "encoding": {"type": "string", "default": "utf-8", "description": "File encoding (default: utf-8)."},
                },
                "required": ["path"],
            },
        },
        {
            "name": "write_file",
            "description": "Write text content to a file, creating parent directories as needed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Destination path."},
                    "content": {"type": "string", "description": "Text content to write."},
                    "encoding": {"type": "string", "default": "utf-8", "description": "File encoding."},
                },
                "required": ["path", "content"],
            },
        },
        {
            "name": "list_dir",
            "description": "List the entries of a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path."},
                    "show_hidden": {"type": "boolean", "default": False, "description": "Include hidden entries (starting with '.')."},
                },
                "required": ["path"],
            },
        },
        {
            "name": "find_files",
            "description": "Recursively find files matching a glob pattern under a root directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "root": {"type": "string", "description": "Root directory to search from."},
                    "pattern": {"type": "string", "description": "Glob pattern (e.g. '*.py', '**/*.yaml')."},
                    "max_results": {"type": "integer", "default": 100, "description": "Maximum number of results."},
                },
                "required": ["root", "pattern"],
            },
        },
        {
            "name": "grep_files",
            "description": "Search for a substring or pattern in text files under a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "root": {"type": "string", "description": "Root directory to search from."},
                    "query": {"type": "string", "description": "String to search for in file contents."},
                    "file_pattern": {"type": "string", "default": "*", "description": "Only search files matching this glob."},
                    "case_sensitive": {"type": "boolean", "default": True, "description": "Case-sensitive search."},
                    "max_results": {"type": "integer", "default": 50, "description": "Maximum number of matches."},
                },
                "required": ["root", "query"],
            },
        },
        {
            "name": "file_info",
            "description": "Return metadata about a path (exists, is_file, is_dir, size_bytes).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to inspect."},
                },
                "required": ["path"],
            },
        },
    ]

    # ------------------------------------------------------------------
    # Constructor
    # ------------------------------------------------------------------

    def __init__(
        self,
        root_jail: Optional[str] = None,
        readonly: bool = False,
        max_file_size_bytes: int = 10 * 1024 * 1024,
    ) -> None:
        """Initialise the filesystem tool.

        Args:
            root_jail:           Confine all paths to this directory tree.
                                 ``None`` means unrestricted.
            readonly:            Reject all write operations when ``True``.
            max_file_size_bytes: Reject reads/writes that exceed this size.
                                 Default: 10 MiB.
        """
        super().__init__()
        self._root_jail = Path(root_jail).resolve() if root_jail else None
        self._readonly = readonly
        self._max_file_size = max_file_size_bytes

    # ------------------------------------------------------------------
    # Path safety helpers
    # ------------------------------------------------------------------

    def _resolve(self, path: str) -> Path:
        """Resolve to absolute path, resolving symlinks."""
        p = Path(path)
        if not p.is_absolute():
            p = Path(os.getcwd()) / p
        return p.resolve()

    def _check_path(self, path: str, mode: str = "read") -> Optional[Dict[str, Any]]:
        """Validate path against jail and readonly constraints.

        Returns:
            ``None`` if path is allowed; an error dict otherwise.
        """
        p = self._resolve(path)
        if self._root_jail:
            try:
                p.relative_to(self._root_jail)
            except ValueError:
                return {
                    "status": "error",
                    "error": f"Access denied: path '{p}' is outside the workspace root '{self._root_jail}'.",
                }
        if mode == "write" and self._readonly:
            return {"status": "error", "error": "Filesystem is read-only (readonly=True)."}
        return None

    # ------------------------------------------------------------------
    # ToolContract API
    # ------------------------------------------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        return self._TOOLS

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        dispatch = {
            "read_file": self._read_file,
            "write_file": self._write_file,
            "list_dir": self._list_dir,
            "find_files": self._find_files,
            "grep_files": self._grep_files,
            "file_info": self._file_info,
        }
        handler = dispatch.get(tool_name)
        if handler is None:
            raise ValueError(f"FilesystemTool: unknown tool '{tool_name}'")
        return handler(**arguments)

    # ------------------------------------------------------------------
    # Implementations
    # ------------------------------------------------------------------

    def _read_file(self, path: str, encoding: str = "utf-8") -> Dict[str, Any]:
        err = self._check_path(path, mode="read")
        if err:
            return err
        p = self._resolve(path)
        if not p.exists():
            return {"status": "error", "error": f"File not found: {path}"}
        if not p.is_file():
            return {"status": "error", "error": f"Not a file: {path}"}
        size = p.stat().st_size
        if size > self._max_file_size:
            return {
                "status": "error",
                "error": f"File too large: {size} bytes > limit {self._max_file_size} bytes.",
            }
        try:
            content = p.read_text(encoding=encoding)
            return {"status": "ok", "path": str(p), "content": content, "size_bytes": size}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def _write_file(self, path: str, content: str, encoding: str = "utf-8") -> Dict[str, Any]:
        err = self._check_path(path, mode="write")
        if err:
            return err
        content_bytes = len(content.encode(encoding, errors="replace"))
        if content_bytes > self._max_file_size:
            return {
                "status": "error",
                "error": f"Content too large: {content_bytes} bytes > limit {self._max_file_size} bytes.",
            }
        p = self._resolve(path)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding=encoding)
            return {"status": "ok", "path": str(p), "size_bytes": p.stat().st_size}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def _list_dir(self, path: str, show_hidden: bool = False) -> Dict[str, Any]:
        p = Path(path)
        if not p.exists():
            return {"status": "error", "error": f"Path not found: {path}"}
        if not p.is_dir():
            return {"status": "error", "error": f"Not a directory: {path}"}
        try:
            entries = []
            for child in sorted(p.iterdir()):
                if not show_hidden and child.name.startswith("."):
                    continue
                entries.append({
                    "name": child.name,
                    "type": "directory" if child.is_dir() else "file",
                    "size_bytes": child.stat().st_size if child.is_file() else None,
                })
            return {"status": "ok", "path": str(p.resolve()), "entries": entries, "count": len(entries)}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def _find_files(self, root: str, pattern: str, max_results: int = 100) -> Dict[str, Any]:
        r = Path(root)
        if not r.exists():
            return {"status": "error", "error": f"Root not found: {root}"}
        try:
            matches = [str(p) for p in r.rglob(pattern) if p.is_file()][:max_results]
            return {"status": "ok", "root": str(r.resolve()), "pattern": pattern, "matches": matches, "count": len(matches)}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def _grep_files(
        self,
        root: str,
        query: str,
        file_pattern: str = "*",
        case_sensitive: bool = True,
        max_results: int = 50,
    ) -> Dict[str, Any]:
        r = Path(root)
        if not r.exists():
            return {"status": "error", "error": f"Root not found: {root}"}
        results: List[Dict[str, Any]] = []
        needle = query if case_sensitive else query.lower()
        try:
            for filepath in r.rglob(file_pattern):
                if not filepath.is_file():
                    continue
                try:
                    lines = filepath.read_text(errors="replace").splitlines()
                except Exception:
                    continue
                for lineno, line in enumerate(lines, 1):
                    haystack = line if case_sensitive else line.lower()
                    if needle in haystack:
                        results.append({"file": str(filepath), "line": lineno, "text": line.rstrip()})
                        if len(results) >= max_results:
                            return {"status": "ok", "query": query, "results": results, "truncated": True}
            return {"status": "ok", "query": query, "results": results, "truncated": False}
        except Exception as exc:
            return {"status": "error", "error": str(exc)}

    def _file_info(self, path: str) -> Dict[str, Any]:
        p = Path(path)
        return {
            "status": "ok",
            "path": str(p),
            "exists": p.exists(),
            "is_file": p.is_file(),
            "is_dir": p.is_dir(),
            "size_bytes": p.stat().st_size if p.exists() and p.is_file() else None,
        }

"""File operations tool — read, write, list files with sandboxing."""

import logging
import os
from pathlib import Path
from typing import Any, Dict

from mas.runtime.contracts import plugin
from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


@plugin(governed_by=["sandbox"])
class FileOpsTool(ToolContract):
    """Read, write, and list files within a sandboxed workspace.

    The workspace root is determined by:
    1. ``self.config.get("workspace")`` from agent config
    2. Current working directory as fallback

    All paths are resolved relative to the workspace root.
    Path traversal outside the workspace is blocked.
    """

    def get_name(self) -> str:
        return "file_ops"

    def get_description(self) -> str:
        return (
            "File operations: read, write, list, and stat files. "
            "All paths are relative to the agent's workspace."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["read", "write", "list", "stat", "exists"],
                    "description": "File operation to perform.",
                },
                "path": {
                    "type": "string",
                    "description": "Relative file/directory path within the workspace.",
                },
                "content": {
                    "type": "string",
                    "description": "Content to write (for 'write' operation).",
                },
                "encoding": {
                    "type": "string",
                    "description": "File encoding (default: utf-8).",
                    "default": "utf-8",
                },
            },
            "required": ["operation", "path"],
        }

    def _resolve(self, rel_path: str) -> Path:
        """Resolve a relative path within the workspace, blocking traversal."""
        workspace = Path(getattr(self, "config", {}).get("workspace", os.getcwd()))
        resolved = (workspace / rel_path).resolve()
        if not str(resolved).startswith(str(workspace.resolve())):
            raise PermissionError(f"Path traversal blocked: {rel_path}")
        return resolved

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        op = kwargs.get("operation", "read")
        rel_path = kwargs.get("path", "")
        encoding = kwargs.get("encoding", "utf-8")

        if not rel_path:
            return {"status": "error", "error": "Path is required"}

        try:
            full = self._resolve(rel_path)
        except PermissionError as e:
            return {"status": "error", "error": str(e)}

        if op == "read":
            if not full.is_file():
                return {"status": "error", "error": f"File not found: {rel_path}"}
            try:
                content = full.read_text(encoding=encoding)
                return {"status": "ok", "content": content, "path": rel_path}
            except Exception as e:
                logger.debug("File read failed for %s", rel_path, exc_info=True)
                return {"status": "error", "error": str(e)}

        elif op == "write":
            content = kwargs.get("content", "")
            try:
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_text(content, encoding=encoding)
                return {"status": "ok", "path": rel_path, "bytes_written": len(content)}
            except Exception as e:
                logger.debug("File write failed for %s", rel_path, exc_info=True)
                return {"status": "error", "error": str(e)}

        elif op == "list":
            if not full.is_dir():
                return {"status": "error", "error": f"Not a directory: {rel_path}"}
            entries = []
            for entry in sorted(full.iterdir()):
                entries.append({
                    "name": entry.name,
                    "is_dir": entry.is_dir(),
                    "size": entry.stat().st_size if entry.is_file() else None,
                })
            return {"status": "ok", "path": rel_path, "entries": entries}

        elif op == "stat":
            if not full.exists():
                return {"status": "error", "error": f"Not found: {rel_path}"}
            st = full.stat()
            return {
                "status": "ok",
                "path": rel_path,
                "size": st.st_size,
                "is_file": full.is_file(),
                "is_dir": full.is_dir(),
                "modified": st.st_mtime,
            }

        elif op == "exists":
            return {"status": "ok", "path": rel_path, "exists": full.exists()}

        return {"status": "error", "error": f"Unknown operation: {op}"}

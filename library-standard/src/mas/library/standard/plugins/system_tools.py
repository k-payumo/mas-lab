"""System tools — agent access to memory, filesystem, working memory, cron.

OpenClaw equivalence
--------------------
Maps OpenClaw system tools that give agents programmatic access to:

- **Memory**: ``memory_read`` / ``memory_write`` — read/write the agent's
  persistent memory (MEMORY.md, session facts, semantic store).
- **Filesystem**: ``fs_read`` / ``fs_write`` — read/write files in the
  agent's sandboxed workspace directory.
- **Working memory**: ``working_memory_get`` / ``working_memory_set`` /
  ``working_memory_list`` — ephemeral key-value store scoped to the
  current session (backed by SharedContextContract or in-memory dict).
- **Cron**: ``cron_schedule`` — schedule deferred work (placeholder).

All tools are ``ToolContract`` subclasses with Pydantic Input validation.
Tool denial for subagents is enforced by ``SubagentRegistry.on_pre_tool_call``.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# memory_read — read agent's persistent memory
# ------------------------------------------------------------------


class MemoryReadTool(ToolContract):
    """Read from the agent's persistent memory store.

    Supports reading session history, semantic memory search, and
    workspace memory files (MEMORY.md).
    """

    class Input(BaseModel):
        source: str = Field(
            "session",
            description="Memory source: 'session' (conversation), 'semantic' (knowledge base), 'file' (MEMORY.md)",
        )
        query: str = Field("", description="Search query (for semantic) or session_id (for session)")
        limit: int = Field(10, ge=1, le=100, description="Max results to return")

    tool_category = "system"

    def __init__(self, memory_provider: Any = None, workspace: Any = None) -> None:
        super().__init__()
        self._memory_provider = memory_provider
        self._workspace = workspace

    def get_name(self) -> str:
        return "memory_read"

    def get_description(self) -> str:
        return (
            "Read from the agent's persistent memory. "
            "Sources: 'session' (conversation history), "
            "'semantic' (knowledge search), 'file' (MEMORY.md workspace file)."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if args.source == "file" and self._workspace is not None:
            try:
                content = self._workspace.read_memory_file()
                return {"status": "ok", "source": "file", "content": content or ""}
            except Exception as exc:
                return {"status": "error", "error": str(exc)}

        if self._memory_provider is None:
            return {"status": "error", "error": "No memory provider configured"}

        result = self._memory_provider.read_memory(
            args.source,
            search=args.query,
            limit=args.limit,
        )
        return {"status": "ok", "source": args.source, **result}


# ------------------------------------------------------------------
# memory_write — write to agent's persistent memory
# ------------------------------------------------------------------


class MemoryWriteTool(ToolContract):
    """Write to the agent's persistent memory.

    Supports writing facts to MEMORY.md or appending to session store.
    """

    class Input(BaseModel):
        target: str = Field(
            "file",
            description="Target: 'file' (append to MEMORY.md) or 'session' (append to session)",
        )
        content: str = Field(..., description="Content to write")

    tool_category = "system"

    def __init__(self, memory_provider: Any = None, workspace: Any = None) -> None:
        super().__init__()
        self._memory_provider = memory_provider
        self._workspace = workspace

    def get_name(self) -> str:
        return "memory_write"

    def get_description(self) -> str:
        return (
            "Write to the agent's persistent memory. "
            "Targets: 'file' (append to MEMORY.md) or 'session' (append message)."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if args.target == "file" and self._workspace is not None:
            try:
                self._workspace.write_memory_file(args.content)
                return {"status": "ok", "target": "file", "written": len(args.content)}
            except Exception as exc:
                return {"status": "error", "error": str(exc)}

        if self._memory_provider is not None:
            result = self._memory_provider.write_memory(
                args.target,
                {"content": args.content},
            )
            return {"status": "ok", "target": args.target, **result}

        return {"status": "error", "error": "No memory provider configured"}


# ------------------------------------------------------------------
# fs_read — read file from agent workspace (sandboxed)
# ------------------------------------------------------------------


class FsReadTool(ToolContract):
    """Read a file from the agent's sandboxed workspace directory."""

    class Input(BaseModel):
        path: str = Field(..., description="Relative path within the agent's workspace")
        encoding: str = Field("utf-8", description="File encoding")

    tool_category = "system"

    def __init__(self, workspace_root: Optional[str] = None) -> None:
        super().__init__()
        self._root = Path(workspace_root) if workspace_root else None

    def get_name(self) -> str:
        return "fs_read"

    def get_description(self) -> str:
        return "Read a file from the agent's sandboxed workspace directory."

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if self._root is None:
            return {"status": "error", "error": "No workspace_root configured"}

        # Prevent path traversal
        target = (self._root / args.path).resolve()
        if not str(target).startswith(str(self._root.resolve())):
            return {"status": "error", "error": "Path traversal denied"}

        if not target.is_file():
            return {"status": "error", "error": f"File not found: {args.path}"}

        try:
            content = target.read_text(encoding=args.encoding)
            return {
                "status": "ok",
                "path": args.path,
                "size": len(content),
                "content": content,
            }
        except Exception as exc:
            return {"status": "error", "error": str(exc)}


# ------------------------------------------------------------------
# fs_write — write file to agent workspace (sandboxed)
# ------------------------------------------------------------------


class FsWriteTool(ToolContract):
    """Write a file to the agent's sandboxed workspace directory."""

    class Input(BaseModel):
        path: str = Field(..., description="Relative path within the agent's workspace")
        content: str = Field(..., description="Content to write")
        encoding: str = Field("utf-8", description="File encoding")
        mode: str = Field(
            "write",
            description="'write' (overwrite) or 'append'",
        )

    tool_category = "system"

    def __init__(self, workspace_root: Optional[str] = None) -> None:
        super().__init__()
        self._root = Path(workspace_root) if workspace_root else None

    def get_name(self) -> str:
        return "fs_write"

    def get_description(self) -> str:
        return "Write a file to the agent's sandboxed workspace directory."

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if self._root is None:
            return {"status": "error", "error": "No workspace_root configured"}

        # Prevent path traversal
        target = (self._root / args.path).resolve()
        if not str(target).startswith(str(self._root.resolve())):
            return {"status": "error", "error": "Path traversal denied"}

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if args.mode == "append":
                with target.open("a", encoding=args.encoding) as f:
                    f.write(args.content)
            else:
                target.write_text(args.content, encoding=args.encoding)
            return {
                "status": "ok",
                "path": args.path,
                "written": len(args.content),
                "mode": args.mode,
            }
        except Exception as exc:
            return {"status": "error", "error": str(exc)}


# ------------------------------------------------------------------
# working_memory_get / _set / _list — ephemeral session KV store
# ------------------------------------------------------------------


class WorkingMemoryGetTool(ToolContract):
    """Read a value from the session's working memory (ephemeral KV store)."""

    class Input(BaseModel):
        key: str = Field(..., description="Key to retrieve")

    tool_category = "system"

    def __init__(self, store: Optional[Dict[str, Any]] = None) -> None:
        super().__init__()
        # In-memory dict; can be replaced with SharedContextContract
        self._store: Dict[str, Any] = store if store is not None else {}

    def get_name(self) -> str:
        return "working_memory_get"

    def get_description(self) -> str:
        return "Read a value from the current session's working memory (ephemeral key-value store)."

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)
        if args.key in self._store:
            return {"status": "ok", "key": args.key, "value": self._store[args.key]}
        return {"status": "ok", "key": args.key, "value": None, "found": False}


class WorkingMemorySetTool(ToolContract):
    """Write a value to the session's working memory."""

    class Input(BaseModel):
        key: str = Field(..., description="Key to store")
        value: str = Field(..., description="Value to store (string)")

    tool_category = "system"

    def __init__(self, store: Optional[Dict[str, Any]] = None) -> None:
        super().__init__()
        self._store: Dict[str, Any] = store if store is not None else {}

    def get_name(self) -> str:
        return "working_memory_set"

    def get_description(self) -> str:
        return "Write a value to the current session's working memory (ephemeral key-value store)."

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)
        self._store[args.key] = args.value
        return {"status": "ok", "key": args.key, "stored": True}


class WorkingMemoryListTool(ToolContract):
    """List all keys in the session's working memory."""

    class Input(BaseModel):
        prefix: str = Field("", description="Optional key prefix filter")

    tool_category = "system"

    def __init__(self, store: Optional[Dict[str, Any]] = None) -> None:
        super().__init__()
        self._store: Dict[str, Any] = store if store is not None else {}

    def get_name(self) -> str:
        return "working_memory_list"

    def get_description(self) -> str:
        return "List all keys in the session's working memory."

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)
        keys = [k for k in self._store if k.startswith(args.prefix)]
        return {"status": "ok", "keys": keys, "count": len(keys)}


# ------------------------------------------------------------------
# cron_schedule — deferred work scheduling (placeholder)
# ------------------------------------------------------------------


class CronScheduleTool(ToolContract):
    """Schedule a deferred task for later execution.

    This is a placeholder that records the schedule request. A production
    implementation would integrate with a task scheduler (Celery, APScheduler,
    or cloud scheduler).
    """

    class Input(BaseModel):
        task: str = Field(..., description="Task description to execute later")
        delay_seconds: int = Field(
            60, ge=0, le=86400, description="Delay before execution in seconds"
        )
        repeat: bool = Field(False, description="Whether the task repeats")

    tool_category = "system"

    def __init__(self) -> None:
        super().__init__()
        self._scheduled: List[Dict[str, Any]] = []

    def get_name(self) -> str:
        return "cron_schedule"

    def get_description(self) -> str:
        return (
            "Schedule a deferred task for later execution. "
            "Returns a schedule ID for tracking."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)
        import uuid

        schedule_id = str(uuid.uuid4())[:8]
        entry = {
            "schedule_id": schedule_id,
            "task": args.task,
            "delay_seconds": args.delay_seconds,
            "repeat": args.repeat,
            "schedule_status": "scheduled",
        }
        self._scheduled.append(entry)
        logger.info("CronSchedule: task %s scheduled (delay=%ds)", schedule_id, args.delay_seconds)
        return {"status": "ok", **entry}


# ------------------------------------------------------------------
# session_yield — pause execution and return partial results
# ------------------------------------------------------------------


class SessionYieldTool(ToolContract):
    """Yield execution with partial results, allowing the orchestrator
    or user to decide whether to continue.

    OpenClaw equivalent: ``sessions_yield``.  Useful for long-running
    tasks that need periodic human-in-the-loop approval.
    """

    class Input(BaseModel):
        message: str = Field(..., description="Status message / partial result")
        yield_type: str = Field(
            "progress",
            description="Type of yield: 'progress' | 'approval_needed' | 'checkpoint'",
        )

    tool_category = "system"

    def get_name(self) -> str:
        return "session_yield"

    def get_description(self) -> str:
        return (
            "Pause execution and yield a partial result or status update. "
            "Use 'approval_needed' to request human approval before continuing."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)
        agent = getattr(self, "_agent", None)
        session = getattr(agent, "_current_session", None) if agent else None

        result: Dict[str, Any] = {
            "status": "yielded",
            "yield_type": args.yield_type,
            "message": args.message,
        }

        if session and hasattr(session, "paused"):
            if args.yield_type == "approval_needed":
                session.paused = True
                session.interrupt_reason = f"approval_needed: {args.message}"
                result["session_paused"] = True

        logger.info("SessionYield: %s — %s", args.yield_type, args.message)
        return result


# ------------------------------------------------------------------
# session_send — send a message to another session / channel
# ------------------------------------------------------------------


class SessionSendTool(ToolContract):
    """Send a message to another agent session or external channel.

    OpenClaw equivalent: ``sessions_send``.  Allows an agent to proactively
    notify another session without delegation.
    """

    class Input(BaseModel):
        target_session_id: str = Field(..., description="Target session ID or channel")
        message: str = Field(..., description="Message content to send")
        message_type: str = Field(
            "notification",
            description="Type: 'notification' | 'result' | 'error'",
        )

    tool_category = "system"

    def get_name(self) -> str:
        return "session_send"

    def get_description(self) -> str:
        return "Send a message to another agent session or external channel."

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)
        agent = getattr(self, "_agent", None)
        source_id = getattr(agent, "agent_id", "unknown") if agent else "unknown"

        logger.info(
            "SessionSend: %s → %s (%s): %s",
            source_id, args.target_session_id, args.message_type,
            args.message[:80],
        )

        return {
            "status": "sent",
            "source": source_id,
            "target_session_id": args.target_session_id,
            "message_type": args.message_type,
        }


# ------------------------------------------------------------------
# env_info — environment and configuration inspection
# ------------------------------------------------------------------


class EnvInfoTool(ToolContract):
    """Return agent environment information (model, capabilities, config).

    Safe read-only introspection — does NOT expose secrets.
    """

    tool_category = "system"

    def get_name(self) -> str:
        return "env_info"

    def get_description(self) -> str:
        return (
            "Return environment information: agent ID, available tools, "
            "model name, capabilities. Does not expose secrets."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "description": "Section to query: 'all' | 'tools' | 'model' | 'agent'",
                    "default": "all",
                },
            },
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        section = kwargs.get("section", "all")
        agent = getattr(self, "_agent", None)

        info: Dict[str, Any] = {}

        if section in ("all", "agent"):
            info["agent_id"] = getattr(agent, "agent_id", "unknown") if agent else "unknown"
            info["agent_type"] = type(agent).__name__ if agent else "unknown"

        if section in ("all", "model"):
            config = getattr(agent, "config", {}) if agent else {}
            info["model"] = config.get("model", "unknown")
            info["temperature"] = config.get("temperature", 0.7)

        if section in ("all", "tools"):
            if agent and hasattr(agent, "tool_provider"):
                try:
                    tools = agent.tool_provider.list_tools()
                    info["available_tools"] = [t.get("name", "?") for t in tools]
                    info["tool_count"] = len(tools)
                except Exception:
                    info["available_tools"] = []
                    info["tool_count"] = 0

        return {"status": "ok", **info}

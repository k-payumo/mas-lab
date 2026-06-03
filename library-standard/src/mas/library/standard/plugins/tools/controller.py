"""Controller-plane syscall tools — agent management operations.

OpenClaw equivalence
--------------------
These are NOT ordinary tools.  They are operations **over the execution
environment itself** (see ``openclaw-parity-roadmap.md`` §6a):

- ``sessions_spawn``  → CP2: create a child session at inference time.
- ``sessions_list``   → list active/completed children of the caller.
- ``sessions_history`` → CP1: read another session's event log.
- ``subagents``        → inspect/control child subagents.

All tools are ``ToolContract`` subclasses so they appear in the LLM's
tool list.  They delegate state management to ``SubagentRegistry``
(runtime plugin) and ``FileSessionStore`` (memory plugin) via public
APIs — no private attribute access.

Tool denial
-----------
``SubagentRegistry.on_pre_tool_call`` enforces role-based denial:

- **main** agents: full access.
- **orchestrator** agents: ``sessions_spawn``, ``sessions_list``,
  ``sessions_history``, ``subagents`` allowed.
- **leaf** agents: all four denied (TOOL_DENY_LEAF).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.tool_contract import ToolContract
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# sessions_spawn — CP2
# ------------------------------------------------------------------


class SessionsSpawnTool(ToolContract):
    """Spawn a new child subagent at runtime.

    The LLM calls this tool to create a child agent that executes a task
    and returns a result.  The child runs in the same process (local mode)
    or via transport bus (production mode).
    """

    class Input(BaseModel):
        task: str = Field(..., description="Task description for the child agent")
        agent_id: str = Field(
            "default",
            description="Target agent ID to spawn (must be declared in agents: block)",
        )
        model: Optional[str] = Field(
            None, description="Override LLM model for the child (inherits if omitted)"
        )
        sandbox: Optional[str] = Field(
            None, description="Sandbox mode: 'inherit' or 'require'"
        )

    tool_category = "controller"

    def __init__(self, registry: Any = None) -> None:
        super().__init__()
        self._registry = registry

    def get_name(self) -> str:
        return "sessions_spawn"

    def get_description(self) -> str:
        return (
            "Spawn a new child subagent to execute a task. "
            "The child runs to completion and returns its result. "
            "Use for parallel work, specialised tasks, or delegation."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if self._registry is None:
            return {"status": "error", "error": "SubagentRegistry not configured"}

        # Read parent context from the tool execution context
        state = kwargs.get("_state")
        parent_agent_id = getattr(state, "agent_id", "unknown") if state else "unknown"
        parent_session_id = getattr(state, "session_id", "default") if state else "default"
        parent_depth = getattr(state, "spawn_depth", 0) if state else 0

        try:
            info = self._registry.spawn(
                parent_agent_id=parent_agent_id,
                parent_session_id=parent_session_id,
                parent_spawn_depth=parent_depth,
                child_agent_id=args.agent_id,
                task=args.task,
                model_override=args.model,
                sandbox_override=args.sandbox,
            )
            return {
                "status": info.status,
                "child_session_id": info.child_session_id,
                "result": info.result or "",
                "runtime_seconds": info.accumulated_runtime,
                "token_usage": info.token_usage,
            }
        except PermissionError as exc:
            return {"status": "error", "error": str(exc)}


# ------------------------------------------------------------------
# sessions_list — list children/descendant sessions
# ------------------------------------------------------------------


class SessionsListTool(ToolContract):
    """List child sessions spawned by the calling agent."""

    class Input(BaseModel):
        parent_session_id: Optional[str] = Field(
            None, description="Session ID to list children for (defaults to caller)"
        )
        include_descendants: bool = Field(
            False, description="Include grandchildren and deeper"
        )

    tool_category = "controller"

    def __init__(self, registry: Any = None) -> None:
        super().__init__()
        self._registry = registry

    def get_name(self) -> str:
        return "sessions_list"

    def get_description(self) -> str:
        return (
            "List child sessions spawned by the current (or specified) session. "
            "Shows status, agent, task, and runtime for each child."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if self._registry is None:
            return {"status": "error", "error": "SubagentRegistry not configured"}

        state = kwargs.get("_state")
        parent_sid = args.parent_session_id or (
            getattr(state, "session_id", "default") if state else "default"
        )

        if args.include_descendants:
            infos = self._registry.get_descendants(parent_sid)
        else:
            infos = self._registry.get_children(parent_sid)

        return {
            "status": "ok",
            "count": len(infos),
            "sessions": [info.to_dict() for info in infos],
        }


# ------------------------------------------------------------------
# sessions_history — CP1: cross-session state inspection
# ------------------------------------------------------------------


class SessionsHistoryTool(ToolContract):
    """Read another session's event log / message history.

    Requires that the target session is a child or descendant of the
    calling session (cannot read arbitrary sessions).
    """

    class Input(BaseModel):
        session_id: str = Field(..., description="Session ID to read history from")
        limit: int = Field(50, ge=1, le=500, description="Max messages to return")

    tool_category = "controller"

    def __init__(self, registry: Any = None, session_store: Any = None) -> None:
        super().__init__()
        self._registry = registry
        self._session_store = session_store

    def get_name(self) -> str:
        return "sessions_history"

    def get_description(self) -> str:
        return (
            "Read the message history of a child/descendant session. "
            "Use to inspect what a sub-agent did or is doing."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if self._registry is None:
            return {"status": "error", "error": "SubagentRegistry not configured"}

        # Verify the caller is an ancestor of the target
        state = kwargs.get("_state")
        caller_sid = getattr(state, "session_id", "default") if state else "default"

        child_info = self._registry.get_child(args.session_id)
        if child_info is None:
            # Check descendants
            descendants = self._registry.get_descendants(caller_sid)
            desc_ids = {d.child_session_id for d in descendants}
            if args.session_id not in desc_ids:
                return {
                    "status": "error",
                    "error": f"Session {args.session_id} is not a descendant of {caller_sid}",
                }

        # Read from session store if available
        if self._session_store is not None:
            record = self._session_store.get_session(
                child_info.child_agent_id if child_info else "unknown",
                args.session_id,
            )
            if record is not None:
                messages = record.messages[-args.limit:]
                return {
                    "status": "ok",
                    "session_id": args.session_id,
                    "agent_id": record.agent_id,
                    "message_count": len(record.messages),
                    "messages": messages,
                }

        # Fall back to registry info
        if child_info is not None:
            return {
                "status": "ok",
                "session_id": args.session_id,
                "agent_id": child_info.child_agent_id,
                "task": child_info.task,
                "child_status": child_info.status,
                "result": child_info.result,
                "messages": [],
            }

        return {"status": "error", "error": f"No data for session {args.session_id}"}


# ------------------------------------------------------------------
# subagents — inspect and manage child subagents
# ------------------------------------------------------------------


class SubagentsTool(ToolContract):
    """Inspect live and completed child subagents.

    Returns summary info for each child: status, task, runtime, result
    preview.  Orchestrator agents use this to monitor parallel work.
    """

    class Input(BaseModel):
        action: str = Field(
            "list",
            description="Action: 'list' (all children), 'status' (summary), 'detail' (one child)",
        )
        child_session_id: Optional[str] = Field(
            None, description="Required for action='detail'"
        )

    tool_category = "controller"

    def __init__(self, registry: Any = None) -> None:
        super().__init__()
        self._registry = registry

    def get_name(self) -> str:
        return "subagents"

    def get_description(self) -> str:
        return (
            "Inspect and manage child subagents. "
            "Actions: 'list' all children, 'status' summary, 'detail' one child."
        )

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        args = self.Input(**kwargs)

        if self._registry is None:
            return {"status": "error", "error": "SubagentRegistry not configured"}

        state = kwargs.get("_state")
        caller_sid = getattr(state, "session_id", "default") if state else "default"

        children = self._registry.get_children(caller_sid)

        if args.action == "status":
            by_status: Dict[str, int] = {}
            total_runtime = 0.0
            for c in children:
                by_status[c.status] = by_status.get(c.status, 0) + 1
                total_runtime += c.accumulated_runtime
            return {
                "status": "ok",
                "total_children": len(children),
                "by_status": by_status,
                "total_runtime_seconds": round(total_runtime, 2),
                "descendant_count": self._registry.count_descendants(caller_sid),
            }

        if args.action == "detail" and args.child_session_id:
            info = self._registry.get_child(args.child_session_id)
            if info is None:
                return {"status": "error", "error": f"No child {args.child_session_id}"}
            return {"status": "ok", "detail": info.to_dict()}

        # Default: list
        return {
            "status": "ok",
            "count": len(children),
            "children": [c.to_dict() for c in children],
        }

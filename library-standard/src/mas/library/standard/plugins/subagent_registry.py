"""SubagentRegistry — lifecycle tracker for dynamic subagent hierarchy.

OpenClaw equivalence
--------------------
Maps ``subagent-registry-lifecycle.ts``:
- Descendant counting, completion tracking, parent wake-up.
- Role-sensitive tool denial via ``pre_tool_call`` hook.
- Session tree navigation for ``sessions_list`` / ``sessions_history``.

Architecture
------------
This is a **runtime-execution plugin**, not a controller syscall.  It is
registered once on the entry-point agent and shared across the process.
Controller syscall tools (``sessions_spawn``, ``sessions_list``, etc.)
delegate to this registry for state management.

All interaction goes through hooks and public methods — never direct
private attribute access (contract compliance).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from mas.runtime.contracts.base import BasePlugin

try:
    from mas.library.openclaw.oc_subagent_types import (
        InheritanceSpec,
        SpawnPolicy,
        SubagentInfo,
        SubagentRole,
        compute_role,
        denied_tools,
    )
except ImportError:  # subagent_types is internal-only
    InheritanceSpec = None  # type: ignore[misc,assignment]
    SpawnPolicy = None  # type: ignore[misc,assignment]
    SubagentInfo = None  # type: ignore[misc,assignment]
    SubagentRole = None  # type: ignore[misc,assignment]
    compute_role = None  # type: ignore[assignment]
    denied_tools = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


class SubagentRegistry(BasePlugin):
    """Central registry for all spawned subagents within a process.

    Thread-safe: multiple concurrent agent executions may register/update
    children simultaneously.

    Parameters
    ----------
    spawn_policy:
        Default spawn policy.  Can be overridden per-agent via config.
    agent_factory:
        Callable ``(agent_id, task, parent_state) -> result_dict`` that
        builds a sub-agent runtime, executes the task, and returns a result.
        Injected by the builder at wiring time.
    """

    plugin_id = "subagent_registry"
    priority = 15  # Before tool dispatch (20), after security (10)

    def __init__(
        self,
        spawn_policy: Optional[SpawnPolicy] = None,
        agent_factory: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> None:
        super().__init__()
        self._policy = spawn_policy or SpawnPolicy()
        self._agent_factory = agent_factory
        self._lock = threading.Lock()
        # Keyed by child_session_id
        self._children: Dict[str, SubagentInfo] = {}
        # Parent → list of child session IDs (for tree navigation)
        self._parent_index: Dict[str, List[str]] = {}

    # ------------------------------------------------------------------
    # Public API — used by controller syscall tools
    # ------------------------------------------------------------------

    @property
    def policy(self) -> SpawnPolicy:
        return self._policy

    def spawn(
        self,
        parent_agent_id: str,
        parent_session_id: str,
        parent_spawn_depth: int,
        child_agent_id: str,
        task: str,
        *,
        model_override: Optional[str] = None,
        sandbox_override: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SubagentInfo:
        """Register and execute a new child subagent.

        Returns the ``SubagentInfo`` after the child completes (or fails).

        Raises
        ------
        PermissionError
            If spawn depth exceeded or concurrent children exceeded.
        RuntimeError
            If no agent_factory is configured.
        """
        child_depth = parent_spawn_depth + 1

        # Enforce depth
        if child_depth > self._policy.max_spawn_depth:
            raise PermissionError(
                f"Spawn depth {child_depth} exceeds max_spawn_depth "
                f"{self._policy.max_spawn_depth}"
            )

        # Enforce concurrent children cap
        with self._lock:
            live_count = sum(
                1 for sid in self._parent_index.get(parent_session_id, [])
                if self._children.get(sid, SubagentInfo()).status in ("pending", "running")
            )
            if live_count >= self._policy.max_concurrent_children:
                raise PermissionError(
                    f"Parent {parent_session_id} already has "
                    f"{live_count} live children (max {self._policy.max_concurrent_children})"
                )

        # Sandbox policy
        effective_sandbox = sandbox_override or self._policy.sandbox_mode
        if self._policy.sandbox_mode == "require" and effective_sandbox != "require":
            raise PermissionError("Spawn rejected: sandbox_mode='require' but child is not sandboxed")

        # Create info record
        role = compute_role(child_depth, self._policy.max_spawn_depth)
        info = SubagentInfo(
            child_agent_id=child_agent_id,
            parent_session_id=parent_session_id,
            parent_agent_id=parent_agent_id,
            spawn_depth=child_depth,
            role=role,
            task=task,
            metadata=metadata or {},
        )

        with self._lock:
            self._children[info.child_session_id] = info
            self._parent_index.setdefault(parent_session_id, []).append(
                info.child_session_id
            )

        # Execute via factory
        if self._agent_factory is None:
            info.mark_failed("No agent_factory configured on SubagentRegistry")
            logger.error("SubagentRegistry: no agent_factory — cannot spawn")
            return info

        info.mark_running()
        try:
            result = self._agent_factory(
                child_agent_id,
                task,
                {
                    "parent_agent_id": parent_agent_id,
                    "parent_session_id": parent_session_id,
                    "child_session_id": info.child_session_id,
                    "spawn_depth": child_depth,
                    "subagent_role": role.value,
                    "model_override": model_override,
                    "sandbox": effective_sandbox,
                },
            )
            response = result.get("response", result.get("result", str(result)))
            token_usage = result.get("metadata", {}).get("token_usage")
            info.mark_completed(str(response), token_usage)
        except Exception as exc:
            logger.exception("Subagent %s failed", info.child_session_id)
            info.mark_failed(str(exc))

        return info

    def get_children(self, parent_session_id: str) -> List[SubagentInfo]:
        """Return all children spawned by *parent_session_id*."""
        with self._lock:
            child_ids = self._parent_index.get(parent_session_id, [])
            return [self._children[cid] for cid in child_ids if cid in self._children]

    def get_child(self, child_session_id: str) -> Optional[SubagentInfo]:
        """Return a specific child info, or None."""
        with self._lock:
            return self._children.get(child_session_id)

    def get_descendants(self, session_id: str) -> List[SubagentInfo]:
        """Return all descendants (children, grandchildren, …) recursively."""
        result: List[SubagentInfo] = []
        stack = [session_id]
        visited: set = set()
        while stack:
            sid = stack.pop()
            if sid in visited:
                continue
            visited.add(sid)
            children = self.get_children(sid)
            result.extend(children)
            for child in children:
                stack.append(child.child_session_id)
        return result

    def count_descendants(self, session_id: str) -> int:
        """Count total descendants (mirrors OC ``countDescendants()``)."""
        return len(self.get_descendants(session_id))

    def all_infos(self) -> List[SubagentInfo]:
        """Return all tracked subagent infos (for observability)."""
        with self._lock:
            return list(self._children.values())

    # ------------------------------------------------------------------
    # Hook: tool-denial enforcement (pre_tool_call)
    # ------------------------------------------------------------------

    def on_pre_tool_call(self, data: Any = None, **context: Any) -> Any:
        """Deny tools based on the calling agent's subagent role.

        Reads ``state.subagent_role`` from hook context to determine
        which tools are disallowed.  Returns an error result dict if
        the tool is denied, otherwise passes through.
        """
        if data is None or not isinstance(data, dict):
            return data

        state = context.get("state")
        if state is None:
            return data

        role_str = getattr(state, "subagent_role", "main")
        try:
            role = SubagentRole(role_str)
        except ValueError:
            return data

        tool_name = data.get("tool_name", "")
        deny_set = denied_tools(role)

        if tool_name in deny_set:
            logger.info(
                "SubagentRegistry: denying tool %r for role %s (depth %s)",
                tool_name, role.value, getattr(state, "spawn_depth", "?"),
            )
            return {
                "tool_name": tool_name,
                "arguments": data.get("arguments", {}),
                "result": {
                    "status": "error",
                    "error": f"Tool '{tool_name}' is not available for {role.value} subagents",
                    "denied_by": "subagent_policy",
                },
                "_denied": True,
            }

        return data

    # ------------------------------------------------------------------
    # Hook: inject hierarchy context into pre_execution
    # ------------------------------------------------------------------

    def on_pre_execution(self, data: Any = None, **context: Any) -> Any:
        """Populate AgentState hierarchy fields from task payload."""
        state = context.get("state")
        if state is None:
            return data

        # If task payload carries spawn context, propagate to state
        task = context.get("task") or (data if isinstance(data, dict) else {})
        if isinstance(task, dict):
            spawn_ctx = task.get("_spawn_context", {})
            if spawn_ctx:
                state.parent_agent_id = spawn_ctx.get("parent_agent_id")
                state.parent_session_id = spawn_ctx.get("parent_session_id")
                state.spawn_depth = spawn_ctx.get("spawn_depth", 0)
                state.subagent_role = spawn_ctx.get("subagent_role", "main")

        return data

"""DelegationContract — abstract interface for agent-to-agent delegation.

Design
------
Agents can be exposed as tools in two flavors:

1. **Local** — pure Python callbacks within the same process.
   ``LocalAgentDelegate`` builds sub-agents from manifests and calls
   ``handle_task()`` directly.  Suitable for development, testing, and
   single-process MAS.

2. **Remote** — any network transport (HTTP, gRPC, custom).
   Implement ``DelegationContract`` and provide ``delegate()`` to send tasks
   over the wire.  The orchestrator sees the same ``delegate_to_{id}`` tool
   regardless of transport.

Both flavors implement the same ``DelegationContract`` interface so that:
- The orchestrator LLM sees the same ``delegate_to_{id}`` tool in both cases.
- ``AgentToolProvider`` works unchanged regardless of transport.
- Switching from local to remote is a one-line config change in the manifest.

For the "Available Agents" context section in the system prompt, register a
separate ``WorkflowPromptInjector`` or ``ContextFacetProvider`` with agent
facets.  Tool access and context injection are independent plugins.

Hook interplay
--------------

    PluginRegistry.on_collect_tools
        → DelegationContract.on_collect_tools()
            → returns delegate_to_{id} tool specs (LLM function-call schema)

    PluginRegistry.on_execute_tool("delegate_to_telemetry", args)
        → DelegationContract.on_execute_tool(...)
            → delegate(target_id, task, context)
                ↳ LocalAgentDelegate  → in-process handle_task()
                ↳ <custom>            → network transport
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable, Dict, List, Optional

from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


class DelegationContract(ToolContract):
    """Abstract base for agent-to-agent delegation plugins.

    Concrete implementations must provide:
    - ``_resolve_delegates()`` → list of delegate agent infos
    - ``delegate(target_id, task, context)`` → ``dict``

    The base provides:
    - ``list_tools()``        → LLM tool specs for each delegate.
    - ``call_tool()``         → strips ``delegate_to_`` prefix, calls ``delegate()``.

    For the agent directory in the system prompt, use
    ``WorkflowPromptInjector`` (standalone ContextContract) alongside
    this plugin.
    """

    # Tool-name prefix used to build and parse delegation tool calls
    TOOL_PREFIX = "delegate_to_"

    def _resolve_delegates(self) -> List[Any]:
        """Return the agent infos for all agents this node can delegate to.

        Must be implemented by subclasses.
        """
        raise NotImplementedError

    def delegate(
        self,
        target_agent_id: str,
        task: str,
        context: Optional[Dict[str, Any]] = None,
        correlation_id: Optional[str] = None,
        parent_exec_call_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Invoke a sub-agent and return its response.

        Must be implemented by subclasses.

        Args:
            target_agent_id:     The id of the delegate agent.
            task:                Natural-language task description / prompt.
            context:             Shared context dict forwarded to the sub-agent.
            correlation_id:      Tracing ID.  Auto-generated if None.
            parent_exec_call_id: The delegating agent's current execution
                                 call_id.  Injected into the sub-agent task
                                 payload under ``_tracing.parent_exec_call_id``
                                 so that ``ObservabilityPlugin.on_pre_execution``
                                 emits the correct ``parent_call_id`` without
                                 any temporal containment heuristic.  Every
                                  transport implementation (Local, HTTP, gRPC…)
                                 **must** forward this field.

        Returns:
            ``{"status": "ok"|"error", "result": str, "metadata": dict}``
        """
        raise NotImplementedError

    # ------------------------------------------------------------------
    # ToolContract — LLM-visible tool specs and execution
    # ------------------------------------------------------------------

    def _delegate_to_tool_spec(self, delegate: Any) -> Dict[str, Any]:
        """Build the OpenAI-style tool spec for a delegate agent.

        Owned here because the tool-name convention (``delegate_to_`` prefix),
        the LLM function-call format, and the tool_category label are all
        protocol/runtime concerns — not data.
        """
        return {
            "name": f"{self.TOOL_PREFIX}{delegate.agent_id}",
            "description": f"Delegate a task to {delegate.name}. {delegate.description}",
            "parameters": delegate.input_schema,
            "tool_category": "delegation",
        }

    def list_tools(self) -> List[Dict[str, Any]]:
        """Return one ``delegate_to_{id}`` tool spec per resolvable delegate."""
        delegates = self._resolve_delegates()
        return [self._delegate_to_tool_spec(delegate) for delegate in delegates]

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        """Route a ``delegate_to_{id}`` tool call to the appropriate delegate."""
        if not tool_name.startswith(self.TOOL_PREFIX):
            raise ValueError(
                f"DelegationContract received unexpected tool name: {tool_name!r}. "
                f"Expected prefix {self.TOOL_PREFIX!r}."
            )
        target_id = tool_name[len(self.TOOL_PREFIX):]

        # Accept "task" or "prompt" first; fall back to common synonyms used
        # by LLMs that hallucinate argument names (task_description, description,
        # query, message...).  Last resort: join all string values.
        task = arguments.get("task") or arguments.get("prompt") or ""
        if not task:
            for _key in ("task_description", "description", "query", "message",
                         "request", "content", "input", "instruction"):
                task = arguments.get(_key, "")
                if task:
                    break
        if not task and arguments:
            # Last resort: first non-empty string value in arguments
            for _v in arguments.values():
                if isinstance(_v, str) and _v.strip():
                    task = _v.strip()
                    break
        if not task:
            task = "(no task description provided)"

        context = arguments.get("context", {})
        correlation_id = str(uuid.uuid4())

        logger.debug(
            "Delegating task to %s (correlation_id=%s)", target_id, correlation_id
        )

        # Fire pre-routing hook so observability plugins record the delegation
        # decision before the sub-agent executes.
        # Use self.agent.plugins (set by BasePlugin.attach_agent) — never self.registry
        # which is not wired on contract objects.
        # Canonical payload: all fields in data dict (AgentCommunicationEvent schema).
        _agent = getattr(self, "agent", None)
        registry = getattr(_agent, "plugins", None)
        source_id = getattr(self, "agent_id", "unknown")
        pre_data = {
            "source_agent_id": source_id,
            "target_agent_id": target_id,
            "message_type": "delegation",
            "task": task,
            "correlation_id": correlation_id,
            "context": context,
        }
        if registry is not None:
            try:
                registry.execute_hooks("pre_agent_communication", pre_data)
            except Exception as _exc:  # never let hook failures break delegation
                logger.debug("pre_agent_communication hook error: %s", _exc)

        # The pre_agent_communication hook (ObservabilityPlugin) enriches
        # pre_data with parent_exec_call_id = delegating agent's current
        # exec call_id.  Forward it to the transport so the sub-agent's
        # ObservabilityPlugin can emit the correct parent link.
        parent_exec_call_id = (
            pre_data.get("parent_exec_call_id")
            or getattr(_agent, "_current_execution_call_id", "")
        )

        result = self.delegate(
            target_agent_id=target_id,
            task=task,
            context=context,
            correlation_id=correlation_id,
            parent_exec_call_id=parent_exec_call_id,
        )

        if registry is not None:
            try:
                post_data = {
                    "source_agent_id": source_id,
                    "target_agent_id": target_id,
                    "message_type": "delegation",
                    "correlation_id": correlation_id,
                    "status": "success" if (result or {}).get("status") == "ok" else "error",
                    "result": result,
                }
                registry.execute_hooks("post_agent_communication", post_data)
            except Exception as _exc:
                logger.debug("post_agent_communication hook error: %s", _exc)

        return result


# ---------------------------------------------------------------------------
# LocalAgentDelegate — in-process delegation via Python callbacks
# ---------------------------------------------------------------------------


class LocalAgentDelegate(DelegationContract):
    """Delegates to sub-agents in the same process via ``handle_task()`` callbacks.

    This is the "aether-style" that uses direct Python function calls.
    Suitable for local development and single-process MAS deployments.

    Parameters
    ----------
    orchestrator_agent_id:
        The id of the orchestrating agent (needed to look up delegates in workflow).
    agent_cards:
        List of AgentCard objects for all delegates.
    agent_factory:
        Callable ``(agent_id: str, manifest: AgentManifest) -> AgentRuntime``
        that builds or retrieves a sub-agent runtime.  The factory is called
        lazily on first delegation to avoid building agents that are never used.
    """

    def __init__(
        self,
        orchestrator_agent_id: str,
        agent_infos: List[Any],
        agent_factory: Callable[[str, Any], Any],
    ) -> None:
        super().__init__()
        self._orchestrator_id = orchestrator_agent_id
        self._delegates = agent_infos
        self._agent_factory = agent_factory
        self._agent_cache: Dict[str, Any] = {}

    def _resolve_delegates(self) -> List[Any]:
        return self._delegates

    def delegate(
        self,
        target_agent_id: str,
        task: str,
        context: Optional[Dict[str, Any]] = None,
        correlation_id: Optional[str] = None,
        parent_exec_call_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Invoke the sub-agent in-process."""
        cid = correlation_id or str(uuid.uuid4())
        context = context or {}

        # Build delegate lookup for validation
        delegate_ids = {d.agent_id for d in self._delegates}
        if target_agent_id not in delegate_ids:
            return {
                "status": "error",
                "result": f"No delegate found with id={target_agent_id!r}",
                "agent_id": target_agent_id,
                "correlation_id": cid,
            }

        # Lazy-build sub-agent
        if target_agent_id not in self._agent_cache:
            info = next(d for d in self._delegates if d.agent_id == target_agent_id)
            manifest = getattr(info, "_manifest", None)
            self._agent_cache[target_agent_id] = self._agent_factory(target_agent_id, manifest)

        agent = self._agent_cache[target_agent_id]
        try:
            task_payload: Dict[str, Any] = {
                "prompt": task,
                "task_id": cid,
                "context": context,
                "from_agent": self._orchestrator_id,
            }
            # Propagate tracing context so ObservabilityPlugin.on_pre_execution
            # can emit parent_call_id without temporal containment.
            if parent_exec_call_id:
                task_payload["_tracing"] = {"parent_exec_call_id": parent_exec_call_id}
            result = agent.handle_task(task_payload)
            response = result.get("response", result.get("content", str(result)))
            return {
                "status": "ok",
                "result": response,
                "agent_id": target_agent_id,
                "correlation_id": cid,
                "metadata": result.get("metadata", {}),
            }
        except Exception as exc:
            logger.exception("Delegation to %s failed", target_agent_id)
            return {
                "status": "error",
                "result": str(exc),
                "agent_id": target_agent_id,
                "correlation_id": cid,
            }

    @classmethod
    def from_mas_manifest(
        cls,
        agent_id: str,
        mas: Any,  # MASManifest
        agent_factory: Callable[[str, Any], Any],
    ) -> "LocalAgentDelegate":
        """Build from a MASManifest for the given orchestrator agent."""
        workflow = mas.ensure_workflow()
        delegates: List[Any] = []
        for node in workflow.delegates_of(agent_id):
            manifest = mas.get_agent(node.agent_id)
            if manifest:
                info = manifest.get_card()
                # Back-link to manifest for lazy build
                info._manifest = manifest
                delegates.append(info)
        return cls(
            orchestrator_agent_id=agent_id,
            agent_infos=delegates,
            agent_factory=agent_factory,
        )

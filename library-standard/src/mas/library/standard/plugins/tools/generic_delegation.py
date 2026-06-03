"""Built-in system tool: generic delegation (single-entry delegate_task tool).

WHY THIS EXISTS — AND WHY IT IS INFERIOR TO TYPED DELEGATION
=============================================================

Almost every major agent framework exposes a single generic delegation tool:

    - LangChain multi-agent: ``transfer_to_<agent>`` OR generic ``route(agent_id, task)``
    - Google ADK (Gemini): ``transfer_to_agent(agent_name, ...)`` — single tool
    - AutoGen: ``initiate_chat(recipient, message)`` — agent_id is an argument
    - Bedrock Agents: ``invokeInlineAgent(agentId, ...)`` — runtime-resolved
    - OpenAI Swarm: ``transfer_to_x()`` per agent *or* a single ``route()``

**The generic pattern**: one tool, ``agent_id`` as a string argument.

PROBLEM: The LLM can hallucinate ANY string as ``agent_id``.  There is no
static validation at tool-list construction time.  Runtime errors are the
first signal the model made a mistake.

THE TYPED ALTERNATIVE (our default, via ``DelegationContract``):
----------------------------------------------------------------

Each resolvable delegate becomes its own tool:

    ``delegate_to_telemetry(task="...", context={...})``
    ``delegate_to_db(task="...", context={...})``
    ``delegate_to_comms(task="...", context={...})``

Benefits:
- **Hallucination-proof**: the LLM picks from an *enum* — the tool list IS
  the allow-list.  An impossible agent_id is simply not in the schema.
- **Static validation**: ``DelegationContract._resolve_delegates()`` verifies
  targets before the LLM is ever called.
- **Better descriptions**: each tool carries the delegate's description and
  capability list, giving the model richer routing context.
- **Observability**: ``is_delegation`` is inferred from the ``delegate_to_``
  prefix by the runtime at zero cost.

WHEN TO USE GenericDelegationPlugin ANYWAY:
------------------------------------------
1. **Dynamic registries**: agents are registered/unregistered at runtime and
   you cannot enumerate them at tool-list construction time.
2. **External framework interop**: a third-party orchestrator already emits
   ``delegate_task(agent_id=...)`` calls and you need to receive them.
3. **Rapid prototyping**: you want to test delegation without wiring up a full
   ``MasRunifest`` topology.

CONFIGURATION (per-agent, in ``agent.yaml``):
---------------------------------------------

    spec:
      behavior:
        delegation_style: generic   # "typed" is the default

This causes ``AgentBuilder.build()`` to additionally register
``GenericDelegationPlugin`` alongside the standard system tools.

When ``delegation_style: typed`` (default), ``DelegationContract`` (via
``LocalAgentDelegate`` or ``RemoteAgentDelegate``) provides ``delegate_to_<id>``
tools — the generic plugin is NOT registered.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List

from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


class GenericDelegationPlugin(ToolContract):
    """System tool: generic single-entry delegation (``delegate_task``).

    Exposes one tool with signature::

        delegate_task(agent_id: str, task: str, context?: dict) → result

    The call is routed via the agent's ``transport_bus`` (same transport as typed
    delegation).  This matches the pattern used by ADK, LangChain, AutoGen,
    and Bedrock Agents.

    **Prefer typed delegation** (``DelegationContract`` → ``delegate_to_<id>``)
    unless you need dynamic routing.  See module docstring for details.
    """

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        self._transport_bus = getattr(agent, "transport_bus", None)

    # ------------------------------------------------------------------
    # ToolContract
    # ------------------------------------------------------------------

    def on_collect_tools(self, **kwargs) -> List[Dict[str, Any]]:
        return [{
            "name": "delegate_task",
            "description": (
                "Delegate a sub-task to another agent by specifying its ID.  "
                "IMPORTANT: Only use agent IDs that you have been told are available.  "
                "Prefer the typed ``delegate_to_<id>`` tools when available — they "
                "prevent routing errors by restricting the valid target set."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {
                        "type": "string",
                        "description": "The ID of the target agent (e.g. 'telemetry', 'db').",
                    },
                    "task": {
                        "type": "string",
                        "description": "Natural-language task description for the target agent.",
                    },
                    "context": {
                        "type": "object",
                        "description": "Optional shared context forwarded to the target agent.",
                        "additionalProperties": True,
                    },
                },
                "required": ["agent_id", "task"],
            },
            "tool_category": "delegation",
        }]

    def on_execute_tool(self, tool_name: str, arguments: Dict[str, Any], **kwargs) -> Dict[str, Any] | None:
        if tool_name != "delegate_task":
            return None

        target = str(arguments.get("agent_id", "")).strip()
        if not target:
            return {"status": "error", "tool": tool_name, "error": "Missing agent_id"}
        if not self._transport_bus:
            return {"status": "error", "tool": tool_name, "error": "transport bus not available"}

        task = arguments.get("task", "")
        context = arguments.get("context", {})
        correlation_id = str(uuid.uuid4())

        task_payload: Dict[str, Any] = {}
        if task:
            task_payload["prompt"] = task
        if context:
            task_payload["context"] = context

        # Emit pre-communication hook for observability
        _agent = getattr(self, "agent", None)
        if _agent:
            pre_data: Dict[str, Any] = {
                "source_agent_id": self.agent_id,
                "target_agent_id": target,
                "message_type": "delegation",
                "task": task,
                "correlation_id": correlation_id,
                "context": context,
            }
            try:
                _agent.plugins.execute_hooks("pre_agent_communication", pre_data)
            except Exception as _exc:
                logger.debug("pre_agent_communication hook error: %s", _exc)
            parent_exec_call_id = pre_data.get("parent_exec_call_id")
            if parent_exec_call_id:
                task_payload["_tracing"] = {"parent_exec_call_id": parent_exec_call_id}

        logger.info(
            "[%s] GenericDelegation → %s  (NOTE: typed delegation preferred — "
            "see tool_generic_delegation.py docstring)",
            getattr(self, "agent_id", "?"), target,
        )

        result = self._transport_bus.send(target, task_payload)

        if _agent:
            try:
                _agent.plugins.execute_hooks(
                    "post_agent_communication",
                    {
                        "source_agent_id": self.agent_id,
                        "target_agent_id": target,
                        "message_type": "delegation",
                        "correlation_id": correlation_id,
                        "status": "success" if (result or {}).get("status") == "ok" else "error",
                        "result": result,
                    },
                )
            except Exception as _exc:
                logger.debug("post_agent_communication hook error: %s", _exc)

        return result

    # -- Legacy ToolContract interface -----------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        return self.on_collect_tools()

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        result = self.on_execute_tool(tool_name, arguments)
        if result is None:
            raise ValueError(f"Tool '{tool_name}' not handled by GenericDelegationPlugin")
        return result

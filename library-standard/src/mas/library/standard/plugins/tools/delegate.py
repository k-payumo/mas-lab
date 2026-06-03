"""Built-in tool: delegate_task.

Delegates a (sub-)task to another agent via the transport bus
(LocalTransportPlugin by default; gRPC when configured in the flavour).

Registered as a normal ToolContract plugin — no special-casing in runtime.

Note: this tool does NOT enforce spec.agency.agents[].delegates_to topology.
Any agent_id accepted by the bus is reachable.  Topology declared in mas.yaml
is currently informational only (structural / documentation).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List

from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


class DelegateTaskTool(ToolContract):
    """Tool plugin for agent-to-agent delegation."""

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        self._transport_bus = getattr(agent, "transport_bus", None)  # transport bus (local or gRPC)

    # -- ToolContract hooks ----------------------------------------------

    def on_collect_tools(self, **kwargs) -> List[Dict[str, Any]]:
        # Only expose the delegation tool when an transport bus is available.
        # Standalone agents (no MAS topology) must not see this tool —
        # otherwise the LLM calls it and gets a confusing error.
        if not self._transport_bus:
            return []
        return [{
            "name": "delegate_task",
            "description": "Delegate a task to another agent in the MAS",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string", "description": "Target agent ID"},
                    "prompt": {"type": "string", "description": "Task prompt"},
                    "prompt_ref_id": {"type": "string", "description": "Prompt reference ID"},
                },
                "required": ["agent_id"],
            },
            "tool_category": "workflow_transition",
        }]

    def on_execute_tool(self, tool_name: str, arguments: Dict[str, Any], **kwargs) -> Dict[str, Any] | None:
        if tool_name != "delegate_task":
            return None  # not handled by this plugin

        target = str(arguments.get("agent_id") or arguments.get("agent") or "").strip()
        if not target:
            return {"status": "error", "tool": tool_name, "data": {}, "error": "Missing agent_id for delegation"}
        if not self._transport_bus:
            return {"status": "error", "tool": tool_name, "data": {}, "error": "transport bus is not available"}

        task_payload: Dict[str, Any] = {}
        prompt_ref = arguments.get("prompt_ref_id") or arguments.get("prompt_ref")
        if prompt_ref:
            task_payload["prompt_ref"] = {"id": str(prompt_ref)}
        prompt = arguments.get("prompt")
        if prompt:
            task_payload["prompt"] = str(prompt)

        # Emit pre-communication hook using canonical AgentCommunicationEvent payload.
        # All fields go in data; no routing-specific kwargs.
        # The ObservabilityPlugin enriches pre_comm_data with parent_exec_call_id
        # (the delegating agent's current exec call_id) so we can forward it to
        # the sub-agent task payload for exact parent linking without temporal
        # containment.
        correlation_id = str(uuid.uuid4())
        pre_comm_data: Dict[str, Any] = {
            "source_agent_id": self.agent_id,
            "target_agent_id": target,
            "message_type": "delegation",
            "task": task_payload,
            "correlation_id": correlation_id,
            "context": {},
        }
        if hasattr(self, "agent"):
            self.agent.plugins.execute_hooks("pre_agent_communication", pre_comm_data)

        # Propagate tracing context injected by ObservabilityPlugin above.
        parent_exec_call_id = pre_comm_data.get("parent_exec_call_id")
        if parent_exec_call_id:
            task_payload["_tracing"] = {"parent_exec_call_id": parent_exec_call_id}

        result = self._transport_bus.send(target, task_payload)

        if hasattr(self, "agent"):
            self.agent.plugins.execute_hooks(
                "post_agent_communication",
                {
                    "source_agent_id": self.agent_id,
                    "target_agent_id": target,
                    "message_type": "delegation",
                    "correlation_id": correlation_id,
                    "status": "success",
                    "result": result,
                },
            )

        return {
            "status": "ok",
            "tool": tool_name,
            "data": {"agent_id": target, "result": result},
        }

    # -- Legacy ToolContract interface (list_tools / call_tool) ----------

    def list_tools(self) -> List[Dict[str, Any]]:
        return self.on_collect_tools()

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        result = self.on_execute_tool(tool_name, arguments)
        if result is None:
            raise ValueError(f"Tool '{tool_name}' not handled by DelegateTaskTool")
        return result

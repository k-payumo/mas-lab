"""Built-in system tool: send_to_caller.

The single explicit termination signal for ALL agents (entry and sub-agents alike).
The agent does not need to know its position in the topology.

When called, the runtime loop breaks immediately — no further LLM turn is triggered.
The runtime routes the result via ``allow_user_output`` (= ``is_entry_agent``):

- Entry agent  → ``user_output`` hook fires so the ingress caller (HTTP/A2A, CLI,
  WebSocket, gRPC) receives the response.  The agent is the signal — no separate
  tool is needed.
- Sub-agent    → result propagates as the return value of ``handle_task()`` and
  therefore becomes the ``"result"`` of the ``delegate_to_*`` call seen by the
  orchestrator.

Transport-agnostic by design:

  - Local in-process (Python call-stack, ``LocalAgentDelegate``)
  - A2A/HTTP (``A2AAgentDelegate`` — the HTTP response carries the result)
  - gRPC or any other async transport

The ``content`` field is the agent’s response string.

OPTIONAL REASONING CONTEXT
---------------------------
When ``share_reasoning=True`` (set via ``spec.behavior.share_reasoning: true``
in the agent manifest), the tool additionally exposes a ``reasoning_context``
parameter.  The sub-agent can use this to share a concise explanation of HOW
it reached its conclusion — not the message history, but a structured summary
(evidence considered, key decision points, confidence level).

This prevents **cognitive gap** failures where an orchestrator receives a result
but cannot assess whether it is a confirmed fact, a hypothesis, or a partial
result — leading to misuse or ambiguous downstream decisions.

Example::

    send_to_caller(
        content="Memory leak confirmed in service foo (pod restarts: 12/h)",
        reasoning_context=(
            "Queried pod logs (1.2k lines), found 3 OOM events in 1h. "
            "Cross-referenced with heap metrics: linear growth since 04:23 UTC. "
            "No other anomaly found. Confidence: high."
        )
    )

Privacy by default:
    ``share_reasoning=False`` (the default) makes the sub-agent's reasoning
    completely opaque to the orchestrator.  This is the right default for:
    - Third-party / federated agents (opacity contract)
    - Agents with access to sensitive data not visible to the orchestrator
    - Agents whose intermediate steps are proprietary

Set ``share_reasoning=True`` only for agents within your own trust boundary
where richer orchestrator context improves overall system coherence.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


class SendToCallerTool(ToolContract):
    """System tool: sub-agent returns its final result to its caller.

    Parameters
    ----------
    share_reasoning:
        When True, exposes an optional ``reasoning_context`` parameter in the
        tool schema.  The value is forwarded as ``result["reasoning"]`` in the
        orchestrator's tool-call result.  Defaults to False (opaque by default).
        Configured via ``spec.behavior.share_reasoning`` in the agent manifest.
    """

    def __init__(self, share_reasoning: bool = False) -> None:
        super().__init__()
        self._share_reasoning = share_reasoning

    # -- ToolContract hooks ----------------------------------------------

    def on_collect_tools(self, **kwargs) -> List[Dict[str, Any]]:
        props: Dict[str, Any] = {
            "content": {
                "type": "string",
                "description": "Your complete final result / report for the caller.",
            },
        }
        if self._share_reasoning:
            props["reasoning_context"] = {
                "type": "string",
                "description": (
                    "Optional but encouraged: a concise summary of HOW you reached this result."
                    " Include: evidence consulted, key decision points, confidence level."
                    " This is NOT the message history — keep it under 300 words."
                    " The orchestrator uses this to avoid misinterpreting your result."
                ),
            }
        return [{
            "name": "send_to_caller",
            "description": (
                "Signal that you have completed your assigned task and return your final result "
                "to the agent that delegated this task to you. "
                "Call this ONCE when your work is fully done — the runtime will terminate your "
                "execution loop immediately and forward the content to your caller."
            ),
            "parameters": {
                "type": "object",
                "properties": props,
                "required": ["content"],
            },
            "tool_category": "workflow_transition",
        }]

    def on_execute_tool(self, tool_name: str, arguments: Dict[str, Any], **kwargs) -> Dict[str, Any] | None:
        if tool_name != "send_to_caller":
            return None

        content = arguments.get("content", "")

        # Emit via hook so observability plugins can record the sub-agent's
        # final output as an agent-communication event.
        if hasattr(self, "agent"):
            self.agent.plugins.execute_hooks(
                "user_output",
                content,
                event_type="agent_response",
                agent_id=self.agent_id,
            )

        result: Dict[str, Any] = {
            "status": "ok",
            "tool": tool_name,
            "data": {"message": f"Result sent to caller ({len(content)} chars)"},
            "content": content,  # Runtime reads this field to set llm_content
        }

        # Forward reasoning_context only when share_reasoning is active.
        # If the flag is off, silently drop the field even if the LLM provided it:
        # the schema won't expose it, but defensive drop ensures no accidental leak
        # if the model hallucinates the field.
        if self._share_reasoning:
            reasoning = (
                arguments.get("reasoning_context")
                or arguments.get("reasoning", "")
            )
            if reasoning:
                result["reasoning"] = str(reasoning)

        return result

    # -- Legacy ToolContract interface -----------------------------------

    def list_tools(self) -> List[Dict[str, Any]]:
        return self.on_collect_tools()

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        result = self.on_execute_tool(tool_name, arguments)
        if result is None:
            raise ValueError(f"Tool '{tool_name}' not handled by SendToCallerTool")
        return result

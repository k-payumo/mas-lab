"""SupervisedWorkflow — external loop execution topology.

.. warning::
    **Not for production use in distributed or high-availability deployments.**
    Loop state (conversation history, current agent, round counter) lives in the
    caller process.  This is incompatible with horizontal scaling, crash
    recovery, or any deployment where a second process must resume mid-loop.
    Use ``DynamicWorkflow`` (the default) for production.  Supervised mode is
    retained for LangGraph benchmark parity and single-process research use.

The supervised workflow re-invokes the entry agent after each sub-agent
finishes, feeding results back until the entry agent signals DONE.  This
produces a LangGraph-style span topology: N+1 orchestrator spans at the same
depth, one per routing decision.

Design
──────
The workflow is *DP-agnostic*: the orchestrator can use any DesignPattern (ReAct,
CoT, …).  The only requirement is that its LLM output contains a routing
block:

    {"type": "route", "next_agent": "<agent_id>", "task": "<task>"}
    {"type": "done",  "content":   "<final answer>"}

The workflow injects supervisor instructions into the user prompt (not the system
prompt, so it does not depend on how the DP assembles the system message) and
parses the LLM's ``response["content"]`` directly.

Sub-agents receive only the task string — they are unaware of the supervisor
loop and use whatever DP they are configured with.

OTel topology produced::

    {app}.workflow
      ├── orchestrator.agent   [turn 1 — route to sre]
      ├── sre.agent
      ├── orchestrator.agent   [turn 2 — route to comms]
      ├── comms.agent
      └── orchestrator.agent   [turn 3 — done]

Configuration
─────────────
In ``mas.yaml`` or overlay::

    spec:
      workflow: supervised          # select this workflow
      workflow_config:
        max_rounds: 10              # optional, default 10
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.coordination_contract import CoordinationContract, CoordinationRuntimeContext

from ..core_plugins import TypeAPlugin
from ..routing_plugin import RoutingPlugin
from .helpers import (
    build_supervisor_prompt,
    extract_routing_decision,
)

logger = logging.getLogger(__name__)

# Backward-compat aliases — the test file imports these by name.
_extract_routing_decision = extract_routing_decision
_build_supervisor_prompt = build_supervisor_prompt


# ---------------------------------------------------------------------------
# Enforcement: topology-aware delegation tool filtering via RoutingPlugin
# ---------------------------------------------------------------------------
# Replaced the temporary ``_DelegationToolFilter`` (blanket strip of all
# ``delegate_to_*`` tools) with ``RoutingPlugin`` which provides the same
# guarantee but topology-aware: only delegation tools for targets NOT in the
# agent's declared edge set are stripped.
#
# In supervised mode the entry agent routes via structured JSON output (not
# tool calls), so its edge set is intentionally empty — all delegation tools
# are removed.  Sub-agents that DO use tool-based delegation retain their
# allowed tools.


# ---------------------------------------------------------------------------
# Plugin
# ---------------------------------------------------------------------------

class SupervisedWorkflow(TypeAPlugin, CoordinationContract):
    """External supervisor loop — re-invokes orchestrator after each sub-agent.

    Parameters
    ----------
    max_rounds:
        Hard limit on supervisor turns.  Raises ``RuntimeError`` if exceeded.
    """

    plugin_id: str = "workflow:supervised@v1"
    implements = ["workflow"]

    #: Registry name for the routing governance plugin.
    _FILTER_NAME: str = "_supervisor_routing_plugin"

    def __init__(self, max_rounds: int = 10) -> None:
        self._max_rounds = max_rounds

    def run(self, runtime: CoordinationRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        """Drive the supervisor loop until the orchestrator signals DONE."""
        entry_agent_id = runtime.config.get("mas", {}).get("entry_agent", "coordinator")
        original_prompt: str = task.get("prompt", "")
        history: List[Dict[str, Any]] = []

        # Register the RoutingPlugin on the orchestrator.
        # In supervised mode the entry agent routes via JSON, not tools, so we
        # set its edge set to EMPTY — all delegate_to_* tools are stripped.
        # ``register_plugin`` is idempotent-by-name so repeated calls are safe.
        # We deregister in ``finally`` to ensure the plugin does not survive
        # this run() call (e.g. if the runtime is reused in a different topology
        # or the workflow raises mid-execution).
        entry_agent = runtime.agents.get(entry_agent_id)
        filter_registered = False
        if entry_agent is not None:
            # Entry agent gets empty edge set → all delegation tools stripped.
            routing = RoutingPlugin(
                edges={entry_agent_id: frozenset()},
                hide_forbidden_tools=True,
                agent_id=entry_agent_id,
            )
            entry_agent.register_plugin(
                routing,
                name=self._FILTER_NAME,
                priority=5,   # TRANSFORMATION phase, before DP hooks
            )
            filter_registered = True

        last_response: Dict[str, Any] = {}
        try:
            for turn in range(self._max_rounds):
                current_prompt = _build_supervisor_prompt(
                    original_prompt, history, runtime.agents
                )
                logger.info(
                    "[supervised-workflow] turn %d/%d → %s",
                    turn + 1, self._max_rounds, entry_agent_id,
                )

                response = runtime.bus.send(
                    entry_agent_id,
                    {**task, "prompt": current_prompt},
                )
                last_response = response

                content = response.get("content", "")
                routing = _extract_routing_decision(content)

                if routing is None:
                    logger.error(
                        "[supervised-workflow] turn %d: parse_error — no routing block "
                        "found in LLM output; stopping.  Raw output: %.200s",
                        turn + 1, content,
                    )
                    return {**response, "exit_reason": "parse_error"}

                if routing.get("type") == "done":
                    logger.info("[supervised-workflow] turn %d: DONE", turn + 1)
                    return {**response, "content": routing.get("content", content)}

                next_agent = routing.get("next_agent", "")
                sub_task = routing.get("task", original_prompt)

                if not next_agent or next_agent not in runtime.agents:
                    logger.warning(
                        "[supervised-workflow] turn %d: unknown next_agent=%r — stopping",
                        turn + 1, next_agent,
                    )
                    return response

                logger.info(
                    "[supervised-workflow] turn %d: ROUTE %s → %s: %s",
                    turn + 1, entry_agent_id, next_agent, sub_task[:80],
                )
                sub_response = runtime.bus.send(next_agent, {"prompt": sub_task})
                history.append(
                    {"agent": next_agent, "result": sub_response.get("content", str(sub_response))}
                )

            raise RuntimeError(
                f"SupervisedWorkflow: max_rounds={self._max_rounds} exceeded without DONE"
            )
        finally:
            if filter_registered and entry_agent is not None:
                entry_agent.unregister_plugin(self._FILTER_NAME)


# Register with the CoordinationContract factory.
CoordinationContract.register_impl("supervised", SupervisedWorkflow)

"""SupervisorMainLoop — external loop execution topology.

.. warning::
    **Not for production use in distributed or high-availability deployments.**
    Loop state (conversation history, current agent, round counter) lives in the
    caller process.  This is incompatible with horizontal scaling, crash
    recovery, or any deployment where a second process must resume mid-loop.
    Use ``SimpleMainLoop`` (the default) for production.  Supervisor mode is
    retained for LangGraph benchmark parity and single-process research use.

The supervisor main-loop re-invokes the entry agent after each sub-agent
finishes, feeding results back until the entry agent signals DONE.  This
produces a LangGraph-style span topology: N+1 orchestrator spans at the same
depth, one per routing decision.

Design
──────
The loop is *DP-agnostic*: the orchestrator can use any DesignPattern (ReAct,
CoT, …).  The only requirement is that its LLM output contains a routing
block:

    {"type": "route", "next_agent": "<agent_id>", "task": "<task>"}
    {"type": "done",  "content":   "<final answer>"}

The loop injects supervisor instructions into the user prompt (not the system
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
      main_loop: supervisor          # select this loop
      main_loop_config:
        max_rounds: 10              # optional, default 10
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.mainloop_contract import MainLoopContract, MainLoopRuntimeContext
from .core_plugins import TypeAPlugin
from .routing_plugin import RoutingPlugin

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Routing JSON helpers  (shared with nothing — no DP dependency)
# ---------------------------------------------------------------------------

_VALID_TYPES = frozenset({"route", "done"})


def _extract_routing_decision(text: str) -> Optional[Dict[str, Any]]:
    """Extract the first routing JSON block from LLM output.

    Tries in order:

    1. JSON fence block — fast path for well-behaved LLM output::

           ```json
           {"type": "route", ...}
           ```

    2. Depth-agnostic scan — finds any JSON object containing a ``"type"``
       key, including objects with arbitrarily nested dicts.  Uses
       ``json.JSONDecoder.raw_decode`` which correctly handles nested braces,
       replacing the previous ``[^{}]*`` regex that silently failed on them.

    Returns ``None`` only when no valid routing block is present.  Callers
    MUST treat ``None`` as a parse failure, not as an implicit DONE.
    """
    # 1. Fenced block (fast path).
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        try:
            obj = json.loads(fence_match.group(1))
            if isinstance(obj, dict) and obj.get("type") in _VALID_TYPES:
                return obj
        except json.JSONDecodeError:
            pass

    # 2. Depth-agnostic scan via JSONDecoder.raw_decode.
    decoder = json.JSONDecoder()
    start = 0
    while True:
        brace = text.find("{", start)
        if brace == -1:
            break
        try:
            obj, end_pos = decoder.raw_decode(text, brace)
            if isinstance(obj, dict) and obj.get("type") in _VALID_TYPES:
                return obj
            start = end_pos
        except json.JSONDecodeError:
            start = brace + 1

    return None


def _build_supervisor_prompt(
    original: str,
    history: List[Dict[str, Any]],
    agents: Dict[str, Any],
) -> str:
    """Assemble the prompt sent to the orchestrator on each supervisor turn.

    The prompt contains:
    - The original user request
    - Results from sub-agents so far (if any)
    - The agent directory (derived from runtime.agents)
    - Routing instructions
    """
    agent_lines = "\n".join(f"  - {aid}" for aid in sorted(agents))
    agent_section = f"Available sub-agents:\n{agent_lines}" if agents else "No sub-agents registered."

    instructions = (
        "\n\n## Supervisor Turn\n\n"
        f"{agent_section}\n\n"
        "Output exactly ONE JSON block (no tool calls):\n"
        '  Route: {"type": "route", "next_agent": "<id>", "task": "<self-contained task>"}\n'
        '  Done:  {"type": "done",  "content": "<final answer>"}\n'
    )

    if not history:
        return original + instructions

    lines = [f"## Original Task\n\n{original}\n\n## Sub-agent Results\n"]
    for i, item in enumerate(history, 1):
        lines.append(f"[Turn {i}] **{item['agent']}**:\n{item['result']}\n")
    lines.append("\nBased on the above, decide the next step or provide the final answer.")
    return "\n".join(lines) + instructions


# ---------------------------------------------------------------------------
# Enforcement: topology-aware delegation tool filtering via RoutingPlugin
# ---------------------------------------------------------------------------
# Replaced the temporary ``_DelegationToolFilter`` (blanket strip of all
# ``delegate_to_*`` tools) with ``RoutingPlugin`` which provides the same
# guarantee but topology-aware: only delegation tools for targets NOT in the
# agent's declared edge set are stripped.
#
# In supervisor mode the entry agent routes via structured JSON output (not
# tool calls), so its edge set is intentionally empty — all delegation tools
# are removed.  Sub-agents that DO use tool-based delegation retain their
# allowed tools.


# ---------------------------------------------------------------------------
# Plugin
# ---------------------------------------------------------------------------

class SupervisorMainLoop(TypeAPlugin, MainLoopContract):
    """External supervisor loop — re-invokes orchestrator after each sub-agent.

    Parameters
    ----------
    max_rounds:
        Hard limit on supervisor turns.  Raises ``RuntimeError`` if exceeded.
    """

    plugin_id: str = "main_loop:supervisor@v1"
    implements = ["main_loop"]

    #: Registry name for the routing governance plugin.
    _FILTER_NAME: str = "_supervisor_routing_plugin"

    def __init__(self, max_rounds: int = 10) -> None:
        self._max_rounds = max_rounds

    def run(self, runtime: MainLoopRuntimeContext, task: Dict[str, Any]) -> Dict[str, Any]:
        """Drive the supervisor loop until the orchestrator signals DONE."""
        entry_agent_id = runtime.config.get("mas", {}).get("entry_agent", "coordinator")
        original_prompt: str = task.get("prompt", "")
        history: List[Dict[str, Any]] = []

        # Register the RoutingPlugin on the orchestrator.
        # In supervisor mode the entry agent routes via JSON, not tools, so we
        # set its edge set to EMPTY — all delegate_to_* tools are stripped.
        # ``register_plugin`` is idempotent-by-name so repeated calls are safe.
        # We deregister in ``finally`` to ensure the plugin does not survive
        # this run() call (e.g. if the runtime is reused in a different topology
        # or the loop raises mid-execution).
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
                    "[supervisor-loop] turn %d/%d → %s",
                    turn + 1, self._max_rounds, entry_agent_id,
                )

                response = runtime.bus.send(
                    entry_agent_id,
                    {**task, "prompt": current_prompt},
                )
                last_response = response

                content = response.get("content", "")
                routing = _extract_routing_decision(content)

                # routing is None means the PARSER found no valid JSON block —
                # this is a format/parse failure, NOT an implicit completion.
                # We log at ERROR and surface exit_reason so the caller can
                # distinguish "task done" from "model ignored format instructions".
                if routing is None:
                    logger.error(
                        "[supervisor-loop] turn %d: parse_error — no routing block "
                        "found in LLM output; stopping.  Raw output: %.200s",
                        turn + 1, content,
                    )
                    return {**response, "exit_reason": "parse_error"}

                if routing.get("type") == "done":
                    logger.info("[supervisor-loop] turn %d: DONE", turn + 1)
                    return {**response, "content": routing.get("content", content)}

                next_agent = routing.get("next_agent", "")
                sub_task = routing.get("task", original_prompt)

                if not next_agent or next_agent not in runtime.agents:
                    logger.warning(
                        "[supervisor-loop] turn %d: unknown next_agent=%r — stopping",
                        turn + 1, next_agent,
                    )
                    return response

                logger.info(
                    "[supervisor-loop] turn %d: ROUTE %s → %s: %s",
                    turn + 1, entry_agent_id, next_agent, sub_task[:80],
                )
                sub_response = runtime.bus.send(next_agent, {"prompt": sub_task})
                history.append(
                    {"agent": next_agent, "result": sub_response.get("content", str(sub_response))}
                )

            raise RuntimeError(
                f"SupervisorMainLoop: max_rounds={self._max_rounds} exceeded without DONE"
            )
        finally:
            if filter_registered and entry_agent is not None:
                entry_agent.unregister_plugin(self._FILTER_NAME)


# Register with the MainLoopContract factory.
MainLoopContract.register_impl("supervisor", SupervisorMainLoop)

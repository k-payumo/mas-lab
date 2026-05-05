"""DPPhaseTracingPlugin — TypeE OBSERVABILITY plugin for FSM phase transitions.

Emits ``dp.phase.transition`` OTel span *events* (zero new spans) at every
hook boundary to make the FSM phase sequence fully observable in traces.

How it works:
  ``AgentState.dp_state`` carries the live ``DPState`` populated by the
  runtime before every hook dispatch. The plugin reads ``current_phase``
  directly — no guesswork.

  - ``pre_llm_call``  : captures ``from_phase`` before the LLM decides
  - ``post_tool_call``: reads ``to_phase`` after the DP has already
    updated the state (``pattern.on_action_result`` ran first)

  When no design pattern is active (``dp_state is None``), the plugin
  emits nothing — there is no FSM to trace.

Registration:
    runtime.register_plugin(DPPhaseTracingPlugin())

    Alternatively, declare it in the agent YAML manifest:
        plugins:
          - module_path: "mas.runtime.plugins.dp_phase_tracing"
            class_name: "DPPhaseTracingPlugin"
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

try:
    from opentelemetry import trace as _otel_trace

    _OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover
    _OTEL_AVAILABLE = False

from ..core_plugins import BasePlugin


class DPPhaseTracingPlugin(BasePlugin):
    """TypeE OBSERVABILITY — dp.phase.transition span events.

    Reads the live DPState from AgentState to emit exact FSM phase transitions
    into OTel without modifying any existing design-pattern plugin or creating
    new spans.

    priority = 90  →  OBSERVABILITY phase, fail-open, return value ignored.
    """

    priority: int = 90

    def __init__(self) -> None:
        # keyed by agent_id: (phase_str, dp_id) captured at pre_llm_call
        self._from_phase_store: Dict[str, Tuple[str, str]] = {}

    # ------------------------------------------------------------------
    # Hook: pre_llm_call  (kwargs: step, agent_id, state)
    # Capture current_phase as from_phase BEFORE the LLM generates an action.
    # ------------------------------------------------------------------

    def on_post_context_assembly(self, data: Any, **kwargs: Any) -> None:
        """Capture FSM from_phase after context assembly (before LLM decides)."""
        if not _OTEL_AVAILABLE:
            return
        span = _otel_trace.get_current_span()
        if span is None or not span.is_recording():
            return

        agent_id: str = kwargs.get("agent_id", "")
        step: int = kwargs.get("step", 0)
        state = kwargs.get("state")
        dp_state = getattr(state, "dp_state", None)

        if dp_state is None:
            return  # no FSM active, nothing to trace

        phase_str = dp_state.current_phase.value
        dp_id = getattr(dp_state, "dp_id", "")

        # Store for use in on_post_tool_call (which fires after pattern.on_action_result).
        self._from_phase_store[agent_id] = (phase_str, dp_id)

        span.add_event(
            "dp.phase.transition",
            {
                "dp.from_phase": phase_str,
                "dp.to_phase": "DECIDE",
                "dp.trigger": "post_context_assembly",
                "dp.step": step,
                "dp.agent_id": agent_id,
                "dp.dp_id": dp_id,
            },
        )

    # ------------------------------------------------------------------
    # Hook: post_tool_call  (kwargs: tool_name, agent_id, run_id, step, tool_category, state)
    # pattern.on_action_result() has already run → dp_state.current_phase is the real to_phase.
    # ------------------------------------------------------------------

    def on_post_tool_call(self, data: Any, **kwargs: Any) -> None:
        if not _OTEL_AVAILABLE:
            return
        span = _otel_trace.get_current_span()
        if span is None or not span.is_recording():
            return

        agent_id: str = kwargs.get("agent_id", "")
        state = kwargs.get("state")
        dp_state = getattr(state, "dp_state", None)

        if dp_state is None:
            return  # no FSM active, nothing to trace
        if agent_id not in self._from_phase_store:
            return  # pre_llm_call was also a no-op, skip

        from_phase, dp_id = self._from_phase_store.pop(agent_id)
        to_phase = dp_state.current_phase.value
        dp_id = dp_id or getattr(dp_state, "dp_id", "")

        span.add_event(
            "dp.phase.transition",
            {
                "dp.from_phase": from_phase,
                "dp.to_phase": to_phase,
                "dp.trigger": "post_tool_call",
                "dp.tool_name": kwargs.get("tool_name", ""),
                "dp.step": kwargs.get("step", 0),
                "dp.agent_id": agent_id,
                "dp.dp_id": dp_id,
                "dp.tool_category": kwargs.get("tool_category", ""),
            },
        )

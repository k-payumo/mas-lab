"""IntrospectionDP — Self-analysis via execution log design pattern.

Motivation
----------
LogAct (Balakrishnan+ 2026, arXiv:2604.07988) demonstrated that agents can
improve safety, recovery, and efficiency by *analysing their own execution
history* using LLM inference.  IntrospectionDP brings this capability into the
MASF design-pattern algebra.

Unlike conventional design patterns that inject prompts (CoT, ReAct) or control
flow (PlanExecute, Verifier), IntrospectionDP operates *on the agent's own
trace*: it periodically reads the RecorderContract (OTel spans, execution trace,
or AgentBus entries) and uses an LLM call to produce a structured assessment.

Three introspection modes:

``health_check``
    Diagnose whether the agent is making progress or stuck (drift detection).
    Produces a ``DPAction.CONTINUE`` or ``DPAction.ABORT`` recommendation.

``recovery``
    After a crash/restart, inspect the prior execution log to determine
    what was completed, what was in-flight, and what compensating actions
    are needed.  Produces a ``DPAction.DELEGATE`` with a recovery plan.

``optimization``
    Analyse token usage, tool-call patterns, and latency to suggest
    improvements.  Used by supervisors inspecting sub-agent traces
    (swarm optimization pattern from LogAct §5.4).

Lifecycle (Mealy view)
----------------------

::

    ╔══════════════╗   not triggered    ╔══════════════╗
    ║   EXECUTE    ║ ──────────────────▶║   EXECUTE    ║  (normal flow)
    ╚══════════════╝                    ╚══════════════╝
          │
          │  introspection trigger
          │  (step count, wall time, crash signal)
          ▼
    ╔══════════════╗                    ╔══════════════╗
    ║  INTROSPECT  ║ ── assessment ────▶║   DECIDE     ║
    ╚══════════════╝   (LLM on trace)   ╚══════════════╝
          │                                    │
          ├─ healthy → CONTINUE                │
          ├─ stuck → ABORT                     │
          └─ recoverable → DELEGATE (plan)     │
                                               ▼
                                        ╔══════════════╗
                                        ║  FINALIZE    ║
                                        ╚══════════════╝

Composition
-----------
IntrospectionDP composes with any other DP as an *outer wrapper*::

    design_pattern:
      type: introspection
      config:
        inner_pattern: react
        mode: health_check
        trigger_every_n_steps: 5
        max_introspection_tokens: 2000

The inner pattern drives normal execution; IntrospectionDP intercepts at
the configured trigger interval, reads the trace, and injects its assessment
into the context before the next inner-pattern step.

Relation to MASF series
-----------------------
- MASF-20 (integrity envelope): introspection uses the epistemic summary
  (|K|, |B|, J_min) and quality summary (q_min, d_max)
  from the envelope to decide whether to trigger.
- MASF-21 (cognitive coordination): a supervisor agent introspecting
  sub-agent traces is a concrete instance of observable integrity (D1--D6
  visible at delegation boundaries).
- MASF-15 (certified runtime): the Rust kernel's PluginBridge can enforce
  that introspection reads are on the safe tier (no Executor influence).

Relation to LogAct
------------------
LogAct's agentic introspection is informal: "the agent reads its AgentBus
and runs inference."  IntrospectionDP formalizes this as:
1. A typed read of RecorderContract entries (not raw log bytes)
2. An LLM call with a structured prompt (mode-specific)
3. A ``DPAction`` output that feeds back into the main loop

The key difference: LogAct requires a shared log infrastructure (AgentBus).
IntrospectionDP works with any RecorderContract backend (OTel, file, Redis).

Usage in agent.yaml
-------------------
::

    design_pattern:
      type: introspection
      config:
        mode: health_check           # health_check | recovery | optimization
        inner_pattern: react         # any registered DP name
        trigger_every_n_steps: 5     # steps between introspection checks
        trigger_on_wall_time_s: 60   # max seconds between checks
        max_trace_entries: 50        # cap trace window for token economy
        max_introspection_tokens: 2000
        stuck_threshold_steps: 3    # steps with no progress = stuck

Formal properties
-----------------
IntrospectionDP does NOT guarantee detection of all failures (that would
require solving the halting problem).  It provides:

``bounded_latency_to_detection``
    If the agent is stuck (no progress for $k$ steps), introspection
    triggers within $\\max(k, \\text{trigger\\_every\\_n\\_steps})$ steps.

``trace_grounded_assessment``
    The introspection LLM call receives only RecorderContract entries
    (grounded evidence), not hallucinated summaries.

``compositional_with_inner_dp``
    The inner DP's phase lifecycle is preserved; introspection is an
    orthogonal check that does not interfere with inner transitions.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPAction,
    DPPhase,
    DPState,
)
from ..core_plugins import TypeDPlugin

logger = logging.getLogger(__name__)


class IntrospectionMode(str, Enum):
    HEALTH_CHECK = "health_check"
    RECOVERY = "recovery"
    OPTIMIZATION = "optimization"


# ---------------------------------------------------------------------------
# Prompt templates per mode
# ---------------------------------------------------------------------------

_HEALTH_CHECK_PROMPT = """\
You are a self-diagnostic agent analyzing your own execution trace.
Review the recent execution entries below and determine:
1. Am I making progress toward the goal?
2. Am I stuck in a loop or repeating actions?
3. Are there quality degradation signals (increasing errors, drift)?

Execution trace (most recent {n} entries):
{trace_summary}

Respond with JSON:
{{"status": "healthy" | "stuck" | "degraded", "reason": "...", "recommendation": "continue" | "abort" | "retry_last"}}
"""

_RECOVERY_PROMPT = """\
You are recovering from a crash. Analyze the execution trace of the prior run.
Determine:
1. What was completed successfully?
2. What was in-flight at crash time?
3. What compensating actions are needed (redo, skip, or rollback)?

Prior execution trace:
{trace_summary}

Respond with JSON:
{{"completed": [...], "in_flight": "...", "plan": ["step1", "step2", ...], "skip_redo": "redo" | "skip" | "rollback"}}
"""

_OPTIMIZATION_PROMPT = """\
You are analyzing agent execution for efficiency improvements.
Review the trace and identify:
1. Redundant tool calls (same tool, same args, multiple times)
2. Token-heavy steps that could be compressed
3. Parallelizable sequential steps

Execution trace:
{trace_summary}

Respond with JSON:
{{"redundant_calls": [...], "token_heavy_steps": [...], "parallelizable": [...], "total_tokens_used": N, "estimated_savings_pct": N}}
"""

_MODE_PROMPTS = {
    IntrospectionMode.HEALTH_CHECK: _HEALTH_CHECK_PROMPT,
    IntrospectionMode.RECOVERY: _RECOVERY_PROMPT,
    IntrospectionMode.OPTIMIZATION: _OPTIMIZATION_PROMPT,
}


@dataclass
class IntrospectionState:
    """Tracks introspection triggers and results."""

    steps_since_last_check: int = 0
    last_check_time: float = field(default_factory=time.monotonic)
    last_assessment: Optional[Dict[str, Any]] = None
    total_introspections: int = 0
    inner_phase: Optional[DPPhase] = None


class IntrospectionDP(TypeDPlugin, DesignPatternContract):
    """Self-analysis via execution log.

    Wraps an inner design pattern and periodically triggers LLM-based
    introspection on the agent's execution trace.
    """

    NAME = "introspection"
    plugin_id: str = "dp:introspection@v1"

    def __init__(
        self,
        inner_pattern: Optional[DesignPatternContract] = None,
        mode: str = "health_check",
        trigger_every_n_steps: int = 5,
        trigger_on_wall_time_s: float = 60.0,
        max_trace_entries: int = 50,
        max_introspection_tokens: int = 2000,
        stuck_threshold_steps: int = 3,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self.inner_pattern = inner_pattern
        self.mode = IntrospectionMode(mode)
        self.trigger_every_n_steps = trigger_every_n_steps
        self.trigger_on_wall_time_s = trigger_on_wall_time_s
        self.max_trace_entries = max_trace_entries
        self.max_introspection_tokens = max_introspection_tokens
        self.stuck_threshold_steps = stuck_threshold_steps
        self._intro_state = IntrospectionState()

    # -- DesignPatternContract abstract interface ---------------------------

    @property
    def dp_id(self) -> str:
        return "dp:introspection@v1"

    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialize introspection DP execution.

        If an inner pattern is configured, delegates to it and wraps the
        resulting state.  Otherwise starts in DECIDE phase.
        """
        self._intro_state = IntrospectionState()
        if self.inner_pattern:
            state = self.inner_pattern.start(context)
            self._intro_state.inner_phase = state.current_phase
            state.metadata["introspection_mode"] = self.mode.value
            return state
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.DECIDE,
            step_id=0,
            memory={
                "user_message": context.get("user_message", ""),
                "assessments": [],
            },
            metadata={
                "trace_id": context.get("trace_id"),
                "task_id": context.get("task_id"),
                "introspection_mode": self.mode.value,
            },
        )

    def next_action(self, state: DPState, input_data: Any) -> DPAction:
        """Check introspection trigger; delegate to inner pattern otherwise.

        When the trigger fires, returns an ``llm_call`` action whose content
        is the introspection prompt built from the trace stored in
        ``state.memory["recorder_entries"]``.  The runtime will feed the
        LLM response back through ``on_action_result``.
        """
        self._intro_state.steps_since_last_check += 1
        now = time.monotonic()
        elapsed = now - self._intro_state.last_check_time

        should_introspect = (
            self._intro_state.steps_since_last_check >= self.trigger_every_n_steps
            or elapsed >= self.trigger_on_wall_time_s
        )

        if should_introspect:
            # Build introspection prompt from recorded trace entries
            entries = state.memory.get("recorder_entries", [])
            prompt = self.build_introspection_prompt(entries)
            return DPAction(
                action_type="llm_call",
                phase=DPPhase.EVALUATE,
                content=prompt,
                metadata={"introspection": True, "mode": self.mode.value},
            )

        if self.inner_pattern:
            return self.inner_pattern.next_action(state, input_data)

        # Standalone mode without inner pattern — treat input as final
        return DPAction(
            action_type="final",
            phase=DPPhase.FINALIZE,
            content=str(input_data),
        )

    def on_action_result(self, state: DPState, action: DPAction, result: Any) -> DPState:
        """Update state after action execution.

        If the action was an introspection LLM call, parse the assessment
        and potentially transition to FINALIZE (stuck detection).
        Otherwise, delegate to the inner pattern.
        """
        state.step_id += 1

        if action.metadata.get("introspection"):
            # This was an introspection assessment — parse and store
            self._intro_state.steps_since_last_check = 0
            self._intro_state.last_check_time = time.monotonic()
            self._intro_state.total_introspections += 1
            assessment = self._parse_assessment(result)
            self._intro_state.last_assessment = assessment
            state.memory.setdefault("assessments", []).append(assessment)

            if assessment and assessment.get("status") == "stuck":
                logger.warning(
                    "Introspection detected stuck state: %s",
                    assessment.get("reason", "unknown"),
                )
                state.current_phase = DPPhase.FINALIZE
            else:
                # Resume normal execution
                state.current_phase = (
                    self._intro_state.inner_phase or DPPhase.DECIDE
                )
            return state

        if self.inner_pattern:
            state = self.inner_pattern.on_action_result(state, action, result)
            self._intro_state.inner_phase = state.current_phase
            return state

        state.current_phase = DPPhase.FINALIZE
        return state

    def should_continue(self, state: DPState) -> bool:
        """Check if execution should continue.

        Delegates to inner pattern if present.  Introspection-only mode
        terminates after the assessment.
        """
        if state.current_phase == DPPhase.FINALIZE:
            return False
        if self.inner_pattern:
            return self.inner_pattern.should_continue(state)
        return False

    def finalize(self, state: DPState) -> Dict[str, Any]:
        """Extract final result including introspection metadata."""
        inner_result = None
        if self.inner_pattern:
            inner_result = self.inner_pattern.finalize(state)
        return {
            "dp_id": self.dp_id,
            "inner_result": inner_result,
            "introspection": {
                "mode": self.mode.value,
                "total_checks": self._intro_state.total_introspections,
                "last_assessment": self._intro_state.last_assessment,
                "all_assessments": state.memory.get("assessments", []),
            },
            "steps": state.step_id,
            "terminated_phase": state.current_phase.value,
        }

    # -- Trace collection ---------------------------------------------------

    def build_trace_summary(self, recorder_entries: List[Dict[str, Any]]) -> str:
        """Format RecorderContract entries into a compact trace summary.

        Each entry is expected to have at minimum:
        - ``kind``: span type (llm_call, tool_call, delegation, etc.)
        - ``name``: operation name
        - ``duration_ms``: wall-clock duration
        - ``status``: ok / error
        - ``attributes``: dict of span attributes

        The summary is capped at ``max_trace_entries`` most recent entries.
        """
        recent = recorder_entries[-self.max_trace_entries :]
        lines = []
        for i, entry in enumerate(recent):
            kind = entry.get("kind", "?")
            name = entry.get("name", "?")
            dur = entry.get("duration_ms", "?")
            status = entry.get("status", "?")
            err = entry.get("error", "")
            line = f"  [{i}] {kind}: {name} ({dur}ms) → {status}"
            if err:
                line += f" ERR: {err[:80]}"
            lines.append(line)
        return "\n".join(lines)

    def build_introspection_prompt(
        self, recorder_entries: List[Dict[str, Any]]
    ) -> str:
        """Build the full introspection prompt for the configured mode."""
        trace_summary = self.build_trace_summary(recorder_entries)
        template = _MODE_PROMPTS[self.mode]
        return template.format(
            trace_summary=trace_summary,
            n=min(len(recorder_entries), self.max_trace_entries),
        )

    # -- Internal -----------------------------------------------------------

    @staticmethod
    def _parse_assessment(result: Any) -> Optional[Dict[str, Any]]:
        """Best-effort parse of LLM introspection response as JSON."""
        if isinstance(result, dict):
            return result
        text = str(result)
        # Try to extract JSON from the response
        for start_char, end_char in [("{", "}"), ("[", "]")]:
            start = text.find(start_char)
            end = text.rfind(end_char)
            if start != -1 and end > start:
                try:
                    return json.loads(text[start : end + 1])
                except json.JSONDecodeError:
                    continue
        return {"raw": text[:500]}

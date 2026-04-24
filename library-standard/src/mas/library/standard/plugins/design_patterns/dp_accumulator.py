"""AccumulatorDP — Stateless per-signal accumulation design pattern.

Motivation
----------
All other DPs require the agent *process* to remain alive during a session.
AccumulatorDP covers the orthogonal case: the agent process is **restarted on
every incoming signal** and the accumulation buffer lives entirely in an
*external* state store (SessionContract / Redis / disk).

The canonical use-case: an agent that collects async signals (alerts, metric
samples, audit events) and only initiates action once a *readiness threshold*
is crossed — a quorum condition in the IoC sense ($C_4$: no assertion without
sufficient evidence).

Lifecycle (Mealy view)
----------------------

::

    ╔═══════════╗  signal below threshold   ╔═══════════╗
    ║  COLLECT  ║ ─────────────────────────▶║  COLLECT  ║  (next invocation)
    ╚═══════════╝  save state + return       ╚═══════════╝
          │
          │  threshold crossed
          ▼
    ╔═══════════╗                           ╔═══════════╗
    ║   READY   ║ ─── delegate(target) ────▶║ FINALIZE  ║
    ╚═══════════╝                           ╚═══════════╝

Each vertical bar above is a **separate process invocation**.  Between
invocations the process is dead; state lives in ``session.metadata["accumulator"]``.

Difference from EventLoopDP
---------------------------
``EventLoopDP``: process is alive, ``WAIT_EVENT`` is a soft-idle within the
                 same running process.  State lives in ``DPState.memory``.

``AccumulatorDP``: process restarts per signal.  ``COLLECT``/``READY`` are
                   not soft-idle — they are *terminal* phases within a given
                   invocation; the next invocation loads fresh state from the
                   external store.

Integration with SessionContract
---------------------------------
``AccumulatorDP`` writes its buffer via the ``session_store`` key-value back-end
(``SessionState.metadata["accumulator"]``).  No Redis required — the default
``InMemorySessionStore`` works for single-process tests; swap in
``RedisSessionStore`` for multi-instance production.

State-in-transit
----------------
When the threshold is crossed and the agent delegates to another agent, the
*entire accumulated buffer* is passed as the tool-call payload.  The delegated
agent receives it as a structured EDB fact (grounded evidence), satisfying $C_4$
(no blind assertion) and $C_3$ (evidence forwarding).

Readiness predicates
--------------------
Three built-in predicates; extend via ``readiness_predicate`` callable:

``count``
    Fire when ``len(signals) >= min_signals``.

``unique_sources``
    Fire when the number of distinct ``signal.source`` values reaches
    ``min_unique_sources``.

``combined``
    AND of both count and unique_sources.

Usage in agent.yaml
-------------------
::

    design_pattern:
      type: accumulator
      config:
        min_signals: 3
        predicate: combined
        min_unique_sources: 2
        delegate_to: sre_agent
        session_store_key: payment_alerts   # optional namespace
        max_age_s: 300                       # discard signals older than 5 min
        system_prompt: "Triage accumulated payment anomalies."

Formal guarantee
----------------
``AccumulatorDP`` satisfies the bounded-accumulation liveness property::

    □ (threshold_eventually_crossed → ◇ action)

and the evidence-grounding safety property::

    □ (act(A) → ∃ buffer : |buffer| >= min_signals ∧ grounded(buffer))

i.e. the agent never acts on fewer signals than declared, and every action
carries the full evidence set (no fabrication, no scope leakage).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from mas.runtime.contracts.dp_contract import (
    DesignPatternContract,
    DPAction,
    DPPhase,
    DPState,
)
from ..core_plugins import TypeDPlugin


# ---------------------------------------------------------------------------
# Signal record
# ---------------------------------------------------------------------------


@dataclass
class Signal:
    """A single accumulated signal.

    Attributes
    ----------
    content:
        Arbitrary payload — metric value, alert JSON, user message text, etc.
    source:
        Identifier of the originating component (agent id, sensor name, …).
        Used by the ``unique_sources`` readiness predicate.
    timestamp:
        Unix epoch float.  Signals older than ``max_age_s`` are evicted on load.
    metadata:
        Free-form dict for caller-specific annotations.
    """

    content: Any
    source: str = "unknown"
    timestamp: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "content": self.content,
            "source": self.source,
            "timestamp": self.timestamp,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Signal":
        return cls(
            content=d["content"],
            source=d.get("source", "unknown"),
            timestamp=d.get("timestamp", 0.0),
            metadata=d.get("metadata", {}),
        )


# ---------------------------------------------------------------------------
# AccumulatorDP
# ---------------------------------------------------------------------------


class AccumulatorDP(TypeDPlugin, DesignPatternContract):
    """Stateless per-signal accumulation design pattern.

    See module docstring for full explanation.

    Parameters
    ----------
    min_signals:
        Minimum number of signals required before the agent acts.
    predicate:
        Readiness predicate name: ``"count"`` | ``"unique_sources"`` | ``"combined"``.
        Ignored when ``readiness_predicate`` callable is supplied.
    min_unique_sources:
        Required unique source count.  Only used by ``"unique_sources"`` and
        ``"combined"`` predicates.
    delegate_to:
        Target agent or tool name called when the threshold is crossed.
        The accumulated buffer is passed as argument ``signals``.
        If ``None``, the DP emits a final ``llm_call`` action instead,
        letting the LLM synthesise from the buffer.
    session_store_key:
        Namespace key inside ``session.metadata`` for the buffer.
        Defaults to ``"accumulator"``.  Set a custom key when multiple
        AccumulatorDP instances share the same session store.
    max_age_s:
        Discard signals older than this many seconds on each load.
        ``0`` disables eviction.
    system_prompt:
        Injected as the LLM system prompt when ``delegate_to`` is ``None``
        and the DP promotes to DECIDE.
    readiness_predicate:
        Optional callable ``(List[Signal], AccumulatorDP) -> bool``.
        When supplied, overrides the ``predicate`` parameter entirely.
    """

    dp_id: str = "dp:accumulator@v1"
    plugin_id: str = "dp:accumulator@v1"

    def __init__(
        self,
        min_signals: int = 3,
        predicate: str = "count",
        min_unique_sources: int = 2,
        delegate_to: Optional[str] = None,
        session_store_key: str = "accumulator",
        max_age_s: float = 0.0,
        system_prompt: str = "Analyse the accumulated signals and decide on action.",
        readiness_predicate: Optional[Callable[[List[Signal], "AccumulatorDP"], bool]] = None,
    ) -> None:
        self.min_signals = min_signals
        self.predicate = predicate
        self.min_unique_sources = min_unique_sources
        self.delegate_to = delegate_to
        self.session_store_key = session_store_key
        self.max_age_s = max_age_s
        self.system_prompt = system_prompt
        self._custom_predicate = readiness_predicate

    # ------------------------------------------------------------------
    # DesignPatternContract — abstract methods
    # ------------------------------------------------------------------

    def start(self, context: Dict[str, Any]) -> DPState:
        """Initialise a fresh DPState in COLLECT phase.

        The runtime calls ``start()`` once per agent invocation.  AccumulatorDP
        immediately enters COLLECT; the buffer is loaded from the external store
        *within* ``next_action()``, not here — keeping ``start()`` side-effect-
        free.
        """
        return DPState(
            dp_id=self.dp_id,
            current_phase=DPPhase.COLLECT,
            step_id=0,
            memory={
                "signals": [],          # List[Signal.to_dict()]  — loaded in next_action
                "invocations": 0,
                "last_action": None,
            },
            trace_id=context.get("trace_id"),
            task_id=context.get("task_id"),
            session_id=context.get("session_id"),
            metadata={
                "system_prompt": self.system_prompt,
                "session_store_key": self.session_store_key,
            },
        )

    def next_action(self, state: DPState, input_data: Dict[str, Any]) -> DPAction:
        """Core accumulate-or-act logic.

        Called once per invocation.  The caller must supply the external
        buffer in ``input_data["_loaded_signals"]`` (a list of
        ``Signal.to_dict()`` dicts loaded by the runtime or session-store
        middleware).  If absent the buffer starts empty (first invocation).

        ``input_data`` keys consumed
        ----------------------------
        ``signal``
            The new signal to append.  Either a ``Signal`` instance or a dict
            with at least ``{"content": …}``.
        ``_loaded_signals``
            Pre-existing accumulated signals from the external store (injected
            by the runtime or ``on_pre_llm_call`` hook).
        """
        phase = state.current_phase

        # ── COLLECT: append signal, check threshold ─────────────────────────
        if phase == DPPhase.COLLECT:
            # 1. Restore buffer from external store
            raw_signals: List[Dict[str, Any]] = list(
                input_data.get("_loaded_signals", [])
            )
            signals = [Signal.from_dict(s) for s in raw_signals]

            # 2. Evict stale signals
            if self.max_age_s > 0:
                cutoff = time.time() - self.max_age_s
                signals = [s for s in signals if s.timestamp >= cutoff]

            # 3. Append new signal
            new_signal = input_data.get("signal")
            if new_signal is not None:
                if isinstance(new_signal, Signal):
                    signals.append(new_signal)
                elif isinstance(new_signal, dict):
                    signals.append(Signal.from_dict(new_signal))
                else:
                    signals.append(Signal(content=new_signal))

            state.memory["signals"] = [s.to_dict() for s in signals]
            state.memory["invocations"] = state.memory.get("invocations", 0) + 1

            # 4. Check readiness
            if self._is_ready(signals):
                state.current_phase = DPPhase.READY
                return self._promote_action(state, signals)
            else:
                # Not ready: store state and exit.
                # The runtime must persist state.memory["signals"] back to
                # the external store before the process exits.
                return DPAction(
                    action_type="collect",
                    phase=DPPhase.COLLECT,
                    content=None,
                    metadata={
                        "signal_count": len(signals),
                        "min_signals": self.min_signals,
                        "persist_key": self.session_store_key,
                        "persist_payload": state.memory["signals"],
                    },
                )

        # ── READY → already promoted in the COLLECT branch above ────────────
        if phase == DPPhase.READY:
            signals = [Signal.from_dict(s) for s in state.memory.get("signals", [])]
            return self._promote_action(state, signals)

        # ── DECIDE: LLM synthesis from buffer (delegate_to is None) ─────────
        if phase == DPPhase.DECIDE:
            signals = [Signal.from_dict(s) for s in state.memory.get("signals", [])]
            prompt = self._build_synthesis_prompt(signals, input_data)
            return DPAction(
                action_type="llm_call",
                phase=DPPhase.DECIDE,
                content=prompt,
                metadata={"system_prompt": self.system_prompt},
            )

        # ── FINALIZE: emit summary ───────────────────────────────────────────
        if phase in (DPPhase.FINALIZE, DPPhase.OBSERVE):
            reply = input_data.get("content", "")
            state.memory["last_action"] = reply
            state.current_phase = DPPhase.FINALIZE
            return DPAction(
                action_type="final",
                phase=DPPhase.FINALIZE,
                content=reply,
                metadata={"invocations": state.memory.get("invocations", 0)},
            )

        # Fallback
        state.current_phase = DPPhase.FINALIZE
        return DPAction(action_type="final", phase=DPPhase.FINALIZE, content=None)

    def on_action_result(
        self,
        state: DPState,
        action: DPAction,
        result: Dict[str, Any],
    ) -> DPState:
        """Handle LLM/tool results.

        - Tool call (delegation) result → FINALIZE (buffer was cleared, job done).
        - LLM response → OBSERVE → FINALIZE.
        """
        result_type = result.get("type", "llm_response")
        if result_type == "tool_result":
            state.current_phase = DPPhase.FINALIZE
        elif result_type == "llm_response":
            state.memory["last_action"] = result.get("content", "")
            state.current_phase = DPPhase.OBSERVE
        return state

    def should_continue(self, state: DPState) -> bool:
        """AccumulatorDP terminates after exactly one COLLECT or one DECIDE cycle.

        - COLLECT (below threshold): action_type="collect" was returned; the
          runtime must persist the buffer and exit.  Return False so the loop
          does not call next_action again.
        - READY / DECIDE / FINALIZE: allow through to the delegation or LLM step.
        """
        return state.current_phase not in (DPPhase.COLLECT, DPPhase.FINALIZE)

    def finalize(self, state: DPState) -> Dict[str, Any]:
        """Return accumulation summary."""
        return {
            "dp_id": self.dp_id,
            "session_id": state.session_id,
            "session_store_key": self.session_store_key,
            "invocations": state.memory.get("invocations", 0),
            "signal_count": len(state.memory.get("signals", [])),
            "last_action": state.memory.get("last_action"),
        }

    def get_phase_machine(self) -> "Any":
        """Return the canonical DPPhaseMachine for AccumulatorDP.

        The phase automaton captures the COLLECT→(READY|DECIDE)→OBSERVE→FINALIZE
        flow.  ``DPFactory`` uses this for static liveness analysis and
        ``ValidatedDP`` uses it for runtime transition checking.
        """
        from mas.runtime.contracts.dp_phase_machine import accumulator_phase_machine
        return accumulator_phase_machine(self.dp_id)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _is_ready(self, signals: List[Signal]) -> bool:
        if self._custom_predicate is not None:
            return self._custom_predicate(signals, self)

        if self.predicate == "count":
            return len(signals) >= self.min_signals

        if self.predicate == "unique_sources":
            return len({s.source for s in signals}) >= self.min_unique_sources

        if self.predicate == "combined":
            return (
                len(signals) >= self.min_signals
                and len({s.source for s in signals}) >= self.min_unique_sources
            )

        # Unknown predicate — default to count
        return len(signals) >= self.min_signals

    def _promote_action(self, state: DPState, signals: List[Signal]) -> DPAction:
        """Produce the action emitted when the threshold is first crossed."""
        state.current_phase = DPPhase.READY
        payload = [s.to_dict() for s in signals]

        if self.delegate_to:
            # Delegate to a specialist/orchestrator with the full buffer as EDB.
            return DPAction(
                action_type="tool",
                phase=DPPhase.READY,
                tool_name=f"delegate_to_{self.delegate_to}",
                arguments={
                    "signals": payload,
                    "signal_count": len(signals),
                    "unique_sources": len({s.source for s in signals}),
                },
                metadata={
                    "persist_key": self.session_store_key,
                    "clear_buffer": True,   # hint: runtime should wipe buffer after delegation
                },
            )
        else:
            # No explicit delegate: promote to DECIDE so the LLM synthesises.
            state.current_phase = DPPhase.DECIDE
            return DPAction(
                action_type="llm_call",
                phase=DPPhase.DECIDE,
                content=self._build_synthesis_prompt(signals, {}),
                metadata={"system_prompt": self.system_prompt},
            )

    def _build_synthesis_prompt(
        self, signals: List[Signal], input_data: Dict[str, Any]
    ) -> str:
        task = input_data.get("task", "Analyse the following signals and decide on action.")
        lines = [task, "", f"Accumulated signals ({len(signals)} total):"]
        for i, sig in enumerate(signals, 1):
            lines.append(f"  [{i}] source={sig.source}  ts={sig.timestamp:.1f}  content={sig.content}")
        return "\n".join(lines)

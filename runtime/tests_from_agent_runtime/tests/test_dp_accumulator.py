"""Tests for AccumulatorDP — the stateless per-signal accumulation design pattern.

Coverage:
  1. Contract conformance (DPState, DPAction, step-invariants)
  2. COLLECT phase: below threshold → persist, return COLLECT
  3. READY phase: threshold crossed → delegate tool-call or DECIDE/LLM-call
  4. Readiness predicates: count, unique_sources, combined, custom callable
  5. Signal eviction (max_age_s)
  6. Per-invocation state restoration via _loaded_signals
  7. on_action_result: tool_result → FINALIZE, llm_response → OBSERVE
  8. should_continue guarantees — COLLECT/FINALIZE do NOT loop
  9. finalize() summary
  10. DPPhase.COLLECT and DPPhase.READY are present in the enum
"""
from __future__ import annotations

import time
from typing import List

import pytest

from mas.runtime.contracts.dp_contract import (
    DPAction,
    DPPhase,
    DPState,
)
from mas.runtime.plugins.dp_accumulator import AccumulatorDP, Signal


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_signal(content, source="src-a", age_s: float = 0.0) -> Signal:
    return Signal(content=content, source=source, timestamp=time.time() - age_s)


def _loaded(*signals: Signal) -> dict:
    """Build input_data dict as the runtime would, with pre-loaded signals."""
    return {"_loaded_signals": [s.to_dict() for s in signals]}


def _with_signal(signal, loaded: List[Signal] | None = None) -> dict:
    d: dict = {"signal": signal}
    if loaded:
        d["_loaded_signals"] = [s.to_dict() for s in loaded]
    return d


# ---------------------------------------------------------------------------
# 1. Contract conformance
# ---------------------------------------------------------------------------

class TestContractConformance:
    def test_dp_id_prefix(self):
        dp = AccumulatorDP()
        assert dp.dp_id.startswith("dp:"), "dp_id must use dp: prefix"

    def test_satisfies_contract(self):
        # validate_dp_contract uses a generic string payload; AccumulatorDP
        # requires a dict, so the compatibility check is done via individual
        # contract-invariant tests rather than the generic helper.
        dp = AccumulatorDP(min_signals=2)
        assert dp.dp_id, "dp_id must be set"
        state = dp.start({"trace_id": "t0"})
        assert isinstance(state, DPState), "start() must return DPState"
        assert state.step_id == 0

    def test_start_returns_dpstate(self):
        dp = AccumulatorDP()
        state = dp.start({"trace_id": "t1", "session_id": "s1"})
        assert isinstance(state, DPState)
        assert state.step_id == 0
        assert state.dp_id == dp.dp_id
        assert state.current_phase == DPPhase.COLLECT

    def test_next_action_returns_dpaction(self):
        dp = AccumulatorDP(min_signals=5)
        state = dp.start({})
        action = dp.next_action(state, _with_signal(_make_signal("alert-1")))
        assert isinstance(action, DPAction)
        assert action.phase in DPPhase


# ---------------------------------------------------------------------------
# 2. COLLECT phase — below threshold
# ---------------------------------------------------------------------------

class TestCollectPhase:
    def test_single_signal_below_threshold_stays_collect(self):
        dp = AccumulatorDP(min_signals=3)
        state = dp.start({})
        action = dp.next_action(state, _with_signal(_make_signal("alert")))
        assert action.phase == DPPhase.COLLECT
        assert action.action_type == "collect"

    def test_collect_metadata_reports_counts(self):
        dp = AccumulatorDP(min_signals=3)
        state = dp.start({})
        action = dp.next_action(state, _with_signal(_make_signal("a")))
        assert action.metadata["signal_count"] == 1
        assert action.metadata["min_signals"] == 3
        assert "persist_payload" in action.metadata

    def test_collect_payload_contains_signal(self):
        dp = AccumulatorDP(min_signals=2)
        state = dp.start({})
        sig = _make_signal("cpu_high")
        action = dp.next_action(state, _with_signal(sig))
        payload = action.metadata["persist_payload"]
        assert len(payload) == 1
        assert payload[0]["content"] == "cpu_high"

    def test_buffer_accumulates_across_invocations(self):
        """Simulate two separate process invocations via _loaded_signals."""
        dp = AccumulatorDP(min_signals=3)

        # Invocation 1: first signal
        state1 = dp.start({})
        a1 = dp.next_action(state1, _with_signal(_make_signal("a")))
        assert a1.phase == DPPhase.COLLECT
        persisted = a1.metadata["persist_payload"]

        # Invocation 2: load persisted, add second
        state2 = dp.start({})
        loaded = [Signal.from_dict(d) for d in persisted]
        a2 = dp.next_action(state2, {
            "_loaded_signals": persisted,
            "signal": _make_signal("b"),
        })
        assert a2.phase == DPPhase.COLLECT
        assert a2.metadata["signal_count"] == 2

    def test_should_continue_false_in_collect(self):
        dp = AccumulatorDP(min_signals=10)
        state = dp.start({})
        dp.next_action(state, _with_signal(_make_signal("x")))
        # After a collect action, phase is still COLLECT → should not continue
        assert dp.should_continue(state) is False


# ---------------------------------------------------------------------------
# 3. READY phase — threshold crossed
# ---------------------------------------------------------------------------

class TestReadyPhase:
    def test_threshold_crossed_with_delegate(self):
        dp = AccumulatorDP(min_signals=2, delegate_to="sre_agent")
        state = dp.start({})
        a = dp.next_action(state, {
            "_loaded_signals": [_make_signal("prev").to_dict()],
            "signal": _make_signal("new"),
        })
        assert a.phase == DPPhase.READY
        assert a.action_type == "tool"
        assert "sre_agent" in a.tool_name
        assert "signals" in a.arguments
        assert len(a.arguments["signals"]) == 2

    def test_threshold_crossed_without_delegate_goes_decide(self):
        dp = AccumulatorDP(min_signals=2, delegate_to=None)
        state = dp.start({})
        a = dp.next_action(state, {
            "_loaded_signals": [_make_signal("prev").to_dict()],
            "signal": _make_signal("new"),
        })
        assert a.phase == DPPhase.DECIDE
        assert a.action_type == "llm_call"
        assert a.content  # non-empty prompt

    def test_ready_action_passes_full_buffer(self):
        dp = AccumulatorDP(min_signals=3, delegate_to="ops")
        state = dp.start({})
        existing = [_make_signal(f"s{i}", source=f"src-{i}") for i in range(2)]
        a = dp.next_action(state, {
            "_loaded_signals": [s.to_dict() for s in existing],
            "signal": _make_signal("final"),
        })
        assert a.arguments["signal_count"] == 3
        assert a.arguments["unique_sources"] == 3

    def test_should_continue_true_in_ready(self):
        dp = AccumulatorDP(min_signals=1, delegate_to="agent")
        state = dp.start({})
        dp.next_action(state, _with_signal(_make_signal("trigger")))
        # State promoted to READY → runtime should continue the loop
        assert dp.should_continue(state) is True


# ---------------------------------------------------------------------------
# 4. Readiness predicates
# ---------------------------------------------------------------------------

class TestReadinessPredicates:
    def test_count_predicate(self):
        dp = AccumulatorDP(min_signals=3, predicate="count")
        signals = [_make_signal(f"e{i}") for i in range(3)]
        assert dp._is_ready(signals) is True
        assert dp._is_ready(signals[:2]) is False

    def test_unique_sources_predicate(self):
        dp = AccumulatorDP(predicate="unique_sources", min_unique_sources=3)
        same = [_make_signal(f"v{i}", source="only-one") for i in range(5)]
        diverse = [_make_signal(f"v{i}", source=f"src-{i}") for i in range(3)]
        assert dp._is_ready(same) is False
        assert dp._is_ready(diverse) is True

    def test_combined_predicate_requires_both(self):
        dp = AccumulatorDP(
            min_signals=3,
            predicate="combined",
            min_unique_sources=2,
        )
        # count satisfied, sources not
        only_one_src = [_make_signal(f"v{i}", source="A") for i in range(3)]
        assert dp._is_ready(only_one_src) is False

        # both satisfied
        two_srcs = [
            _make_signal("a", source="A"),
            _make_signal("b", source="B"),
            _make_signal("c", source="A"),
        ]
        assert dp._is_ready(two_srcs) is True

    def test_custom_predicate_overrides(self):
        # Fire when content of first signal is "MAGIC"
        def my_pred(signals, dp):
            return bool(signals) and signals[0].content == "MAGIC"

        dp = AccumulatorDP(min_signals=100, readiness_predicate=my_pred)
        assert dp._is_ready([_make_signal("MAGIC")]) is True
        assert dp._is_ready([_make_signal("other")]) is False

    def test_unknown_predicate_falls_back_to_count(self):
        dp = AccumulatorDP(min_signals=2, predicate="nonexistent")
        assert dp._is_ready([_make_signal("x"), _make_signal("y")]) is True
        assert dp._is_ready([_make_signal("x")]) is False


# ---------------------------------------------------------------------------
# 5. Signal eviction
# ---------------------------------------------------------------------------

class TestSignalEviction:
    def test_stale_signals_evicted(self):
        dp = AccumulatorDP(min_signals=3, max_age_s=10)
        state = dp.start({})
        old = _make_signal("old-event", age_s=20)  # 20 s old → evicted
        fresh = _make_signal("new-event", age_s=1)
        a = dp.next_action(state, {
            "_loaded_signals": [old.to_dict()],
            "signal": fresh,
        })
        # Only fresh survives; still below threshold
        assert a.metadata["signal_count"] == 1

    def test_zero_max_age_disables_eviction(self):
        # Use min_signals=3 so threshold is not crossed (only 2 signals)
        # and the action stays in COLLECT — allowing signal_count metadata.
        dp = AccumulatorDP(min_signals=3, max_age_s=0)
        state = dp.start({})
        ancient = _make_signal("ancient", age_s=99999)
        a = dp.next_action(state, {
            "_loaded_signals": [ancient.to_dict()],
            "signal": _make_signal("new"),
        })
        assert a.phase == DPPhase.COLLECT
        assert a.metadata["signal_count"] == 2  # ancient not evicted — both kept


# ---------------------------------------------------------------------------
# 6. Signal input variants
# ---------------------------------------------------------------------------

class TestSignalInputVariants:
    def test_signal_as_dict(self):
        dp = AccumulatorDP(min_signals=2)
        state = dp.start({})
        a = dp.next_action(state, {"signal": {"content": "from-dict", "source": "s"}})
        assert a.metadata["signal_count"] == 1

    def test_signal_as_plain_string(self):
        dp = AccumulatorDP(min_signals=2)
        state = dp.start({})
        a = dp.next_action(state, {"signal": "plain string"})
        assert a.metadata["signal_count"] == 1

    def test_no_signal_key_adds_nothing(self):
        dp = AccumulatorDP(min_signals=2)
        state = dp.start({})
        a = dp.next_action(state, {})
        assert a.metadata["signal_count"] == 0


# ---------------------------------------------------------------------------
# 7. on_action_result
# ---------------------------------------------------------------------------

class TestOnActionResult:
    def test_tool_result_finalizes(self):
        dp = AccumulatorDP(delegate_to="agent")
        state = dp.start({})
        action = DPAction(action_type="tool", phase=DPPhase.READY)
        updated = dp.on_action_result(state, action, {"type": "tool_result"})
        assert updated.current_phase == DPPhase.FINALIZE

    def test_llm_response_goes_observe(self):
        dp = AccumulatorDP()
        state = dp.start({})
        action = DPAction(action_type="llm_call", phase=DPPhase.DECIDE)
        updated = dp.on_action_result(
            state, action, {"type": "llm_response", "content": "summary"}
        )
        assert updated.current_phase == DPPhase.OBSERVE
        assert state.memory["last_action"] == "summary"


# ---------------------------------------------------------------------------
# 8. should_continue guarantees
# ---------------------------------------------------------------------------

class TestShouldContinue:
    def test_finalize_stops_loop(self):
        dp = AccumulatorDP()
        state = dp.start({})
        state.current_phase = DPPhase.FINALIZE
        assert dp.should_continue(state) is False

    def test_decide_continues(self):
        dp = AccumulatorDP()
        state = dp.start({})
        state.current_phase = DPPhase.DECIDE
        assert dp.should_continue(state) is True

    def test_observe_continues(self):
        dp = AccumulatorDP()
        state = dp.start({})
        state.current_phase = DPPhase.OBSERVE
        assert dp.should_continue(state) is True


# ---------------------------------------------------------------------------
# 9. finalize() summary
# ---------------------------------------------------------------------------

class TestFinalize:
    def test_finalize_returns_summary(self):
        dp = AccumulatorDP(min_signals=1, delegate_to="agent")
        state = dp.start({"session_id": "sess-abc"})
        dp.next_action(state, _with_signal(_make_signal("ev")))
        summary = dp.finalize(state)
        assert summary["dp_id"] == dp.dp_id
        assert summary["session_id"] == "sess-abc"
        assert summary["signal_count"] >= 0
        assert "invocations" in summary


# ---------------------------------------------------------------------------
# 10. DPPhase enum completeness
# ---------------------------------------------------------------------------

class TestDPPhaseEnum:
    def test_collect_phase_exists(self):
        assert hasattr(DPPhase, "COLLECT")
        assert DPPhase.COLLECT.value == "collect"

    def test_ready_phase_exists(self):
        assert hasattr(DPPhase, "READY")
        assert DPPhase.READY.value == "ready"

    def test_accumulator_dp_in_registry(self):
        from mas.runtime.contracts.dp_factory import DPFactory
        # DPFactory._REGISTRY is the canonical dict of registered patterns.
        assert "accumulator" in DPFactory._REGISTRY, "AccumulatorDP must be registered in DPFactory"

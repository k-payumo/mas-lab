"""Unit tests for ExecutionSession: barrier lifecycle, call tracking, and serialisation.

Coverage
--------
1. ExecutionSession barrier lifecycle (unit: no runtime needed)
   - open / add_barrier_result / barrier_satisfied / close_barrier
   - ordering of results in close_barrier matches dispatch order
   - reset after close (barrier is reusable within a session step)
   - barrier_satisfied is False when only a subset has arrived

2. ExecutionSession dispatch / resolve call tracking (unit)

3. ExecutionSession serialisation round-trip

Note: TestParallelToolExecution, TestGenericToolResultModes, and
TestMultiSessionIsolation require mas-library-ioa and live in
cisco-eti/mas-lab/library-ioa/tests/test_parallel_and_sessions_ioa.py
"""
from __future__ import annotations

import pytest

from mas.runtime.contracts.execution_session import (
    CallType,
    ExecutionSession,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_session(session_id: str = "s1") -> ExecutionSession:
    """Create a minimal ExecutionSession for unit tests."""
    return ExecutionSession(
        session_id=session_id,
        agent_id="test-agent",
        run_id="run-test",
    )


# ---------------------------------------------------------------------------
# 1. ExecutionSession barrier — pure unit tests
# ---------------------------------------------------------------------------

class TestBarrierLifecycle:
    """ExecutionSession barrier API — no runtime required."""

    def test_open_initialises_barrier(self):
        s = _make_session()
        s.open_barrier(["a", "b", "c"])
        assert s.barrier_call_ids == {"a", "b", "c"}
        assert s.barrier_order == ["a", "b", "c"]
        assert s.barrier_results == {}

    def test_satisfied_only_when_all_results_present(self):
        s = _make_session()
        s.open_barrier(["a", "b"])
        assert not s.barrier_satisfied()
        s.add_barrier_result("a", {"v": 1})
        assert not s.barrier_satisfied()
        s.add_barrier_result("b", {"v": 2})
        assert s.barrier_satisfied()

    def test_close_returns_results_in_dispatch_order(self):
        s = _make_session()
        s.open_barrier(["first", "second", "third"])
        # Results arrive out of order (as in concurrent execution)
        s.add_barrier_result("third", 3)
        s.add_barrier_result("first", 1)
        s.add_barrier_result("second", 2)
        ordered = s.close_barrier()
        assert [r["call_id"] for r in ordered] == ["first", "second", "third"]
        assert [r["result"] for r in ordered] == [1, 2, 3]

    def test_close_resets_barrier_state(self):
        s = _make_session()
        s.open_barrier(["x"])
        s.add_barrier_result("x", "ok")
        s.close_barrier()
        assert s.barrier_call_ids == set()
        assert s.barrier_results == {}
        assert s.barrier_order == []
        assert not s.barrier_satisfied()

    def test_barrier_satisfied_false_on_empty(self):
        """An uninitialised barrier must NOT be considered satisfied."""
        s = _make_session()
        assert not s.barrier_satisfied()

    def test_barrier_reusable_across_steps(self):
        """A closed barrier can be re-opened for the next step."""
        s = _make_session()
        for i in range(3):
            call_id = f"call-{i}"
            s.open_barrier([call_id])
            s.add_barrier_result(call_id, f"result-{i}")
            results = s.close_barrier()
            assert results[0]["result"] == f"result-{i}"
        # Barrier is clean after the last close
        assert not s.barrier_satisfied()

    def test_partial_barrier_not_satisfied(self):
        """barrier_satisfied is False when only 1 of 3 results is present."""
        s = _make_session()
        s.open_barrier(["a", "b", "c"])
        s.add_barrier_result("a", 1)
        assert not s.barrier_satisfied()


# ---------------------------------------------------------------------------
# 2. ExecutionSession dispatch / resolve call tracking — pure unit tests
# ---------------------------------------------------------------------------

class TestCallTracking:
    """dispatch_call / resolve_call lifecycle on ExecutionSession."""

    def test_dispatch_adds_to_pending(self):
        s = _make_session()
        call = s.dispatch_call("tool_alpha", CallType.TOOL, {"k": "v"})
        assert len(s.pending_calls) == 1
        assert s.has_pending()
        assert s.pending_calls[0].call_id == call.call_id

    def test_resolve_moves_to_completed(self):
        s = _make_session()
        call = s.dispatch_call("tool_alpha", CallType.TOOL, {})
        resolved = s.resolve_call(call.call_id, {"ok": True})
        assert resolved is not None
        assert not s.has_pending()
        assert len(s.completed_calls) == 1
        assert s.completed_calls[0]["result"] == {"ok": True}

    def test_resolve_unknown_call_returns_none(self):
        s = _make_session()
        result = s.resolve_call("no-such-id", {})
        assert result is None

    def test_multiple_concurrent_calls_tracked(self):
        s = _make_session()
        ids = [s.dispatch_call(f"tool_{i}", CallType.TOOL, {}).call_id for i in range(5)]
        assert len(s.pending_calls) == 5
        for cid in ids:
            s.resolve_call(cid, {"done": True})
        assert not s.has_pending()
        assert len(s.completed_calls) == 5

    def test_delegation_call_type_preserved(self):
        s = _make_session()
        call = s.dispatch_call("delegate_to_specialist", CallType.DELEGATION, {})
        assert call.call_type == CallType.DELEGATION
        s.resolve_call(call.call_id, {})
        assert s.completed_calls[0]["call_type"] == "delegation"


# ---------------------------------------------------------------------------
# 3. ExecutionSession serialisation round-trip
# ---------------------------------------------------------------------------

class TestExecutionSessionSerialisation:
    """to_dict / from_dict must produce a faithful copy (except dp_state)."""

    def test_round_trip_basic_fields(self):
        s = _make_session("ser-test")
        s.mealy_state = "acting"
        s.step_index = 3
        s.input_prompt = "hello world"
        d = s.to_dict()
        restored = ExecutionSession.from_dict(d)
        assert restored.session_id == "ser-test"
        assert restored.mealy_state == "acting"
        assert restored.step_index == 3
        assert restored.input_prompt == "hello world"

    def test_dp_state_excluded_from_serialisation(self):
        s = _make_session()
        s.dp_state = object()  # non-serialisable sentinel
        d = s.to_dict()
        assert "dp_state" not in d

    def test_dp_state_none_after_restore(self):
        s = _make_session()
        s.dp_state = {"phase": "reasoning"}
        restored = ExecutionSession.from_dict(s.to_dict())
        assert restored.dp_state is None

    def test_pending_calls_survive_round_trip(self):
        s = _make_session()
        s.dispatch_call("my_tool", CallType.TOOL, {"x": 1})
        restored = ExecutionSession.from_dict(s.to_dict())
        assert len(restored.pending_calls) == 1
        assert restored.pending_calls[0].name == "my_tool"
        assert restored.pending_calls[0].call_type == CallType.TOOL

    def test_token_usage_survives_round_trip(self):
        s = _make_session()
        s.token_usage["prompt_tokens"] = 100
        s.token_usage["completion_tokens"] = 50
        s.token_usage["total_tokens"] = 150
        restored = ExecutionSession.from_dict(s.to_dict())
        assert restored.token_usage == {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}

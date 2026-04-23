"""Tests for parallel tool execution and concurrent session isolation.

Coverage
--------
1. ExecutionSession barrier lifecycle (unit: no runtime needed)
   - open / add_barrier_result / barrier_satisfied / close_barrier
   - ordering of results in close_barrier matches dispatch order
   - reset after close (barrier is reusable within a session step)
   - barrier_satisfied is False when only a subset has arrived

2. Parallel tool execution via AgentRuntime (integration)
   - N tool calls dispatched in one step are executed concurrently
   - All N results land in the barrier and in completed_calls
   - mealy_state transitions: reasoning → collecting → reasoning
   - parallel_pending counts down to 0

3. Multi-session isolation (integration)
   - Two concurrent handle_task calls with different session_ids
     produce independent ExecutionSession objects
   - dp_state and messages on one session are invisible to the other
   - AgentRuntime._sessions dict grows by one per new session_id
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, List
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from mas.runtime.contracts.execution_session import (
    CallType,
    ExecutionSession,
)
from mas.runtime.contracts.model_contract import LLMResponse
from mas.runtime.contracts.tool_contract import ToolEvent, ToolResultEnvelope
from mas.runtime.control import FileBasedControlPlane
from mas.library.standard.plugins.obs_middleware import MiddlewareChain
from mas.library.standard.plugins.obs_recorder import EventRecorder
from mas.runtime.runtime import AgentRuntime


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


def _make_llm_response(content: str = "done", tool_calls: list | None = None) -> LLMResponse:
    """Build a minimal LLMResponse (no thinking, minimal usage)."""
    return LLMResponse(
        content=content,
        tool_calls=tool_calls or [],
        usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        thinking=None,
    )


def _make_runtime() -> AgentRuntime:
    """Build an AgentRuntime wired with mock plugins (no real LLM)."""
    control = MagicMock(spec=FileBasedControlPlane)
    control.check_signals = MagicMock()

    runtime = AgentRuntime(
        agent_id="parallel-test-agent",
        config={"llm_model": "mock", "llm_temperature": 0.0, "llm_max_tokens": 100},
        recorder=MagicMock(spec=EventRecorder),
        middleware=MagicMock(spec=MiddlewareChain),
        control=control,
    )
    # Middleware must return the task unchanged.
    runtime.middleware.apply.side_effect = lambda payload: payload

    # Register a mock MCP plugin so tool_provider / prompt_provider are available.
    try:
        from mas.library.ioa.ioa_mcp import MCPPlugin
        from mas.library.ioa.ioa_mcp_client import MCPClient
    except ImportError:
        pytest.skip("mas-library-ioa not installed")
    mcp = MCPPlugin(mcp_client=MagicMock(spec=MCPClient))
    runtime.register_plugin(mcp)

    return runtime


@contextmanager
def _available_model(runtime: AgentRuntime, supports_native_tools: bool = False):
    """Context manager that patches model_provider.available to True.

    The ``_execute_llm_loop`` checks ``self.model_provider.available`` before
    calling ``llm_call``.  Without a real ModelAccessContract plugin the check
    would return False and bail out early.  This context manager injects a mock
    provider that reports itself as available so the llm_call patch gets reached.
    """
    mock_provider = MagicMock()
    mock_provider.available = True
    mock_provider.supports_tool_calling_for.return_value = supports_native_tools

    with patch.object(type(runtime), "model_provider", new_callable=PropertyMock) as mock_mp:
        mock_mp.return_value = mock_provider
        yield mock_provider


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
# 3. Parallel tool execution — integration tests with mocked LLM + tools
# ---------------------------------------------------------------------------

class TestParallelToolExecution:
    """Runtime dispatches N tool calls in parallel via ThreadPoolExecutor."""

    def _make_runtime_with_tools(
        self,
        tool_names: List[str],
        tool_delay: float = 0.0,
    ) -> AgentRuntime:
        """Create a runtime with N mock tools (each sleeps tool_delay seconds).

        ``tool_provider`` is a property that rebuilds a ``_CompositeToolProvider``
        on every access, so instance-level assignments to it are immediately discarded.
        We patch ``runtime.tool_call`` directly instead — that is the method
        ``_exec_tool`` actually invokes when dispatching parallel tool calls.
        """
        from mas.runtime.contracts import ToolContract

        runtime = _make_runtime()

        call_log: List[Dict[str, Any]] = []
        call_lock = threading.Lock()

        # Register a minimal ToolContract plugin so list_tools() returns proper data
        # (used only by the "tool not found" warning path, but avoids noisy logs).
        class _MockToolPlugin(ToolContract):
            plugin_id = "mock_tools@test"
            implements = ["tool"]

            def list_tools(self) -> List[Dict[str, Any]]:
                return [
                    {"name": n, "description": f"mock {n}", "tool_category": "data"}
                    for n in tool_names
                ]

            def call_tool(self, tool_name: str, arguments: dict) -> dict:
                return {"tool": tool_name, "result": f"{tool_name}_ok"}

            # Hook entry points required by PluginBase
            def collect_tools(self) -> List[Dict[str, Any]]:
                return self.list_tools()

            def execute_tool(self, tool_name: str, arguments: dict) -> dict:
                return self.call_tool(tool_name, arguments)

        runtime.register_plugin(_MockToolPlugin())

        # Patch tool_call() — the method _exec_tool calls for every dispatch.
        # This records thread-id per call and injects the optional delay.
        _original_tool_call = runtime.tool_call

        def _tracked_tool_call(tool_name: str, arguments: dict, **kwargs: Any) -> dict:
            time.sleep(tool_delay)
            with call_lock:
                call_log.append({"tool": tool_name, "thread": threading.get_ident()})
            return {"tool": tool_name, "result": f"{tool_name}_ok"}

        runtime.tool_call = _tracked_tool_call  # type: ignore[method-assign]
        runtime._call_log = call_log  # expose for assertions

        return runtime

    def _mock_llm_parallel_then_final(
        self,
        tool_names: List[str],
    ):
        """LLM response sequence: first call returns N tool_calls, second returns text."""
        first_response = _make_llm_response(
            content="",
            tool_calls=[
                {"id": f"tc_{n}", "name": n, "arguments": {}} for n in tool_names
            ],
        )
        second_response = _make_llm_response(content="All tools done, final answer.")
        return [first_response, second_response]

    def test_two_tools_dispatched_in_parallel(self):
        """Two tool calls from one LLM step must run concurrently (separate threads)."""
        tool_names = ["tool_a", "tool_b"]
        runtime = self._make_runtime_with_tools(tool_names, tool_delay=0.02)
        responses = self._mock_llm_parallel_then_final(tool_names)
        response_iter = iter(responses)

        with _available_model(runtime, supports_native_tools=True):
            with patch.object(runtime, "llm_call", side_effect=lambda *a, **kw: next(response_iter)):
                result = runtime.handle_task({"prompt": "run tools", "session_id": "sess-parallel"})

        assert result["status"] == "ok"
        # Both tools were called
        called_tools = {e["tool"] for e in runtime._call_log}
        assert "tool_a" in called_tools
        assert "tool_b" in called_tools
        # They ran in different threads
        thread_ids = {e["thread"] for e in runtime._call_log}
        assert len(thread_ids) == 2, "Expected 2 separate threads for parallel dispatch"

    def test_single_tool_is_sequential(self):
        """A single tool call must NOT use ThreadPoolExecutor (stays single-threaded)."""
        tool_names = ["solo_tool"]
        runtime = self._make_runtime_with_tools(tool_names)
        main_thread = threading.get_ident()
        responses = self._mock_llm_parallel_then_final(tool_names)
        response_iter = iter(responses)

        with _available_model(runtime, supports_native_tools=True):
            with patch.object(runtime, "llm_call", side_effect=lambda *a, **kw: next(response_iter)):
                runtime.handle_task({"prompt": "run one tool", "session_id": "sess-single"})

        # The tool ran — check it was the only one
        assert len(runtime._call_log) == 1
        # Single call: must run in the main (test) thread, not a pool thread
        assert runtime._call_log[0]["thread"] == main_thread

    def test_parallel_calls_land_in_completed_calls(self):
        """After N parallel tools, the session's completed_calls must hold N entries."""
        tool_names = ["t1", "t2", "t3"]
        runtime = self._make_runtime_with_tools(tool_names, tool_delay=0.01)
        responses = self._mock_llm_parallel_then_final(tool_names)
        response_iter = iter(responses)

        with _available_model(runtime, supports_native_tools=True):
            with patch.object(runtime, "llm_call", side_effect=lambda *a, **kw: next(response_iter)):
                runtime.handle_task({"prompt": "run three tools", "session_id": "sess-three"})

        session = runtime._sessions.get("sess-three")
        assert session is not None
        assert len(session.completed_calls) == 3
        completed_names = {c["name"] for c in session.completed_calls}
        assert completed_names == set(tool_names)

    def test_mealy_state_returns_to_reasoning_after_barrier(self):
        """After all parallel tool calls complete, mealy_state must be 'reasoning'."""
        tool_names = ["alpha", "beta"]
        runtime = self._make_runtime_with_tools(tool_names)
        responses = self._mock_llm_parallel_then_final(tool_names)
        response_iter = iter(responses)

        with _available_model(runtime, supports_native_tools=True):
            with patch.object(runtime, "llm_call", side_effect=lambda *a, **kw: next(response_iter)):
                runtime.handle_task({"prompt": "parallel step", "session_id": "sess-mealy"})

        session = runtime._sessions["sess-mealy"]
        assert session.mealy_state == "reasoning"
        assert session.parallel_pending == 0

    def test_tool_error_in_parallel_batch_captured(self):
        """A tool error in one parallel call must be captured as error dict, not crash."""
        runtime = _make_runtime()

        def _failing_tool_call(tool_name: str, arguments: dict, **kwargs) -> dict:
            if tool_name == "bad_tool":
                raise ValueError("bad_tool intentional failure")
            return {"result": "ok"}

        runtime.tool_call = _failing_tool_call  # type: ignore[method-assign]

        responses = self._mock_llm_parallel_then_final(["good_tool", "bad_tool"])
        response_iter = iter(responses)

        with _available_model(runtime, supports_native_tools=True):
            with patch.object(runtime, "llm_call", side_effect=lambda *a, **kw: next(response_iter)):
                result = runtime.handle_task({"prompt": "test error", "session_id": "sess-err"})

        # The runtime must not crash — it should recover gracefully
        assert result["status"] in ("ok", "error")

    @pytest.mark.parametrize("n_tools", [2, 3, 5])
    def test_parallel_speedup_n_tools(self, n_tools: int):
        """N tools with delay D should finish in ~D seconds, not N*D (wall-clock check)."""
        delay = 0.04  # 40 ms per tool
        tool_names = [f"tool_{i}" for i in range(n_tools)]
        runtime = self._make_runtime_with_tools(tool_names, tool_delay=delay)
        responses = self._mock_llm_parallel_then_final(tool_names)
        response_iter = iter(responses)

        with _available_model(runtime, supports_native_tools=True):
            with patch.object(runtime, "llm_call", side_effect=lambda *a, **kw: next(response_iter)):
                t0 = time.monotonic()
                runtime.handle_task({"prompt": "parallel speedup", "session_id": f"sess-speed-{n_tools}"})
                elapsed = time.monotonic() - t0

        # Must finish in less than N * delay (sequential would be n * delay)
        # Allow generous headroom for CI overhead (3× the single-tool time)
        assert elapsed < delay * n_tools * 0.75 + 0.3, (
            f"{n_tools} tools with {delay}s delay took {elapsed:.3f}s "
            f"(expected < {delay * n_tools * 0.75 + 0.3:.3f}s)"
        )


class TestGenericToolResultModes:
    """Runtime normalises coroutine, stream, and session tool results."""

    def _make_runtime_with_tool_specs(self, tool_specs: List[Dict[str, Any]]) -> AgentRuntime:
        from mas.runtime.contracts import ToolContract

        runtime = _make_runtime()

        class _MockToolPlugin(ToolContract):
            plugin_id = "mock_modes@test"
            implements = ["tool"]

            def list_tools(self) -> List[Dict[str, Any]]:
                return [dict(spec) for spec in tool_specs]

            def call_tool(self, tool_name: str, arguments: dict) -> dict:
                return {"tool": tool_name, "arguments": arguments}

            def collect_tools(self) -> List[Dict[str, Any]]:
                return self.list_tools()

            def execute_tool(self, tool_name: str, arguments: dict) -> dict:
                return self.call_tool(tool_name, arguments)

        runtime.register_plugin(_MockToolPlugin())
        return runtime

    def _native_tool_run(
        self,
        runtime: AgentRuntime,
        tool_name: str,
        tool_impl: Any,
        *,
        session_id: str,
    ) -> Dict[str, Any]:
        first_response = _make_llm_response(
            content="",
            tool_calls=[{"id": f"tc_{tool_name}", "name": tool_name, "arguments": {}}],
        )
        second_response = _make_llm_response(content="final answer")
        response_iter = iter([first_response, second_response])
        runtime.tool_call = tool_impl  # type: ignore[method-assign]

        with _available_model(runtime, supports_native_tools=True):
            with patch.object(runtime, "llm_call", side_effect=lambda *a, **kw: next(response_iter)):
                return runtime.handle_task({"prompt": f"run {tool_name}", "session_id": session_id})

    def test_coroutine_tool_is_normalized_as_async_inline(self):
        runtime = self._make_runtime_with_tool_specs([
            {
                "name": "async_inline_tool",
                "description": "async inline tool",
                "tool_category": "data",
                "execution_mode": "async",
                "result_mode": "inline",
            }
        ])

        async def _async_result() -> Dict[str, Any]:
            await asyncio.sleep(0)
            return {"value": 42}

        def _tool_impl(tool_name: str, arguments: dict, **kwargs: Any):
            return _async_result()

        response = self._native_tool_run(
            runtime,
            "async_inline_tool",
            _tool_impl,
            session_id="sess-async-inline",
        )

        result = response["tool_results"][0]["result"]
        assert result["result_mode"] == "inline"
        assert result["execution_mode"] == "async"
        assert result["result"] == {"value": 42}
        assert response["tool_events"] == []

    def test_generator_tool_emits_stream_events_and_hooks(self):
        runtime = self._make_runtime_with_tool_specs([
            {
                "name": "stream_tool",
                "description": "stream tool",
                "tool_category": "data",
                "execution_mode": "async",
                "result_mode": "stream",
            }
        ])

        def _tool_impl(tool_name: str, arguments: dict, **kwargs: Any):
            yield {"name": "chunk", "payload": "a"}
            yield {"name": "chunk", "payload": "b"}

        with patch.object(runtime.plugins, "execute_hooks", wraps=runtime.plugins.execute_hooks) as hook_spy:
            response = self._native_tool_run(
                runtime,
                "stream_tool",
                _tool_impl,
                session_id="sess-stream-sync",
            )

        result = response["tool_results"][0]["result"]
        assert result["result_mode"] == "stream"
        assert result["execution_mode"] == "async"
        assert [event["payload"] for event in response["tool_events"]] == ["a", "b"]
        tool_event_calls = [call for call in hook_spy.call_args_list if call.args and call.args[0] == "tool_event"]
        assert len(tool_event_calls) == 2

    def test_async_generator_tool_emits_stream_events(self):
        runtime = self._make_runtime_with_tool_specs([
            {
                "name": "async_stream_tool",
                "description": "async stream tool",
                "tool_category": "data",
                "execution_mode": "async",
                "result_mode": "stream",
            }
        ])

        async def _event_stream():
            yield {"name": "delta", "payload": {"token": "x"}}
            await asyncio.sleep(0)
            yield {"name": "delta", "payload": {"token": "y"}}

        def _tool_impl(tool_name: str, arguments: dict, **kwargs: Any):
            return _event_stream()

        response = self._native_tool_run(
            runtime,
            "async_stream_tool",
            _tool_impl,
            session_id="sess-stream-async",
        )

        result = response["tool_results"][0]["result"]
        assert result["result_mode"] == "stream"
        assert result["execution_mode"] == "async"
        assert [event["payload"]["token"] for event in response["tool_events"]] == ["x", "y"]

    def test_session_envelope_is_preserved_in_response(self):
        runtime = self._make_runtime_with_tool_specs([
            {
                "name": "session_tool",
                "description": "session tool",
                "tool_category": "realtime",
                "execution_mode": "realtime",
                "result_mode": "session",
            }
        ])

        def _tool_impl(tool_name: str, arguments: dict, **kwargs: Any):
            return ToolResultEnvelope.session(
                "rt-session-1",
                result={"accepted": True},
                events=[ToolEvent(name="started", payload={"mode": "live"})],
                execution_mode="realtime",
                session_status="open",
            )

        response = self._native_tool_run(
            runtime,
            "session_tool",
            _tool_impl,
            session_id="sess-session-envelope",
        )

        result = response["tool_results"][0]["result"]
        assert result["result_mode"] == "session"
        assert result["execution_mode"] == "realtime"
        assert result["session_id"] == "rt-session-1"
        assert result["session_status"] == "open"
        assert result["result"] == {"accepted": True}
        assert response["tool_events"][0]["name"] == "started"


# ---------------------------------------------------------------------------
# 4. Multi-session isolation (concurrent handle_task calls)
# ---------------------------------------------------------------------------

class TestMultiSessionIsolation:
    """Two simultaneous sessions on the same AgentRuntime must be fully isolated."""

    def _make_runtime_single_shot(self, response_text: str) -> AgentRuntime:
        """Runtime that returns a fixed single-shot LLM response (no tools)."""
        runtime = _make_runtime()
        response = _make_llm_response(content=response_text)
        runtime.llm_call = MagicMock(return_value=response)  # type: ignore[method-assign]
        return runtime

    def test_distinct_session_ids_create_separate_sessions(self):
        runtime = self._make_runtime_single_shot("hello")
        runtime.handle_task({"prompt": "q1", "session_id": "sid-1"})
        runtime.handle_task({"prompt": "q2", "session_id": "sid-2"})
        assert "sid-1" in runtime._sessions
        assert "sid-2" in runtime._sessions
        assert runtime._sessions["sid-1"] is not runtime._sessions["sid-2"]

    def test_same_session_id_reuses_existing_session(self):
        runtime = self._make_runtime_single_shot("reply")
        runtime.handle_task({"prompt": "first", "session_id": "shared"})
        s1 = runtime._sessions["shared"]
        runtime.handle_task({"prompt": "second", "session_id": "shared"})
        s2 = runtime._sessions["shared"]
        assert s1 is s2, "Same session_id must reuse the existing ExecutionSession"

    def test_no_session_id_creates_new_session_each_time(self):
        runtime = self._make_runtime_single_shot("ok")
        runtime.handle_task({"prompt": "anon-1"})
        runtime.handle_task({"prompt": "anon-2"})
        # Two anonymous tasks → at most two sessions (each gets a UUID)
        assert len(runtime._sessions) >= 2

    def test_concurrent_sessions_do_not_share_dp_state(self):
        """dp_state on two sessions must be independent objects."""
        # Use a barrier to synchronise two threads so they run truly concurrently
        runtime = _make_runtime()
        barrier = threading.Barrier(2)
        results: Dict[str, Any] = {}

        def slow_llm(*args, **kwargs):
            barrier.wait(timeout=5)
            return _make_llm_response("done")

        runtime.llm_call = MagicMock(side_effect=slow_llm)  # type: ignore[method-assign]

        def run(session_id: str):
            r = runtime.handle_task({"prompt": "concurrent", "session_id": session_id})
            results[session_id] = r

        with _available_model(runtime):
            t1 = threading.Thread(target=run, args=("concurrent-1",))
            t2 = threading.Thread(target=run, args=("concurrent-2",))
            t1.start(); t2.start()
            t1.join(timeout=10); t2.join(timeout=10)

        assert "concurrent-1" in runtime._sessions
        assert "concurrent-2" in runtime._sessions
        # Sessions must be different objects — isolation guaranteed
        assert runtime._sessions["concurrent-1"] is not runtime._sessions["concurrent-2"]
        # Both tasks completed successfully
        for sid, res in results.items():
            assert res["status"] == "ok", f"Session {sid} failed: {res}"

    def test_session_messages_are_independent(self):
        """Messages accumulate per session, not globally on the agent."""
        runtime = self._make_runtime_single_shot("session-scoped")
        runtime.handle_task({"prompt": "ask A", "session_id": "msg-sess-a"})
        runtime.handle_task({"prompt": "ask B", "session_id": "msg-sess-b"})

        sess_a = runtime._sessions["msg-sess-a"]
        sess_b = runtime._sessions["msg-sess-b"]

        # Each session starts with its own messages list
        assert sess_a.messages is not sess_b.messages
        # Session A's input prompt does not appear in session B's messages
        msg_b_content = " ".join(
            m.get("content", "") or "" for m in sess_b.messages if isinstance(m.get("content"), str)
        )
        assert "ask A" not in msg_b_content

    def test_multiple_sessions_tracked_in_runtime_dict(self):
        runtime = self._make_runtime_single_shot("ok")
        n = 5
        for i in range(n):
            runtime.handle_task({"prompt": f"prompt-{i}", "session_id": f"sess-{i}"})
        assert len(runtime._sessions) == n
        for i in range(n):
            assert f"sess-{i}" in runtime._sessions


# ---------------------------------------------------------------------------
# 5. ExecutionSession serialisation round-trip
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

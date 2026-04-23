"""Tests for F10 (durable checkpoint restore), F5 (async), F2 (routing wiring), F17.5 (CLI surface)."""

import asyncio
import io
import json
import os
import shutil
import tempfile
from dataclasses import asdict
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

from mas.runtime.contracts.agent_state import AgentState
from mas.runtime.contracts.execution_session import ExecutionSession
from mas.runtime.plugins.checkpoint import (
    CheckpointPlugin,
    InMemoryCheckpointBackend,
    FileCheckpointBackend,
    _build_agent_state,
)
from mas.runtime.contracts.routing_contract import RoutingContract
from mas.runtime.plugins.surface_cli import CLISurfaceAdapter
from mas.runtime.contracts.surface_contract import SurfaceEnvelope


# =====================================================================
# F10 — Durable checkpoint restore
# =====================================================================


class TestCheckpointRestore:
    """Verify full-state save and restore for durable execution."""

    def _make_plugin(self):
        return CheckpointPlugin(
            backend=InMemoryCheckpointBackend(),
            auto_restore=True,
        )

    def test_save_includes_agent_state(self):
        plugin = self._make_plugin()
        state = AgentState(
            agent_id="sre", run_id="run-1", step_index=5,
            max_steps=10, input_prompt="diagnose", variables={"k": "v"},
        )
        plugin.on_post_llm_call({}, state=state)

        loaded = plugin.load_latest_checkpoint("run-1")
        assert loaded is not None
        assert "agent_state" in loaded
        assert loaded["agent_state"]["step_index"] == 5
        assert loaded["agent_state"]["variables"] == {"k": "v"}

    def test_save_includes_execution_session(self):
        plugin = self._make_plugin()
        session = ExecutionSession(
            session_id="sess-1", agent_id="sre", run_id="run-1",
            step_index=3, messages=[{"role": "user", "content": "hello"}],
        )
        state = AgentState(
            agent_id="sre", run_id="run-1", step_index=3,
        )
        state.execution_session = session

        plugin.on_post_llm_call({}, state=state)

        loaded = plugin.load_latest_checkpoint("run-1")
        assert "execution_session" in loaded
        assert loaded["execution_session"]["messages"][0]["content"] == "hello"
        assert loaded["execution_session"]["step_index"] == 3

    def test_restore_on_pre_execution(self):
        plugin = self._make_plugin()
        # Save a checkpoint
        state = AgentState(
            agent_id="sre", run_id="run-1", step_index=7,
            max_steps=20, input_prompt="analyze",
            variables={"attempt": 3},
        )
        plugin.on_post_llm_call({}, state=state)

        # Restore via pre_execution
        data = {"state": AgentState(agent_id="sre", run_id="run-1")}
        result = plugin.on_pre_execution(data, run_id="run-1")

        restored = result["state"]
        assert restored.step_index == 7
        assert restored.variables == {"attempt": 3}
        assert restored.input_prompt == "analyze"

    def test_restore_session_dict(self):
        plugin = self._make_plugin()
        session = ExecutionSession(
            session_id="s1", agent_id="a1", run_id="run-1",
            step_index=4,
            messages=[
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "q1"},
                {"role": "assistant", "content": "a1"},
            ],
        )
        state = AgentState(agent_id="a1", run_id="run-1", step_index=4)
        state.execution_session = session
        plugin.on_post_llm_call({}, state=state)

        data = {"state": AgentState(agent_id="a1", run_id="run-1")}
        result = plugin.on_pre_execution(data, run_id="run-1")

        assert "_restored_session" in result
        assert len(result["_restored_session"]["messages"]) == 3

    def test_no_restore_when_disabled(self):
        plugin = CheckpointPlugin(
            backend=InMemoryCheckpointBackend(), auto_restore=False,
        )
        state = AgentState(agent_id="a", run_id="r1", step_index=5)
        plugin.on_post_llm_call({}, state=state)

        data = {"state": AgentState(agent_id="a", run_id="r1")}
        result = plugin.on_pre_execution(data, run_id="r1")
        assert result["state"].step_index == 0  # not restored

    def test_no_restore_when_empty(self):
        plugin = self._make_plugin()
        data = {"state": AgentState(agent_id="a", run_id="r1")}
        result = plugin.on_pre_execution(data, run_id="r1")
        assert result["state"].step_index == 0  # no checkpoint

    def test_restore_checkpoint_method(self):
        plugin = self._make_plugin()
        state = AgentState(agent_id="a", run_id="r1", step_index=3)
        plugin.on_post_llm_call({}, state=state)
        state.step_index = 5
        plugin.on_post_llm_call({}, state=state)

        cp = plugin.restore_checkpoint("r1", step=3)
        assert cp["agent_state"]["step_index"] == 3

        latest = plugin.restore_checkpoint("r1")
        assert latest["agent_state"]["step_index"] == 5

    def test_build_agent_state_tolerant(self):
        """_build_agent_state handles missing fields gracefully."""
        state = _build_agent_state({"agent_id": "x", "run_id": "r"})
        assert state.agent_id == "x"
        assert state.step_index == 0
        assert state.variables == {}
        assert state.subagent_role == "main"

    def test_file_backend_round_trip(self):
        """End-to-end with FileCheckpointBackend."""
        tmp = tempfile.mkdtemp()
        try:
            plugin = CheckpointPlugin(
                backend=FileCheckpointBackend(tmp), auto_restore=True,
            )
            state = AgentState(agent_id="a", run_id="r1", step_index=10)
            plugin.on_post_llm_call({}, state=state)

            # New plugin instance (simulating restart)
            plugin2 = CheckpointPlugin(
                backend=FileCheckpointBackend(tmp), auto_restore=True,
            )
            data = {"state": AgentState(agent_id="a", run_id="r1")}
            result = plugin2.on_pre_execution(data, run_id="r1")
            assert result["state"].step_index == 10
        finally:
            shutil.rmtree(tmp)


# =====================================================================
# F2 — RoutingContract hook wiring
# =====================================================================


class TestRoutingContractHooks:
    """Verify RoutingContract hooks block/filter correctly."""

    def test_on_pre_agent_communication_allows(self):
        rc = RoutingContract(edges={"coordinator": {"sre", "comms"}})
        data = {
            "source_agent_id": "coordinator",
            "target_agent_id": "sre",
            "message_type": "delegation",
            "task": "check logs",
        }
        result = rc.on_pre_agent_communication(data)
        assert result is data  # passthrough

    def test_on_pre_agent_communication_denies(self):
        from mas.runtime.contracts.base import PolicyViolation

        rc = RoutingContract(edges={"coordinator": {"sre"}})
        data = {
            "source_agent_id": "coordinator",
            "target_agent_id": "rogue",
            "message_type": "delegation",
            "task": "attack",
        }
        with pytest.raises(PolicyViolation) as exc_info:
            rc.on_pre_agent_communication(data)
        assert "rogue" in str(exc_info.value)

    def test_on_pre_agent_communication_permissive(self):
        rc = RoutingContract()  # no edges = permissive
        data = {
            "source_agent_id": "a",
            "target_agent_id": "b",
            "message_type": "direct",
            "task": "x",
        }
        result = rc.on_pre_agent_communication(data)
        assert result is data

    def test_on_collect_tools_filters(self):
        rc = RoutingContract(
            edges={"coordinator": {"sre"}}, hide_forbidden_tools=True,
        )
        tools = [
            {"name": "delegate_to_sre", "description": "..."},
            {"name": "delegate_to_comms", "description": "..."},
            {"name": "calculator", "description": "..."},
        ]
        filtered = rc.on_collect_tools(tools, agent_id="coordinator")
        names = [t["name"] for t in filtered]
        assert "delegate_to_sre" in names
        assert "delegate_to_comms" not in names  # filtered out
        assert "calculator" in names  # non-delegation preserved

    def test_on_collect_tools_permissive(self):
        rc = RoutingContract()
        tools = [
            {"name": "delegate_to_sre"},
            {"name": "delegate_to_comms"},
        ]
        result = rc.on_collect_tools(tools, agent_id="coordinator")
        assert len(result) == 2

    def test_on_collect_tools_hide_disabled(self):
        rc = RoutingContract(
            edges={"a": {"b"}}, hide_forbidden_tools=False,
        )
        tools = [{"name": "delegate_to_c"}]
        result = rc.on_collect_tools(tools, agent_id="a")
        assert len(result) == 1  # still visible

    def test_decision_log_recorded(self):
        rc = RoutingContract(edges={"a": {"b"}})
        data = {
            "source_agent_id": "a",
            "target_agent_id": "b",
            "message_type": "delegation",
            "task": "ok",
        }
        rc.on_pre_agent_communication(data)
        assert len(rc.decision_log) == 1
        assert rc.decision_log[0]["allowed"] is True

    def test_blocked_decisions_only(self):
        from mas.runtime.contracts.base import PolicyViolation

        rc = RoutingContract(edges={"a": {"b"}})
        # Allowed
        rc.on_pre_agent_communication({
            "source_agent_id": "a", "target_agent_id": "b",
            "message_type": "x", "task": "t",
        })
        # Denied
        try:
            rc.on_pre_agent_communication({
                "source_agent_id": "a", "target_agent_id": "c",
                "message_type": "x", "task": "t",
            })
        except PolicyViolation:
            pass
        assert len(rc.blocked_decisions) == 1


# =====================================================================
# F17.5 — CLI Surface Adapter
# =====================================================================


class TestCLISurfaceAdapter:
    """Verify CLISurfaceAdapter ingestion, delivery, and REPL."""

    def test_ingest(self):
        adapter = CLISurfaceAdapter()
        env = adapter.ingest({"text": "Hello agent"})
        assert isinstance(env, SurfaceEnvelope)
        assert env.surface_type == "cli"
        assert env.content == "Hello agent"
        assert env.channel_id == "terminal"
        assert env.sender_id == "user"

    def test_deliver(self):
        buf = io.StringIO()
        adapter = CLISurfaceAdapter(output_stream=buf, output_prefix="bot: ")
        env = SurfaceEnvelope(surface_type="cli", content="test")
        adapter.deliver(env, {"content": "I am an agent"})
        assert buf.getvalue() == "bot: I am an agent\n"

    def test_deliver_empty(self):
        buf = io.StringIO()
        adapter = CLISurfaceAdapter(output_stream=buf)
        env = SurfaceEnvelope(surface_type="cli")
        result = adapter.deliver(env, {"content": ""})
        assert result == ""
        assert buf.getvalue() == ""

    def test_start_requires_handler(self):
        adapter = CLISurfaceAdapter()
        with pytest.raises(RuntimeError, match="handler"):
            adapter.start()

    def test_repl_exit_command(self):
        inp = io.StringIO("exit\n")
        out = io.StringIO()
        adapter = CLISurfaceAdapter(
            input_stream=inp, output_stream=out, exit_commands={"exit"},
        )
        adapter.attach_handler(lambda t: {"content": "ok"})
        adapter.start()
        assert "Goodbye" in out.getvalue()

    def test_repl_processes_input(self):
        inp = io.StringIO("hello\nexit\n")
        out = io.StringIO()
        adapter = CLISurfaceAdapter(
            input_stream=inp, output_stream=out,
            output_prefix="agent: ",
        )
        adapter.attach_handler(lambda t: {"content": f"echo: {t['prompt']}"})
        adapter.start()
        assert "agent: echo: hello" in out.getvalue()

    def test_repl_handles_error(self):
        inp = io.StringIO("fail\nexit\n")
        out = io.StringIO()
        adapter = CLISurfaceAdapter(input_stream=inp, output_stream=out)

        def handler(task):
            raise ValueError("boom")

        adapter.attach_handler(handler)
        adapter.start()
        assert "Error: boom" in out.getvalue()

    def test_repl_eof(self):
        inp = io.StringIO("")  # EOF immediately
        out = io.StringIO()
        adapter = CLISurfaceAdapter(input_stream=inp, output_stream=out)
        adapter.attach_handler(lambda t: {"content": "x"})
        adapter.start()  # should not hang

    def test_stop(self):
        adapter = CLISurfaceAdapter()
        adapter._running = True
        adapter.stop()
        assert adapter._running is False

    def test_on_user_output_hook(self):
        buf = io.StringIO()
        adapter = CLISurfaceAdapter(output_stream=buf, output_prefix=">> ")
        adapter.on_user_output("Hello from agent", surface_type="cli")
        assert buf.getvalue() == ">> Hello from agent\n"

    def test_surface_type(self):
        adapter = CLISurfaceAdapter()
        assert adapter.surface_type == "cli"


# =====================================================================
# F5 — Async runtime
# =====================================================================


class TestAsyncSimpleMainLoop:
    """Test the async main loop and transport."""

    def test_import(self):
        from mas.runtime.plugins.mainloop_async import AsyncSimpleMainLoop
        ml = AsyncSimpleMainLoop()
        assert ml.plugin_id == "main_loop:async_simple@v1"

    def test_gather_delegations_sync_fallback(self):
        from mas.runtime.plugins.mainloop_async import AsyncSimpleMainLoop

        ml = AsyncSimpleMainLoop()

        class SyncBus:
            def send(self, agent_id, task):
                return {"agent_id": agent_id, "result": "ok"}

        delegations = [
            {"agent_id": "sre", "task": {"prompt": "check"}},
            {"agent_id": "comms", "task": {"prompt": "notify"}},
        ]
        results = asyncio.run(ml.gather_delegations(SyncBus(), delegations))
        assert len(results) == 2
        assert results[0]["agent_id"] == "sre"

    def test_gather_delegations_async(self):
        from mas.runtime.plugins.mainloop_async import AsyncSimpleMainLoop

        ml = AsyncSimpleMainLoop()

        class AsyncBus:
            async def send_async(self, agent_id, task):
                await asyncio.sleep(0.01)
                return {"agent_id": agent_id, "result": "ok"}

        delegations = [
            {"agent_id": "a1", "task": {}},
            {"agent_id": "a2", "task": {}},
            {"agent_id": "a3", "task": {}},
        ]
        results = asyncio.run(ml.gather_delegations(AsyncBus(), delegations))
        assert len(results) == 3
        assert all(r["result"] == "ok" for r in results)

    def test_gather_delegations_handles_errors(self):
        from mas.runtime.plugins.mainloop_async import AsyncSimpleMainLoop

        ml = AsyncSimpleMainLoop()

        class FailBus:
            async def send_async(self, agent_id, task):
                if agent_id == "bad":
                    raise RuntimeError("agent failed")
                return {"agent_id": agent_id, "result": "ok"}

        delegations = [
            {"agent_id": "good", "task": {}},
            {"agent_id": "bad", "task": {}},
        ]
        results = asyncio.run(ml.gather_delegations(FailBus(), delegations))
        assert results[0]["result"] == "ok"
        assert results[1]["status"] == "error"
        assert "agent failed" in results[1]["error"]

    def test_run_calls_bus(self):
        from mas.runtime.plugins.mainloop_async import AsyncSimpleMainLoop

        ml = AsyncSimpleMainLoop()

        class MockBus:
            async def send_async(self, agent_id, task):
                return {"agent_id": agent_id, "content": "done"}

        class MockRuntime:
            bus = MockBus()
            config = {"mas": {"entry_agent": "coordinator"}}

        result = ml.run(MockRuntime(), {"prompt": "hello"})
        assert result["content"] == "done"


class TestAsyncLLMClient:
    """Test that complete_async exists and is callable."""

    def test_complete_async_method_exists(self):
        from mas.runtime.plugins.llm_openai import OpenAIModelAccess
        client = OpenAIModelAccess(api_key="test-key")
        assert hasattr(client, "complete_async")
        assert asyncio.iscoroutinefunction(client.complete_async)


class TestAsyncTransport:
    """Test async transport uses asyncio.to_thread."""

    def test_send_async_is_coroutine(self):
        from mas.runtime.plugins.transport_plugin import LocalTransportPlugin
        tp = LocalTransportPlugin()
        assert asyncio.iscoroutinefunction(tp.send_async)

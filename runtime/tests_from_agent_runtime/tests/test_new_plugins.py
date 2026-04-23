"""Tests for WebSocket surface adapter, Docker sandbox, gRPC plugin sandbox,
system tools (SessionYield/Send/Env), and Petri net engine.

All tests are self-contained with no I/O or external dependencies.
"""
from __future__ import annotations

import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# ── WebSocket Surface Adapter ──────────────────────────────────────────────

from mas.runtime.plugins.surface_websocket import (
    WebSocketConnection,
    WebSocketSurfaceAdapter,
)


class TestWebSocketSurfaceAdapter(unittest.TestCase):
    """Tests for WebSocketSurfaceAdapter."""

    def test_surface_type(self):
        adapter = WebSocketSurfaceAdapter()
        self.assertEqual(adapter.surface_type, "websocket")

    def test_ingest_full(self):
        adapter = WebSocketSurfaceAdapter()
        envelope = adapter.ingest({
            "text": "hello",
            "sender_id": "user-1",
            "thread_id": "thread-42",
            "connection_id": "conn-abc",
        })
        self.assertEqual(envelope.surface_type, "websocket")
        self.assertEqual(envelope.content, "hello")
        self.assertEqual(envelope.sender_id, "user-1")
        self.assertEqual(envelope.thread_id, "thread-42")
        self.assertEqual(envelope.metadata["connection_id"], "conn-abc")

    def test_ingest_minimal(self):
        adapter = WebSocketSurfaceAdapter()
        envelope = adapter.ingest({"text": "hi"})
        self.assertEqual(envelope.content, "hi")
        self.assertEqual(envelope.sender_id, "anonymous")

    def test_deliver_no_connection(self):
        adapter = WebSocketSurfaceAdapter()
        envelope = adapter.ingest({"text": "test", "connection_id": "missing"})
        result = adapter.deliver(envelope, {"content": "response"})
        self.assertIsNone(result)

    def test_deliver_empty_content(self):
        adapter = WebSocketSurfaceAdapter()
        envelope = adapter.ingest({"text": "test"})
        result = adapter.deliver(envelope, {"content": ""})
        self.assertIsNone(result)

    def test_start_without_handler_raises(self):
        adapter = WebSocketSurfaceAdapter()
        with self.assertRaises(RuntimeError):
            adapter.start()

    def test_start_background_without_handler_raises(self):
        adapter = WebSocketSurfaceAdapter()
        with self.assertRaises(RuntimeError):
            adapter.start_background()

    def test_attach_handler(self):
        adapter = WebSocketSurfaceAdapter()
        handler = lambda x: {"content": "ok"}
        adapter.attach_handler(handler)
        self.assertIs(adapter._handler, handler)

    def test_connection_count(self):
        adapter = WebSocketSurfaceAdapter()
        self.assertEqual(adapter.connection_count, 0)

    def test_on_user_output_wrong_surface(self):
        adapter = WebSocketSurfaceAdapter()
        result = adapter.on_user_output("hello", surface_type="cli")
        self.assertEqual(result, "hello")

    def test_on_user_output_websocket_no_conn(self):
        adapter = WebSocketSurfaceAdapter()
        result = adapter.on_user_output(
            "hello", surface_type="websocket", connection_id="missing"
        )
        self.assertEqual(result, "hello")

    def test_stop(self):
        adapter = WebSocketSurfaceAdapter()
        adapter._running = True
        adapter.stop()
        self.assertFalse(adapter._running)

    def test_custom_config(self):
        adapter = WebSocketSurfaceAdapter(
            host="0.0.0.0", port=9999, max_connections=50, ping_interval=15.0
        )
        self.assertEqual(adapter.host, "0.0.0.0")
        self.assertEqual(adapter.port, 9999)
        self.assertEqual(adapter.max_connections, 50)
        self.assertEqual(adapter.ping_interval, 15.0)


class TestWebSocketConnection(unittest.TestCase):
    """Tests for WebSocketConnection wrapper."""

    def test_connection_defaults(self):
        ws = MagicMock()
        conn = WebSocketConnection(ws=ws)
        self.assertIsNotNone(conn.connection_id)
        self.assertTrue(conn.session_id.startswith("ws:"))

    def test_connection_custom_id(self):
        ws = MagicMock()
        conn = WebSocketConnection(
            ws=ws, connection_id="my-id", sender_id="user-1"
        )
        self.assertEqual(conn.connection_id, "my-id")
        self.assertEqual(conn.sender_id, "user-1")
        self.assertEqual(conn.session_id, "ws:my-id")


# ── Docker Sandbox ─────────────────────────────────────────────────────────

from mas.runtime.plugins.docker_sandbox import (
    ContainerSpec,
    ContainerState,
    DockerSandboxPlugin,
)


class TestDockerSandbox(unittest.TestCase):
    """Tests for DockerSandboxPlugin (virtual mode — no Docker required)."""

    def test_container_spec_defaults(self):
        spec = ContainerSpec()
        self.assertEqual(spec.image, "python:3.12-slim")
        self.assertEqual(spec.memory_limit, "512m")
        self.assertEqual(spec.network_mode, "none")

    def test_container_spec_custom(self):
        spec = ContainerSpec(
            image="node:20", memory_limit="512m", network_mode="bridge"
        )
        self.assertEqual(spec.image, "node:20")
        self.assertEqual(spec.network_mode, "bridge")

    def test_plugin_defaults(self):
        plugin = DockerSandboxPlugin()
        self.assertTrue(plugin.auto_create)
        self.assertEqual(plugin.max_containers, 10)

    def test_virtual_create_container(self):
        plugin = DockerSandboxPlugin()
        # Force Docker unavailable
        plugin._docker_available = False
        state = plugin.create_container("agent-1", "session-1")
        self.assertIsNotNone(state.container_id)
        self.assertTrue(state.container_id.startswith("virtual-"))
        self.assertEqual(state.status, "running")

    def test_virtual_exec_in_container(self):
        plugin = DockerSandboxPlugin()
        plugin._docker_available = False
        state = plugin.create_container("agent-1", "session-1")
        result = plugin.exec_in_container(state.container_id, "echo hello")
        self.assertEqual(result["status"], "ok")
        self.assertIn("hello", result["stdout"])
        self.assertEqual(result["mode"], "virtual")

    def test_virtual_destroy_container(self):
        plugin = DockerSandboxPlugin()
        plugin._docker_available = False
        state = plugin.create_container("agent-1", "session-1")
        self.assertTrue(plugin.destroy_container(state.container_id))
        # Destroying again returns False
        self.assertFalse(plugin.destroy_container(state.container_id))

    def test_virtual_list_containers(self):
        plugin = DockerSandboxPlugin()
        plugin._docker_available = False
        plugin.create_container("agent-1", "s1")
        plugin.create_container("agent-2", "s2")
        containers = plugin.list_containers()
        self.assertEqual(len(containers), 2)

    def test_exec_nonexistent_container(self):
        plugin = DockerSandboxPlugin()
        result = plugin.exec_in_container("nonexistent", "echo hi")
        self.assertEqual(result["status"], "error")

    def test_max_containers_enforced(self):
        plugin = DockerSandboxPlugin(max_containers=2)
        plugin._docker_available = False
        plugin.create_container("a1", "s1")
        plugin.create_container("a2", "s2")
        with self.assertRaises(RuntimeError):
            plugin.create_container("a3", "s3")


# ── gRPC Plugin Sandbox ────────────────────────────────────────────────────

from mas.runtime.plugins.grpc_sandbox import (
    GrpcPluginProxy,
    PluginProcessConfig,
    PluginProcessManager,
)


class TestGrpcPluginProxy(unittest.TestCase):
    """Tests for GrpcPluginProxy."""

    def test_proxy_creation(self):
        proxy = GrpcPluginProxy(
            plugin_id="test-plugin",
            host="127.0.0.1",
            port=50051,
            hooks=["pre_llm_call"],
        )
        self.assertEqual(proxy.plugin_id, "test-plugin")
        self.assertIn("pre_llm_call", proxy._hooks)

    def test_proxy_has_dynamic_handlers(self):
        proxy = GrpcPluginProxy(
            plugin_id="test",
            host="127.0.0.1",
            port=50051,
            hooks=["pre_llm_call", "post_tool_call"],
        )
        # Dynamic __getattr__ should return callables for registered hooks
        handler = getattr(proxy, "on_pre_llm_call", None)
        self.assertIsNotNone(handler)
        self.assertTrue(callable(handler))

    def test_forward_hook_not_connected(self):
        proxy = GrpcPluginProxy(plugin_id="test", hooks=["pre_llm_call"])
        data = {"model": "gpt-4"}
        result = proxy.forward_hook("pre_llm_call", data)
        self.assertEqual(result, data)  # passthrough when not connected


class TestPluginProcessManager(unittest.TestCase):
    """Tests for PluginProcessManager."""

    def test_manager_creation(self):
        mgr = PluginProcessManager()
        self.assertEqual(len(mgr.list_processes()), 0)

    def test_register_plugin(self):
        mgr = PluginProcessManager()
        config = PluginProcessConfig(
            plugin_id="test-plugin",
            command=["python", "-m", "some_plugin"],
        )
        mgr.register(config)
        processes = mgr.list_processes()
        self.assertEqual(len(processes), 1)
        self.assertEqual(processes[0]["plugin_id"], "test-plugin")

    def test_get_proxy(self):
        mgr = PluginProcessManager()
        config = PluginProcessConfig(
            plugin_id="test-plugin",
            command=["python", "-m", "some_plugin"],
        )
        mgr.register(config)
        proxy = mgr.get_proxy("test-plugin")
        self.assertIsNotNone(proxy)
        self.assertIsInstance(proxy, GrpcPluginProxy)

    def test_get_proxy_nonexistent(self):
        mgr = PluginProcessManager()
        with self.assertRaises(KeyError):
            mgr.get_proxy("nonexistent")

    def test_auto_port_assignment(self):
        mgr = PluginProcessManager(base_port=60000)
        mgr.register(PluginProcessConfig(plugin_id="p1", command=["echo"]))
        mgr.register(PluginProcessConfig(plugin_id="p2", command=["echo"]))
        # Ports are assigned to config objects
        p1_cfg = mgr._processes["p1"].config
        p2_cfg = mgr._processes["p2"].config
        self.assertEqual(p1_cfg.port, 60000)
        self.assertEqual(p2_cfg.port, 60001)


# ── System Tools ───────────────────────────────────────────────────────────

from mas.runtime.plugins.system_tools import (
    SessionYieldTool,
    SessionSendTool,
    EnvInfoTool,
)


class TestSessionYieldTool(unittest.TestCase):
    """Tests for SessionYieldTool."""

    def test_tool_metadata(self):
        tool = SessionYieldTool()
        self.assertEqual(tool.get_name(), "session_yield")
        desc = tool.get_description()
        self.assertIn("pause", desc.lower())

    def test_execute_basic(self):
        tool = SessionYieldTool()
        result = tool.execute(message="Need user approval", yield_type="approval_needed")
        self.assertEqual(result["status"], "yielded")
        self.assertEqual(result["yield_type"], "approval_needed")


class TestSessionSendTool(unittest.TestCase):
    """Tests for SessionSendTool."""

    def test_tool_metadata(self):
        tool = SessionSendTool()
        self.assertEqual(tool.get_name(), "session_send")

    def test_execute_basic(self):
        tool = SessionSendTool()
        result = tool.execute(
            target_session_id="session-123",
            message="Hello from agent A",
        )
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["target_session_id"], "session-123")


class TestEnvInfoTool(unittest.TestCase):
    """Tests for EnvInfoTool."""

    def test_tool_metadata(self):
        tool = EnvInfoTool()
        self.assertEqual(tool.get_name(), "env_info")

    def test_execute_basic(self):
        tool = EnvInfoTool()
        result = tool.execute(section="agent")
        self.assertEqual(result["status"], "ok")
        self.assertIn("agent_id", result)


# ── Petri Net ──────────────────────────────────────────────────────────────

from mas.runtime.plugins.petri_net import (
    ArcType,
    PetriNet,
    PetriNetError,
    Place,
    Transition,
)


class TestPetriNetConstruction(unittest.TestCase):
    """Tests for Petri net construction."""

    def test_empty_net(self):
        net = PetriNet("empty")
        self.assertEqual(net.name, "empty")
        self.assertEqual(len(net.places), 0)
        self.assertEqual(len(net.transitions), 0)

    def test_add_place(self):
        net = PetriNet("test")
        p = net.add_place("p1", tokens=3)
        self.assertEqual(p.id, "p1")
        self.assertEqual(p.tokens, 3)
        self.assertEqual(net.marking, {"p1": 3})

    def test_add_place_duplicate_raises(self):
        net = PetriNet("test")
        net.add_place("p1")
        with self.assertRaises(PetriNetError):
            net.add_place("p1")

    def test_add_transition(self):
        net = PetriNet("test")
        t = net.add_transition("t1", priority=5)
        self.assertEqual(t.id, "t1")
        self.assertEqual(t.priority, 5)

    def test_add_transition_duplicate_raises(self):
        net = PetriNet("test")
        net.add_transition("t1")
        with self.assertRaises(PetriNetError):
            net.add_transition("t1")

    def test_add_arc(self):
        net = PetriNet("test")
        p = net.add_place("p1")
        t = net.add_transition("t1")
        arc = net.add_arc(p, t, weight=2)
        self.assertEqual(arc.source, "p1")
        self.assertEqual(arc.target, "t1")
        self.assertEqual(arc.weight, 2)

    def test_arc_bipartite_constraint(self):
        net = PetriNet("test")
        net.add_place("p1")
        net.add_place("p2")
        with self.assertRaises(PetriNetError):
            net.add_arc("p1", "p2")

    def test_arc_nonexistent_source(self):
        net = PetriNet("test")
        net.add_transition("t1")
        with self.assertRaises(PetriNetError):
            net.add_arc("missing", "t1")

    def test_place_capacity(self):
        net = PetriNet("test")
        p = net.add_place("p1", capacity=2)
        p.add_tokens(1)
        p.add_tokens(1)
        with self.assertRaises(PetriNetError):
            p.add_tokens(1)


class TestPetriNetFiring(unittest.TestCase):
    """Tests for transition firing."""

    def _simple_net(self) -> PetriNet:
        """Create a simple net: p1 --[t1]--> p2."""
        net = PetriNet("simple")
        net.add_place("p1", tokens=1)
        net.add_place("p2")
        net.add_transition("t1")
        net.add_arc("p1", "t1")
        net.add_arc("t1", "p2")
        return net

    def test_fire_simple(self):
        net = self._simple_net()
        self.assertTrue(net.is_enabled("t1"))
        record = net.fire("t1")
        self.assertEqual(record.transition_id, "t1")
        self.assertEqual(net.marking, {"p1": 0, "p2": 1})

    def test_fire_not_enabled(self):
        net = self._simple_net()
        net.fire("t1")
        self.assertFalse(net.is_enabled("t1"))
        with self.assertRaises(PetriNetError):
            net.fire("t1")

    def test_fire_weighted(self):
        net = PetriNet("weighted")
        net.add_place("p1", tokens=3)
        net.add_place("p2")
        net.add_transition("t1")
        net.add_arc("p1", "t1", weight=2)
        net.add_arc("t1", "p2", weight=1)
        net.fire("t1")
        self.assertEqual(net.marking, {"p1": 1, "p2": 1})

    def test_fork_join(self):
        """Classic fork/join pattern."""
        net = PetriNet("fork-join")
        net.add_place("start", tokens=1)
        net.add_place("a_ready")
        net.add_place("b_ready")
        net.add_place("done")
        net.add_transition("fork")
        net.add_transition("join")

        net.add_arc("start", "fork")
        net.add_arc("fork", "a_ready")
        net.add_arc("fork", "b_ready")
        net.add_arc("a_ready", "join")
        net.add_arc("b_ready", "join")
        net.add_arc("join", "done")

        # Fork
        self.assertTrue(net.is_enabled("fork"))
        net.fire("fork")
        self.assertEqual(net.marking["a_ready"], 1)
        self.assertEqual(net.marking["b_ready"], 1)

        # Join
        self.assertTrue(net.is_enabled("join"))
        net.fire("join")
        self.assertEqual(net.marking["done"], 1)

    def test_inhibitor_arc(self):
        """Inhibitor arc blocks transition when place has tokens."""
        net = PetriNet("inhibitor")
        net.add_place("p1", tokens=1)
        net.add_place("lock", tokens=1)
        net.add_place("p2")
        net.add_transition("t1")

        net.add_arc("p1", "t1")
        net.add_arc("lock", "t1", arc_type=ArcType.INHIBITOR)
        net.add_arc("t1", "p2")

        # Inhibitor blocks because lock has a token
        self.assertFalse(net.is_enabled("t1"))

        # Remove the lock token
        net.place("lock").remove_tokens(1)
        self.assertTrue(net.is_enabled("t1"))

    def test_read_arc(self):
        """Read arc checks without consuming."""
        net = PetriNet("read")
        net.add_place("input", tokens=1)
        net.add_place("resource", tokens=1)
        net.add_place("output")
        net.add_transition("t1")

        net.add_arc("input", "t1")
        net.add_arc("resource", "t1", arc_type=ArcType.READ)
        net.add_arc("t1", "output")

        net.fire("t1")
        # input consumed, resource NOT consumed (read arc)
        self.assertEqual(net.marking["input"], 0)
        self.assertEqual(net.marking["resource"], 1)
        self.assertEqual(net.marking["output"], 1)

    def test_guard_condition(self):
        """Guard function blocks transition."""
        net = PetriNet("guard")
        net.add_place("p1", tokens=1)
        net.add_place("p2")
        net.add_transition("t1", guard=lambda n: False)
        net.add_arc("p1", "t1")
        net.add_arc("t1", "p2")

        self.assertFalse(net.is_enabled("t1"))

    def test_priority_ordering(self):
        """Transitions fire in priority order."""
        net = PetriNet("priority")
        net.add_place("p", tokens=1)
        net.add_place("low_out")
        net.add_place("high_out")

        net.add_transition("low", priority=10)
        net.add_transition("high", priority=1)

        net.add_arc("p", "low")
        net.add_arc("low", "low_out")
        net.add_arc("p", "high")
        net.add_arc("high", "high_out")

        enabled = net.enabled_transitions()
        self.assertEqual(enabled[0], "high")

    def test_fire_enabled(self):
        """fire_enabled runs to completion."""
        net = PetriNet("chain")
        net.add_place("p1", tokens=1)
        net.add_place("p2")
        net.add_place("p3")
        net.add_transition("t1")
        net.add_transition("t2")
        net.add_arc("p1", "t1")
        net.add_arc("t1", "p2")
        net.add_arc("p2", "t2")
        net.add_arc("t2", "p3")

        records = net.fire_enabled()
        self.assertEqual(len(records), 2)
        self.assertEqual(net.marking, {"p1": 0, "p2": 0, "p3": 1})


class TestPetriNetAnalysis(unittest.TestCase):
    """Tests for Petri net analysis features."""

    def test_deadlock_detection(self):
        net = PetriNet("deadlock")
        net.add_place("p1", tokens=0)
        net.add_transition("t1")
        net.add_arc("p1", "t1")
        self.assertTrue(net.is_deadlocked())

    def test_not_deadlocked(self):
        net = PetriNet("live")
        net.add_place("p1", tokens=1)
        net.add_place("p2")
        net.add_transition("t1")
        net.add_arc("p1", "t1")
        net.add_arc("t1", "p2")
        self.assertFalse(net.is_deadlocked())

    def test_snapshot_and_restore(self):
        net = PetriNet("snap")
        net.add_place("p1", tokens=3)
        net.add_place("p2", tokens=0)
        snap = net.snapshot()
        self.assertEqual(snap["marking"], {"p1": 3, "p2": 0})

        net.place("p1").remove_tokens(2)
        net.set_marking(snap["marking"])
        self.assertEqual(net.place("p1").tokens, 3)

    def test_reset(self):
        net = PetriNet("reset")
        net.add_place("p1", tokens=5)
        net.add_place("p2", tokens=3)
        net.reset()
        self.assertEqual(net.marking, {"p1": 0, "p2": 0})

    def test_history(self):
        net = PetriNet("history")
        net.add_place("p1", tokens=2)
        net.add_place("p2")
        net.add_transition("t1")
        net.add_arc("p1", "t1")
        net.add_arc("t1", "p2")

        net.fire("t1")
        net.fire("t1")
        self.assertEqual(len(net.history), 2)
        self.assertEqual(net.history[0].transition_id, "t1")


# ── Mutual Exclusion (Classic Petri Net Pattern) ───────────────────────────

class TestPetriNetMutualExclusion(unittest.TestCase):
    """Test the mutex pattern — resource pool with bounded access."""

    def test_mutex_pattern(self):
        """Two agents compete for one resource."""
        net = PetriNet("mutex")
        net.add_place("mutex", tokens=1)
        net.add_place("a_waiting", tokens=1)
        net.add_place("b_waiting", tokens=1)
        net.add_place("a_working")
        net.add_place("b_working")

        net.add_transition("a_acquire")
        net.add_transition("b_acquire")
        net.add_transition("a_release")
        net.add_transition("b_release")

        # a_acquire: a_waiting + mutex → a_working
        net.add_arc("a_waiting", "a_acquire")
        net.add_arc("mutex", "a_acquire")
        net.add_arc("a_acquire", "a_working")

        # a_release: a_working → a_waiting + mutex
        net.add_arc("a_working", "a_release")
        net.add_arc("a_release", "a_waiting")
        net.add_arc("a_release", "mutex")

        # b_acquire: b_waiting + mutex → b_working
        net.add_arc("b_waiting", "b_acquire")
        net.add_arc("mutex", "b_acquire")
        net.add_arc("b_acquire", "b_working")

        # b_release: b_working → b_waiting + mutex
        net.add_arc("b_working", "b_release")
        net.add_arc("b_release", "b_waiting")
        net.add_arc("b_release", "mutex")

        # Both can acquire, but only one at a time (mutex has 1 token)
        enabled = net.enabled_transitions()
        self.assertIn("a_acquire", enabled)
        self.assertIn("b_acquire", enabled)

        # A acquires
        net.fire("a_acquire")
        self.assertEqual(net.marking["mutex"], 0)
        self.assertEqual(net.marking["a_working"], 1)

        # B cannot acquire (no mutex token)
        self.assertFalse(net.is_enabled("b_acquire"))

        # A releases
        net.fire("a_release")
        self.assertEqual(net.marking["mutex"], 1)

        # Now B can acquire
        self.assertTrue(net.is_enabled("b_acquire"))


if __name__ == "__main__":
    unittest.main()

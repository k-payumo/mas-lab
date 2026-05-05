"""
Tests for ObservabilityPlugin - Telemetry via Hooks.

Validates the CORRECT architecture:
- Telemetry built ON HOOKS, not hard-coded in agent code
- EventRecorder injected via plugin, not constructor parameter
- All operations observable without modifying business logic
- Plugin can be disabled/swapped without breaking agents
"""

import pytest
import time
from pathlib import Path

from mas.runtime.core.base_agent import BaseAgent
from mas.runtime.core.plugin_registry import PluginRegistry
from mas.library.standard.plugins.obs_plugin import ObservabilityPlugin


class MockRecorder:
    """Mock recorder that stores events in memory."""
    
    def __init__(self):
        self.events = []
    
    def emit(self, event):
        """Store event in memory."""
        self.events.append(event)
    
    def get_events(self, kind=None):
        """Get events filtered by kind."""
        if kind is None:
            return self.events
        return [e for e in self.events if e.get("kind") == kind]
    
    def clear(self):
        """Clear all events."""
        self.events = []


class FailingRecorder:
    """Recorder double that always raises to validate plugin isolation."""

    def emit(self, event):
        raise RuntimeError(f"emit failed for {event.get('kind')}")


class MockAgent(BaseAgent):
    """Test agent with plugin registry."""
    
    def __init__(self, agent_id="test_agent"):
        super().__init__(agent_id=agent_id)


class TestObservabilityPluginBasic:
    """Basic observability plugin tests."""
    
    def test_plugin_initialization(self):
        """Test plugin can be initialized and registered."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        assert plugin.recorder is recorder
        assert len(agent.registry.get_plugins()) == 1
    
    def test_execution_hooks_emit_events(self):
        """Test execution lifecycle emits telemetry."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Trigger execution hooks
        agent.registry.execute_hooks("pre_execution")
        agent.registry.execute_hooks("post_execution", status="success")
        
        # Verify events emitted:
        # execution_start, infrastructure_info, processing_call_start,
        # processing_call_end (fallback — no LLM call in this test),
        # execution_end
        events = recorder.get_events()
        assert len(events) == 5
        
        start_event = events[0]
        assert start_event["kind"] == "execution_start"
        assert start_event["agent_id"] == "test_agent"
        assert "timestamp" in start_event

        infra_event = events[1]
        assert infra_event["kind"] == "infrastructure_info"

        pc_start = events[2]
        assert pc_start["kind"] == "processing_call_start"
        assert pc_start["parent_call_id"] == start_event["call_id"]

        pc_end = events[3]
        assert pc_end["kind"] == "processing_call_end"
        assert pc_end["call_id"] == pc_start["call_id"]

        end_event = events[4]
        assert end_event["kind"] == "execution_end"
        assert end_event["status"] == "success"
    
    def test_llm_call_hooks_with_latency(self):
        """Test LLM call hooks track latency."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Simulate LLM call (obs now listens to post_context_assembly for start)
        agent.registry.execute_hooks("post_context_assembly", {"model": "gpt-4", "messages": [{"role": "user", "content": "test"}]})
        time.sleep(0.01)  # Simulate API latency
        agent.registry.execute_hooks("post_llm_call", data={"response": "Hello"}, tokens_used=50)
        
        # Verify events
        start_events = recorder.get_events("llm_call_start")
        end_events = recorder.get_events("llm_call_end")
        
        assert len(start_events) == 1
        assert len(end_events) == 1
        
        start_event = start_events[0]
        assert start_event["model"] == "gpt-4"
        assert len(start_event["messages"]) == 1
        
        end_event = end_events[0]
        assert end_event["response"] == {"response": "Hello"}
        assert end_event["tokens_used"] == 50
        assert end_event["latency_ms"] is not None
        assert end_event["latency_ms"] > 5  # At least 5ms (we slept 10ms)
    
    def test_tool_call_hooks(self):
        """Test tool execution observable via hooks."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Simulate tool call
        agent.registry.execute_hooks("pre_tool_call", tool_name="calculator", arguments={"expr": "2+2"})
        agent.registry.execute_hooks("post_tool_call", data={"result": 4}, tool_name="calculator", status="success")
        
        # Verify events
        start_events = recorder.get_events("tool_call_start")
        end_events = recorder.get_events("tool_call_end")
        
        assert len(start_events) == 1
        assert len(end_events) == 1
        
        assert start_events[0]["tool_name"] == "calculator"
        assert start_events[0]["arguments"] == {"expr": "2+2"}
        
        assert end_events[0]["result"] == {"result": 4}
        assert end_events[0]["status"] == "success"
    
    def test_memory_hooks(self):
        """Test memory operations observable."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Simulate memory write
        agent.registry.execute_hooks("pre_memory_store", data={"key": "value"}, memory_type="short_term")
        agent.registry.execute_hooks("post_memory_store", memory_type="short_term", status="success")
        
        # Verify events
        start_events = recorder.get_events("memory_store_start")
        end_events = recorder.get_events("memory_store_end")
        
        assert len(start_events) == 1
        assert len(end_events) == 1
        
        assert start_events[0]["memory_type"] == "short_term"
        assert start_events[0]["data"] == {"key": "value"}
        
        assert end_events[0]["status"] == "success"

    def test_memory_read_hooks(self):
        """Test memory reads are observable."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)

        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)

        agent.registry.execute_hooks("pre_memory_read", data={"key": "episodic", "query": {"limit": 1}})
        agent.registry.execute_hooks("post_memory_read", data={"items": ["x"]}, status="success")

        start_events = recorder.get_events("memory_read_start")
        end_events = recorder.get_events("memory_read_end")

        assert len(start_events) == 1
        assert len(end_events) == 1
        assert start_events[0]["key"] == "episodic"
        assert end_events[0]["result"] == {"items": ["x"]}


class TestObservabilityPluginAdvanced:
    """Advanced observability tests."""
    
    def test_nested_operations_tracked(self):
        """Test nested operation stack tracking."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Nested operations: execution > llm_call > tool_call
        # obs now captures llm_call_start via post_context_assembly (after assembly)
        agent.registry.execute_hooks("pre_execution")
        agent.registry.execute_hooks("post_context_assembly", {"model": "gpt-4", "messages": []})
        agent.registry.execute_hooks("pre_tool_call", tool_name="search")
        agent.registry.execute_hooks("post_tool_call", data={"results": []}, tool_name="search")
        agent.registry.execute_hooks("post_llm_call", data={"response": "Done"})
        agent.registry.execute_hooks("post_execution", status="success")
        
        # Verify all events captured.
        # Sequence: execution_start, infrastructure_info,
        # processing_call_start, processing_call_end (closed by
        # pre_llm_call), llm_call_start, tool_call_start, tool_call_end,
        # llm_call_end, execution_end
        events = recorder.get_events()
        assert len(events) == 9

        # Verify correct order
        assert events[0]["kind"] == "execution_start"
        assert events[1]["kind"] == "infrastructure_info"
        assert events[2]["kind"] == "processing_call_start"
        assert events[3]["kind"] == "processing_call_end"
        assert events[4]["kind"] == "llm_call_start"
        assert events[5]["kind"] == "tool_call_start"
        assert events[6]["kind"] == "tool_call_end"
        assert events[7]["kind"] == "llm_call_end"
        assert events[8]["kind"] == "execution_end"
    
    def test_inter_agent_communication_hooks(self):
        """Test L9/L8 inter-agent communication observable."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent(agent_id="agent1")
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Simulate message send to another agent
        agent.registry.execute_hooks(
            "pre_agent_communication",
            source_id="agent1",
            target_id="agent2",
            message_type="REQUEST"
        )
        agent.registry.execute_hooks(
            "post_agent_communication",
            source_id="agent1",
            target_id="agent2",
            status="sent"
        )
        
        # Verify events
        start_events = recorder.get_events("agent_communication_start")
        end_events = recorder.get_events("agent_communication_end")
        
        assert len(start_events) == 1
        assert len(end_events) == 1
        
        assert start_events[0]["source_agent_id"] == "agent1"
        assert start_events[0]["target_agent_id"] == "agent2"
        assert start_events[0]["message_type"] == "REQUEST"
        
        assert end_events[0]["status"] == "sent"
    
    def test_state_update_hooks(self):
        """Test intra-agent state changes observable."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Simulate state transition
        agent.registry.execute_hooks(
            "pre_agent_state_update",
            operation="transition",
            target="state_machine",
            **{"from": "idle", "to": "working"}
        )
        agent.registry.execute_hooks(
            "post_agent_state_update",
            operation="transition",
            status="success"
        )
        
        # Verify events
        start_events = recorder.get_events("state_update_start")
        end_events = recorder.get_events("state_update_end")
        
        assert len(start_events) == 1
        assert len(end_events) == 1
        
        assert start_events[0]["operation"] == "transition"
        assert start_events[0]["from"] == "idle"
        assert start_events[0]["to"] == "working"
        
        assert end_events[0]["status"] == "success"

    def test_user_io_events_are_emitted(self):
        """Test ingress and egress are observable as explicit events."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)

        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)

        agent.registry.execute_hooks("user_input", {"prompt": "Q", "input": "hello", "source": "user"})
        agent.registry.execute_hooks("user_output", {"message": "world", "message_type": "info"})

        in_events = recorder.get_events("user_input")
        out_events = recorder.get_events("user_output")

        assert len(in_events) == 1
        assert len(out_events) == 1
        assert in_events[0]["input"] == "hello"
        assert out_events[0]["message"] == "world"
    
    def test_plugin_can_be_disabled(self):
        """Test telemetry stops when plugin disabled."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Execute with plugin enabled
        # pre_execution emits 3 events: execution_start, infrastructure_info,
        # processing_call_start
        agent.registry.execute_hooks("pre_execution")
        assert len(recorder.get_events()) == 3
        
        # Disable plugin
        agent.registry._plugins[0].enabled = False
        agent.registry._cache_dirty = True
        
        # Execute with plugin disabled
        agent.registry.execute_hooks("post_execution")
        assert len(recorder.get_events()) == 3  # No new events
    
    def test_multiple_recorders_composable(self):
        """Test multiple observability plugins can coexist."""
        recorder1 = MockRecorder()
        recorder2 = MockRecorder()
        
        plugin1 = ObservabilityPlugin(recorder1)
        plugin2 = ObservabilityPlugin(recorder2)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin1, "obs1", priority=0)
        agent.registry.register_plugin(plugin2, "obs2", priority=10)
        
        # Execute hook
        # pre_execution emits 3 events: execution_start, infrastructure_info,
        # processing_call_start
        agent.registry.execute_hooks("pre_execution")

        # Both recorders should capture events
        assert len(recorder1.get_events()) == 3
        assert len(recorder2.get_events()) == 3

        # Events should be identical
        assert recorder1.get_events()[0]["kind"] == recorder2.get_events()[0]["kind"]


class TestObservabilityPluginArchitecture:
    """Test architectural correctness."""
    
    def test_no_hard_coded_recorder_in_agent(self):
        """Test agent doesn't need hard-coded recorder."""
        # Agent without observability plugin = no telemetry
        agent = MockAgent()
        
        # Execute hooks - should work without errors
        agent.registry.execute_hooks("pre_execution")
        agent.registry.execute_hooks("post_execution")
        
        # No recorder needed in agent
        assert not hasattr(agent, 'recorder') or agent.recorder is None
    
    def test_telemetry_via_hooks_not_direct_calls(self):
        """Test telemetry happens via hooks, not direct emit() calls."""
        recorder = MockRecorder()
        plugin = ObservabilityPlugin(recorder)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)
        
        # Business logic just executes hooks
        # NO direct recorder.emit() calls needed
        agent.registry.execute_hooks("pre_tool_call", tool_name="test")
        agent.registry.execute_hooks("post_tool_call", data={"result": "ok"})
        
        # Telemetry happens automatically
        assert len(recorder.get_events()) == 2
        assert recorder.get_events()[0]["kind"] == "tool_call_start"
        assert recorder.get_events()[1]["kind"] == "tool_call_end"
    
    def test_observability_is_swappable(self):
        """Test observability backend can be swapped."""
        recorder1 = MockRecorder()
        recorder2 = MockRecorder()
        
        plugin1 = ObservabilityPlugin(recorder1)
        
        agent = MockAgent()
        agent.registry.register_plugin(plugin1, "observability", priority=0)
        
        # Execute with recorder1
        # pre_execution emits 3 events: execution_start, infrastructure_info,
        # processing_call_start
        agent.registry.execute_hooks("pre_execution")
        assert len(recorder1.get_events()) == 3
        assert len(recorder2.get_events()) == 0
        
        # Swap to recorder2
        agent.registry._plugins[0].instance = ObservabilityPlugin(recorder2)
        agent.registry._cache_dirty = True
        
        # Execute with recorder2
        agent.registry.execute_hooks("post_execution")
        assert len(recorder1.get_events()) == 3  # No new events
        assert len(recorder2.get_events()) == 1  # New event in recorder2

    def test_recorder_failures_do_not_break_hook_flow(self):
        """Telemetry backend failures must not break agent lifecycle hooks."""
        plugin = ObservabilityPlugin(FailingRecorder())

        agent = MockAgent()
        agent.registry.register_plugin(plugin, "observability", priority=0)

        agent.registry.execute_hooks("pre_execution")
        agent.registry.execute_hooks("pre_llm_call", model="gpt-4", messages=[{"role": "user", "content": "test"}])
        agent.registry.execute_hooks("post_llm_call", data={"content": "ok"})
        agent.registry.execute_hooks("post_execution", status="success")

        assert plugin._call_id_stack == []
        assert plugin._operation_stack == []
        assert plugin._pending_processing_call_ids == []

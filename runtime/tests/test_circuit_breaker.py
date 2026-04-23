"""
Circuit Breaker Tests - Fault Isolation.

Validates that failed plugins don't crash agents (Evaluation 5).

Architecture:
- Non-blocking hooks isolate failures (circuit breaker pattern)
- Blocking hooks propagate failures (fail-fast for critical operations)
- hook_error events emitted for observability
- Other plugins continue executing after failure
"""

import pytest

from mas.runtime.core.base_agent import BaseAgent
from mas.runtime.core.plugin_registry import PluginRegistry


class MockRecorder:
    """Mock recorder that stores events in memory."""
    
    def __init__(self):
        self._events = []
    
    def emit(self, event):
        """Store event in memory."""
        self._events.append(event)
    
    def get_all(self):
        """Return all recorded events."""
        return self._events


class MockAgent:
    """Mock agent with recorder for circuit breaker tests."""
    
    def __init__(self):
        self.recorder = MockRecorder()
        self.plugin_registry = PluginRegistry(self)


class FailingPlugin:
    """Plugin that always fails in hooks."""
    
    def __init__(self, fail_in: str = "post_llm_call"):
        self.fail_in = fail_in
        self.executed = False
    
    def on_post_llm_call(self, data=None):
        """Non-blocking hook that fails."""
        self.executed = True
        raise RuntimeError("LLM monitoring failed")
    
    def on_pre_execution(self, data=None):
        """Blocking hook that fails."""
        self.executed = True
        raise RuntimeError("Pre-execution validation failed")
    
    def on_post_tool_call(self, data=None):
        """Non-blocking hook that fails."""
        self.executed = True
        raise RuntimeError("Tool monitoring failed")


class WorkingPlugin:
    """Plugin that always succeeds."""
    
    def __init__(self):
        self.execution_count = 0
    
    def on_post_llm_call(self, data=None):
        self.execution_count += 1
        return data
    
    def on_post_tool_call(self, data=None):
        self.execution_count += 1
        return data


class TestCircuitBreakerNonBlocking:
    """Test circuit breaker for non-blocking hooks."""
    
    def test_non_blocking_hook_failure_isolated(self):
        """Non-blocking hook failure doesn't crash agent."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing = FailingPlugin(fail_in="post_llm_call")
        registry.register_plugin(failing, "failing", priority=50)
        
        # Execute non-blocking hook - should NOT raise
        result = registry.execute_hooks("post_llm_call", data={"response": "Hello"})
        
        # Agent continues operating
        assert result == {"response": "Hello"}
        assert failing.executed is True
        
        # Error logged to recorder
        events = agent.recorder.get_all()
        error_events = [e for e in events if e.get("kind") == "hook_error"]
        assert len(error_events) == 1
        assert error_events[0]["hook"] == "post_llm_call"
        assert error_events[0]["plugin"] == "FailingPlugin"
        assert "LLM monitoring failed" in error_events[0]["error"]
    
    def test_other_plugins_continue_after_failure(self):
        """Other plugins execute normally after one fails."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        # Register 3 plugins: working1, failing, working2
        working1 = WorkingPlugin()
        failing = FailingPlugin(fail_in="post_llm_call")
        working2 = WorkingPlugin()
        
        registry.register_plugin(working1, "working1", priority=10)
        registry.register_plugin(failing, "failing", priority=50)
        registry.register_plugin(working2, "working2", priority=90)
        
        # Execute hook
        result = registry.execute_hooks("post_llm_call", data={"response": "Test"})
        
        # All plugins executed (including failing one)
        assert working1.execution_count == 1
        assert failing.executed is True
        assert working2.execution_count == 1
        
        # Agent continues operating
        assert result == {"response": "Test"}
    
    def test_multiple_non_blocking_failures_isolated(self):
        """Multiple non-blocking failures don't accumulate."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing1 = FailingPlugin(fail_in="post_llm_call")
        failing2 = FailingPlugin(fail_in="post_llm_call")
        working = WorkingPlugin()
        
        registry.register_plugin(failing1, "failing1", priority=10)
        registry.register_plugin(failing2, "failing2", priority=50)
        registry.register_plugin(working, "working", priority=90)
        
        # Execute hook - should NOT crash despite 2 failures
        result = registry.execute_hooks("post_llm_call", data={"response": "OK"})
        
        # All executed
        assert failing1.executed is True
        assert failing2.executed is True
        assert working.execution_count == 1
        
        # Both errors logged
        events = agent.recorder.get_all()
        error_events = [e for e in events if e.get("kind") == "hook_error"]
        assert len(error_events) == 2
    
    def test_circuit_breaker_per_hook_type(self):
        """Circuit breaker isolates failures per hook type."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing = FailingPlugin(fail_in="post_tool_call")
        working = WorkingPlugin()
        
        registry.register_plugin(failing, "failing", priority=50)
        registry.register_plugin(working, "working", priority=90)
        
        # post_tool_call fails (failing plugin throws, working plugin succeeds)
        result1 = registry.execute_hooks("post_tool_call", data={"result": "OK"})
        assert result1 == {"result": "OK"}
        assert working.execution_count == 1  # post_tool_call executed
        
        # post_llm_call succeeds (different hook, no failures)
        result2 = registry.execute_hooks("post_llm_call", data={"response": "Hi"})
        assert result2 == {"response": "Hi"}
        assert working.execution_count == 2  # Both hooks executed


class TestCircuitBreakerBlocking:
    """Test that blocking hooks still propagate errors."""
    
    def test_blocking_hook_failure_propagates(self):
        """Blocking hook failure should crash (fail-fast)."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing = FailingPlugin(fail_in="pre_execution")
        registry.register_plugin(failing, "failing", priority=50)
        
        # Execute blocking hook - SHOULD raise
        with pytest.raises(RuntimeError, match="Pre-execution validation failed"):
            registry.execute_hooks("pre_execution")
        
        # Error still logged before propagation
        events = agent.recorder.get_all()
        error_events = [e for e in events if e.get("kind") == "hook_error"]
        assert len(error_events) == 1
    
    def test_blocking_failure_stops_subsequent_plugins(self):
        """Blocking failure prevents later plugins from executing."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing = FailingPlugin(fail_in="pre_execution")
        working = WorkingPlugin()
        
        registry.register_plugin(failing, "failing", priority=10)
        registry.register_plugin(working, "working", priority=90)  # Later priority
        
        # Execute - fails at first plugin
        with pytest.raises(RuntimeError):
            registry.execute_hooks("pre_execution")
        
        # Working plugin never executed (fail-fast)
        assert working.execution_count == 0


@pytest.mark.asyncio
class TestCircuitBreakerAsync:
    """Test circuit breaker with async hooks."""
    
    async def test_async_non_blocking_hook_isolated(self):
        """Async non-blocking hook failure isolated."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        class AsyncFailingPlugin:
            def __init__(self):
                self.executed = False
            
            async def on_post_llm_call(self, data=None):
                self.executed = True
                raise RuntimeError("Async monitoring failed")
        
        failing = AsyncFailingPlugin()
        registry.register_plugin(failing, "async_failing", priority=50)
        
        # Execute - should NOT crash
        result = await registry.execute_hooks_async("post_llm_call", data={"response": "Test"})
        assert result == {"response": "Test"}
        assert failing.executed is True
        
        # Error logged
        events = agent.recorder.get_all()
        error_events = [e for e in events if e.get("kind") == "hook_error"]
        assert len(error_events) == 1


class TestCircuitBreakerObservability:
    """Test circuit breaker observability features."""
    
    def test_hook_error_event_structure(self):
        """Verify hook_error event contains required fields."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing = FailingPlugin(fail_in="post_llm_call")
        registry.register_plugin(failing, "failing", priority=50)
        
        registry.execute_hooks("post_llm_call", data={})
        
        events = agent.recorder.get_all()
        error_event = [e for e in events if e.get("kind") == "hook_error"][0]
        
        # Required fields for debugging
        assert "kind" in error_event
        assert "hook" in error_event
        assert "plugin" in error_event
        assert "error" in error_event
        
        assert error_event["kind"] == "hook_error"
        assert error_event["hook"] == "post_llm_call"
        assert error_event["plugin"] == "FailingPlugin"
        assert isinstance(error_event["error"], str)
    
    def test_multiple_hook_errors_tracked(self):
        """Multiple failures tracked separately."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing = FailingPlugin(fail_in="post_llm_call")
        registry.register_plugin(failing, "failing", priority=50)
        
        # Execute hook twice
        registry.execute_hooks("post_llm_call", data={})
        registry.execute_hooks("post_llm_call", data={})
        
        events = agent.recorder.get_all()
        error_events = [e for e in events if e.get("kind") == "hook_error"]
        
        # Both failures logged
        assert len(error_events) == 2
        assert all(e["plugin"] == "FailingPlugin" for e in error_events)


class TestCircuitBreakerEdgeCases:
    """Test edge cases and boundary conditions."""
    
    def test_no_plugins_registered(self):
        """Circuit breaker works with empty plugin list."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        # Execute hook with no plugins - should work
        result = registry.execute_hooks("post_llm_call", data={"response": "OK"})
        assert result == {"response": "OK"}
    
    def test_disabled_plugin_skipped(self):
        """Disabled failing plugin doesn't trigger circuit breaker."""
        agent = MockAgent()
        registry = agent.plugin_registry
        
        failing = FailingPlugin(fail_in="post_llm_call")
        registry.register_plugin(failing, "failing", priority=50)
        
        # Disable plugin
        registry._plugins[0].enabled = False
        registry._cache_dirty = True
        
        # Execute - no error
        result = registry.execute_hooks("post_llm_call", data={})
        assert result == {}
        assert failing.executed is False
        
        # No hook_error events
        events = agent.recorder.get_all()
        error_events = [e for e in events if e.get("kind") == "hook_error"]
        assert len(error_events) == 0

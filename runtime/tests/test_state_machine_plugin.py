"""
Tests for StateMachinePlugin.

This test suite validates:
- State management (current state, history)
- State transitions (with/without guards)
- State handlers (code execution in each state)
- Hook integration (state changes fire hooks)
- Transition guards (conditional state changes)
- Observability (state history, events)
"""

import sys
from pathlib import Path

import pytest

# Add src to path
src_path = Path(__file__).parent.parent / "src"
sys.path.insert(0, str(src_path))

from mas.library.standard.plugins.core_plugins import StateMachinePlugin
from mas.runtime.core import BaseAgent
from mas.runtime.core.state_machine import StateEnum, StateTransitionEvent


# Define test states
class MockStates(StateEnum):
    IDLE = "idle"
    WORKING = "working"
    PAUSED = "paused"
    DONE = "done"
    ERROR = "error"


# Mock recorder for testing
class MockRecorder:
    def __init__(self):
        self.events = []
    
    def record(self, event):
        self.events.append(event)


# Test agent with state machine
class MockAgent(BaseAgent):
    def __init__(self, agent_id, initial_state=MockStates.IDLE, **kwargs):
        super().__init__(agent_id=agent_id, **kwargs)
        self.state_machine = StateMachinePlugin(
            agent_id=agent_id,
            initial_state=initial_state,
            recorder=kwargs.get("recorder"),
        )
        self.register_plugin(self.state_machine)
        self.execution_log = []
    
    def log(self, message):
        self.execution_log.append(message)


class TestStateMachinePlugin:
    """Test suite for StateMachinePlugin."""
    
    def test_initialization(self):
        """Test agent initializes with correct state."""
        agent = MockAgent(agent_id="test-1")
        
        assert agent.state_machine.get_current_state() == MockStates.IDLE
        assert len(agent.state_machine.state_history) == 0
        assert agent.agent_id == "test-1"
    
    def test_simple_transition(self):
        """Test basic state transition."""
        agent = MockAgent(agent_id="test-2")
        
        # Transition to new state
        success = agent.state_machine.transition_to(MockStates.WORKING)
        
        assert success is True
        assert agent.state_machine.get_current_state() == MockStates.WORKING
        assert MockStates.IDLE in agent.state_machine.state_history
    
    def test_transition_to_same_state(self):
        """Test transitioning to current state (no-op)."""
        agent = MockAgent(agent_id="test-3")
        
        # Transition to current state
        success = agent.state_machine.transition_to(MockStates.IDLE)
        
        assert success is True
        assert agent.state_machine.get_current_state() == MockStates.IDLE
        assert len(agent.state_machine.state_history) == 0  # No change
    
    def test_state_history(self):
        """Test state history tracking."""
        agent = MockAgent(agent_id="test-4")
        
        # Make multiple transitions
        agent.state_machine.transition_to(MockStates.WORKING)
        agent.state_machine.transition_to(MockStates.PAUSED)
        agent.state_machine.transition_to(MockStates.WORKING)
        agent.state_machine.transition_to(MockStates.DONE)
        
        history = agent.state_machine.get_state_history()
        assert history == [
            MockStates.IDLE,
            MockStates.WORKING,
            MockStates.PAUSED,
            MockStates.WORKING
        ]
    
    def test_state_handlers(self):
        """Test state handler registration and execution."""
        agent = MockAgent(agent_id="test-5")
        
        # Register handlers
        agent.state_machine.register_state_handler(
            MockStates.IDLE,
            lambda: agent.log("idle")
        )
        agent.state_machine.register_state_handler(
            MockStates.WORKING,
            lambda: agent.log("working")
        )
        
        # Execute handlers
        agent.state_machine.execute_current_state()  # Should log "idle"
        agent.state_machine.transition_to(MockStates.WORKING)
        agent.state_machine.execute_current_state()  # Should log "working"
        
        assert agent.execution_log == ["idle", "working"]
    
    def test_transition_with_guard_allowed(self):
        """Test transition with guard that allows it."""
        agent = MockAgent(agent_id="test-6")
        agent.work_done = True
        
        # Add transition with guard
        agent.state_machine.add_transition(
            MockStates.WORKING,
            MockStates.DONE,
            guard=lambda a: a.work_done is True
        )
        
        # Should allow transition
        agent.state_machine.transition_to(MockStates.WORKING)
        success = agent.state_machine.transition_to(MockStates.DONE)
        
        assert success is True
        assert agent.state_machine.get_current_state() == MockStates.DONE
    
    def test_transition_with_guard_blocked(self):
        """Test transition with guard that blocks it."""
        agent = MockAgent(agent_id="test-7")
        agent.work_done = False
        
        # Add transition with guard
        agent.state_machine.add_transition(
            MockStates.WORKING,
            MockStates.DONE,
            guard=lambda a: a.work_done is True
        )
        
        # Should block transition
        agent.state_machine.transition_to(MockStates.WORKING)
        success = agent.state_machine.transition_to(MockStates.DONE)
        
        assert success is False
        assert agent.state_machine.get_current_state() == MockStates.WORKING  # Still in WORKING
    
    def test_transition_action(self):
        """Test transition with action."""
        agent = MockAgent(agent_id="test-8")
        
        # Add transition with action
        agent.state_machine.add_transition(
            MockStates.IDLE,
            MockStates.WORKING,
            action=lambda a: a.log("transition_action")
        )
        
        # Transition should execute action
        agent.state_machine.transition_to(MockStates.WORKING)
        
        assert "transition_action" in agent.execution_log
        assert agent.state_machine.get_current_state() == MockStates.WORKING
    
    def test_transition_hooks(self):
        """Test transition-specific hooks."""
        agent = MockAgent(agent_id="test-9")
        hook_calls = []
        
        # Register hook for specific transition
        def my_hook(event: StateTransitionEvent):
            hook_calls.append({
                "from": event.from_state,
                "to": event.to_state
            })
        
        agent.state_machine.register_transition_hook(
            MockStates.IDLE,
            MockStates.WORKING,
            my_hook
        )
        
        # Transition should fire hook
        agent.state_machine.transition_to(MockStates.WORKING)
        
        assert len(hook_calls) == 1
        assert hook_calls[0]["from"] == MockStates.IDLE
        assert hook_calls[0]["to"] == MockStates.WORKING
    
    def test_recorder_integration(self):
        """Test event recording on transitions."""
        recorder = MockRecorder()
        agent = MockAgent(agent_id="test-10", recorder=recorder)
        
        # Make transitions
        agent.state_machine.transition_to(MockStates.WORKING)
        agent.state_machine.transition_to(MockStates.DONE)
        
        # Check events recorded
        assert len(recorder.events) == 2
        assert recorder.events[0]["kind"] == "state_transition"
        assert recorder.events[0]["from_state"] == "idle"
        assert recorder.events[0]["to_state"] == "working"
        assert recorder.events[1]["from_state"] == "working"
        assert recorder.events[1]["to_state"] == "done"
    
    def test_transition_metadata(self):
        """Test transition with metadata."""
        recorder = MockRecorder()
        agent = MockAgent(agent_id="test-11", recorder=recorder)
        
        # Transition with metadata
        agent.state_machine.transition_to(
            MockStates.WORKING,
            metadata={"reason": "user_request", "priority": "high"}
        )
        
        # Check metadata in event
        event = recorder.events[0]
        assert event["metadata"]["reason"] == "user_request"
        assert event["metadata"]["priority"] == "high"
    
    def test_no_handler_for_state(self):
        """Test executing state with no handler (should not crash)."""
        agent = MockAgent(agent_id="test-12")
        
        # Execute state with no handler (should print warning)
        agent.state_machine.execute_current_state()  # No crash
        
        # Now register handler and execute
        agent.state_machine.register_state_handler(
            MockStates.IDLE,
            lambda: agent.log("handler_called")
        )
        agent.state_machine.execute_current_state()
        
        assert "handler_called" in agent.execution_log
    
    def test_complex_workflow(self):
        """Test complex workflow with guards, actions, and handlers."""
        recorder = MockRecorder()
        agent = MockAgent(agent_id="test-13", recorder=recorder)
        agent.work_count = 0
        agent.max_work = 3
        
        # Register handlers
        agent.state_machine.register_state_handler(
            MockStates.IDLE,
            lambda: agent.state_machine.transition_to(MockStates.WORKING)
        )
        agent.state_machine.register_state_handler(
            MockStates.WORKING,
            lambda: (
                setattr(agent, 'work_count', agent.work_count + 1),
                agent.log(f"work_{agent.work_count}"),
                agent.state_machine.transition_to(MockStates.DONE) if agent.work_count >= agent.max_work else None
            )
        )
        agent.state_machine.register_state_handler(
            MockStates.DONE,
            lambda: agent.log("all_done")
        )
        
        # Run workflow
        for _ in range(5):  # Safety limit
            agent.state_machine.execute_current_state()
            if agent.state_machine.get_current_state() == MockStates.DONE:
                # Execute DONE state handler
                agent.state_machine.execute_current_state()
                break
        
        # Check results
        assert agent.state_machine.get_current_state() == MockStates.DONE
        assert agent.work_count == 3
        assert "work_1" in agent.execution_log
        assert "work_2" in agent.execution_log
        assert "work_3" in agent.execution_log
        assert "all_done" in agent.execution_log
    
    def test_multiple_transition_hooks(self):
        """Test multiple hooks on same transition."""
        agent = MockAgent(agent_id="test-14")
        calls = []
        
        # Register multiple hooks
        agent.state_machine.register_transition_hook(
            MockStates.IDLE,
            MockStates.WORKING,
            lambda e: calls.append("hook1")
        )
        agent.state_machine.register_transition_hook(
            MockStates.IDLE,
            MockStates.WORKING,
            lambda e: calls.append("hook2")
        )
        
        # Transition should fire both hooks
        agent.state_machine.transition_to(MockStates.WORKING)
        
        assert calls == ["hook1", "hook2"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

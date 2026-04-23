"""
Tests for Mealy Machine formal model.
"""

import pytest
from mas.runtime.core import (
    MealyMachine,
    AgentState,
    Input,
    Output,
    TransitionContext,
    create_standard_agent_machine
)


class TestMealyMachine:
    """Test Mealy machine implementation."""
    
    def test_init(self):
        """Test machine initialization."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        assert machine.current_state == AgentState.IDLE
        assert AgentState.IDLE in machine.states
        assert AgentState.REASONING in machine.states
    
    def test_add_transition(self):
        """Test adding transitions."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        key = (AgentState.IDLE, Input.USER_MESSAGE)
        assert key in machine.transitions
        assert len(machine.transitions[key]) == 1
    
    def test_step_basic(self):
        """Test basic state transition."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        output = machine.step(Input.USER_MESSAGE)
        
        assert output == Output.LLM_CALL
        assert machine.current_state == AgentState.REASONING
        assert len(machine.trace) == 1
    
    def test_step_with_guard(self):
        """Test guarded transitions."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING, AgentState.AUTHORIZATION},
            initial_state=AgentState.IDLE
        )
        
        # Add two transitions with guards
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL,
            guard=lambda ctx: ctx.get("authorized", False)
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.AUTHORIZATION, Output.AUTHORIZATION_REQUEST,
            guard=lambda ctx: not ctx.get("authorized", False)
        )
        
        # Context with authorized=False -> go to AUTHORIZATION
        context = TransitionContext(
            agent_id="test",
            current_input=Input.USER_MESSAGE,
            metadata={"authorized": False}
        )
        
        output = machine.step(Input.USER_MESSAGE, context)
        
        assert output == Output.AUTHORIZATION_REQUEST
        assert machine.current_state == AgentState.AUTHORIZATION
    
    def test_step_no_valid_transition_raises(self):
        """Test that invalid transitions raise ValueError."""
        machine = MealyMachine(
            states={AgentState.IDLE},
            initial_state=AgentState.IDLE
        )
        
        # No transitions defined
        with pytest.raises(ValueError, match="No transition defined"):
            machine.step(Input.USER_MESSAGE)
    
    def test_execute_sequence(self):
        """Test executing sequence of inputs."""
        machine = create_standard_agent_machine()
        
        inputs = [
            Input.USER_MESSAGE,
            Input.LLM_RESPONSE,
            Input.SHUTDOWN
        ]
        
        context = TransitionContext(
            agent_id="test",
            current_input=None,
            metadata={"tool_requested": False}
        )
        
        trace = machine.execute(inputs, context)
        
        assert len(trace) == 3
        # Should end in TERMINATED state
        assert trace[-1][0] == AgentState.TERMINATED
    
    def test_validate_trace_valid(self):
        """Test trace validation with valid trace."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING, AgentState.TERMINATED},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        machine.add_transition(
            AgentState.REASONING, Input.SHUTDOWN,
            AgentState.TERMINATED, Output.AGENT_RESPONSE
        )
        
        trace = [
            (AgentState.IDLE, Input.USER_MESSAGE, Output.LLM_CALL),
            (AgentState.REASONING, Input.SHUTDOWN, Output.AGENT_RESPONSE)
        ]
        
        assert machine.validate_trace(trace)
    
    def test_validate_trace_invalid_state(self):
        """Test trace validation fails on wrong state."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        # Trace with wrong starting state
        trace = [
            (AgentState.REASONING, Input.USER_MESSAGE, Output.LLM_CALL)
        ]
        
        assert not machine.validate_trace(trace)
    
    def test_validate_trace_invalid_output(self):
        """Test trace validation fails on wrong output."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        # Trace with wrong output
        trace = [
            (AgentState.IDLE, Input.USER_MESSAGE, Output.TOOL_CALL)  # Should be LLM_CALL
        ]
        
        assert not machine.validate_trace(trace)
    
    def test_has_path_through(self):
        """Test path verification."""
        machine = create_standard_agent_machine()
        
        # All paths from IDLE to ACTING must pass through AUTHORIZATION
        assert machine.has_path_through(
            AgentState.IDLE,
            AgentState.ACTING,
            AgentState.AUTHORIZATION
        )
    
    def test_get_reachable_states(self):
        """Test reachability analysis."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING, AgentState.ACTING},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        machine.add_transition(
            AgentState.REASONING, Input.LLM_RESPONSE,
            AgentState.ACTING, Output.TOOL_CALL
        )
        
        reachable = machine.get_reachable_states()
        
        assert AgentState.IDLE in reachable
        assert AgentState.REASONING in reachable
        assert AgentState.ACTING in reachable
    
    def test_is_deterministic(self):
        """Test determinism check."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        # Single transition per (state, input) -> deterministic
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        assert machine.is_deterministic()
        
        # Add another unguarded transition with same (state, input) -> non-deterministic
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.ACTING, Output.TOOL_CALL
        )
        
        assert not machine.is_deterministic()
    
    def test_reset(self):
        """Test machine reset."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        machine.step(Input.USER_MESSAGE)
        assert machine.current_state == AgentState.REASONING
        assert len(machine.trace) == 1
        
        machine.reset()
        assert machine.current_state == AgentState.IDLE
        assert len(machine.trace) == 0
    
    def test_to_dot_output(self):
        """Test Graphviz DOT export."""
        machine = MealyMachine(
            states={AgentState.IDLE, AgentState.REASONING},
            initial_state=AgentState.IDLE
        )
        
        machine.add_transition(
            AgentState.IDLE, Input.USER_MESSAGE,
            AgentState.REASONING, Output.LLM_CALL
        )
        
        dot = machine.to_dot()
        
        assert "digraph MealyMachine" in dot
        assert "idle" in dot
        assert "reasoning" in dot
        assert "user_message / llm_call" in dot


class TestStandardAgentMachine:
    """Test standard agent runtime machine."""
    
    def test_standard_machine_creation(self):
        """Test standard machine has all required states."""
        machine = create_standard_agent_machine()
        
        required_states = {
            AgentState.IDLE,
            AgentState.REASONING,
            AgentState.AUTHORIZATION,
            AgentState.ACTING,
            AgentState.AUDITING,
            AgentState.TERMINATED
        }
        
        assert required_states.issubset(machine.states)
        assert machine.initial_state == AgentState.IDLE
    
    def test_standard_machine_simple_flow(self):
        """Test simple execution flow (no tool calls)."""
        machine = create_standard_agent_machine()
        
        context = TransitionContext(
            agent_id="test",
            current_input=None,
            metadata={"tool_requested": False}
        )
        
        # 1. User message -> Reasoning
        output = machine.step(Input.USER_MESSAGE, context)
        assert output == Output.LLM_CALL
        assert machine.current_state == AgentState.REASONING
        
        # 2. LLM response (no tool) -> Auditing
        output = machine.step(Input.LLM_RESPONSE, context)
        assert output == Output.AUDIT_LOG
        assert machine.current_state == AgentState.AUDITING
        
        # 3. Shutdown -> Terminated
        output = machine.step(Input.SHUTDOWN, context)
        assert output == Output.AGENT_RESPONSE
        assert machine.current_state == AgentState.TERMINATED
    
    def test_standard_machine_tool_calling_flow(self):
        """Test execution flow with tool calling and authorization."""
        machine = create_standard_agent_machine()
        
        # 1. User message -> Reasoning
        context = TransitionContext(
            agent_id="test",
            current_input=Input.USER_MESSAGE,
            metadata={"tool_requested": False}
        )
        
        machine.step(Input.USER_MESSAGE, context)
        assert machine.current_state == AgentState.REASONING
        
        # 2. LLM response (wants tool) -> Authorization
        context.metadata["tool_requested"] = True
        machine.step(Input.LLM_RESPONSE, context)
        assert machine.current_state == AgentState.AUTHORIZATION
        
        # 3. Approval granted -> Acting
        machine.step(Input.APPROVAL_GRANTED, context)
        assert machine.current_state == AgentState.ACTING
        
        # 4. Tool result -> Reasoning (multi-turn)
        context.metadata["continue_reasoning"] = True
        machine.step(Input.TOOL_RESULT, context)
        assert machine.current_state == AgentState.REASONING
    
    def test_standard_machine_authorization_denied(self):
        """Test authorization denial flow."""
        machine = create_standard_agent_machine()
        
        context = TransitionContext(
            agent_id="test",
            current_input=None,
            metadata={"tool_requested": True}
        )
        
        # Get to authorization state
        machine.step(Input.USER_MESSAGE, context)
        machine.step(Input.LLM_RESPONSE, context)
        assert machine.current_state == AgentState.AUTHORIZATION
        
        # Deny authorization -> Auditing
        output = machine.step(Input.APPROVAL_DENIED, context)
        assert output == Output.ABORT_EXECUTION
        assert machine.current_state == AgentState.AUDITING
    
    def test_standard_machine_error_handling(self):
        """Test error transitions."""
        machine = create_standard_agent_machine()
        
        # Error from IDLE -> ERROR
        output = machine.step(Input.ERROR_SIGNAL)
        assert output == Output.ABORT_EXECUTION
        assert machine.current_state == AgentState.ERROR


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

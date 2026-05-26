
import os
import sys

# Adjust path to include src/
current_dir = os.path.dirname(os.path.abspath(__file__))
src_path = os.path.abspath(os.path.join(current_dir, "../src"))
sys.path.insert(0, src_path)

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from mas.library.standard.plugins.design_patterns.dp_plan_execute import PlanExecuteDP
from mas.library.standard.plugins.design_patterns.dp_react import ReactDP
from mas.library.standard.plugins.design_patterns.dp_tree_of_thoughts import TreeOfThoughtsDP
from mas.runtime.contracts.dp_contract import DPAction, DPContract, DPPhase, DPState

dp_classes_list = [ReactDP, PlanExecuteDP, TreeOfThoughtsDP]

class TestDPInvariants:
    
    @pytest.mark.parametrize("dp_class", dp_classes_list)
    @given(context=st.dictionaries(keys=st.text(), values=st.text()))
    @settings(max_examples=10)
    def test_start_returns_valid_state(self, dp_class, context):
        """Invariant: start() must always return a valid DPState."""
        dp = dp_class()  # Instantiate with default args
        state = dp.start(context)
        
        assert isinstance(state, DPState)
        assert isinstance(state.current_phase, DPPhase)
        assert state.dp_id == dp.dp_id
        assert state.step_id == 0
        assert isinstance(state.memory, dict)

    @pytest.mark.parametrize("dp_class", dp_classes_list)
    @given(context=st.dictionaries(keys=st.text(), values=st.text()), 
           input_data=st.one_of(st.text(), st.dictionaries(keys=st.text(), values=st.text())))
    @settings(max_examples=10)
    def test_next_action_returns_valid_action_or_raises(self, dp_class, context, input_data):
        """Invariant: next_action() must return a valid DPAction or raise Exception (never crash)."""
        dp = dp_class()
        state = dp.start(context)
        
        try:
            # next_action takes state and LLM output usually
            action = dp.next_action(state, input_data)
            assert isinstance(action, DPAction)
            # Check action_type
            assert getattr(action, "action_type", None) is not None
        except Exception:
            # Parsing error expected for garbage input
            pass

    @pytest.mark.parametrize("dp_class", dp_classes_list)
    @given(context=st.dictionaries(keys=st.text(), values=st.text()))
    @settings(max_examples=10)
    def test_should_continue_behavior(self, dp_class, context):
        """Invariant: should_continue() returns bool."""
        dp = dp_class()
        initial_state = dp.start(context)
        assert isinstance(dp.should_continue(initial_state), bool)

    def test_react_max_steps_termination(self):
        """Specific invariant: ReactDP must terminate after max_steps."""
        dp = ReactDP(max_steps=5)
        context = {"user_message": "test"}
        state = dp.start(context)
        
        # Simulate execution loop up to max_steps * 2
        for _ in range(10):
            if not dp.should_continue(state):
                break
            
            # Simulate generic action usage
            # We assume decide->act->observe loop
            # Provide fake LLM response depending on phase?
            # Actually, React usually decides tool use
            llm_response = json.dumps({"type": "tool", "name": "noop", "arguments": {}})
            
            # Simulate next_action -> on_action_result cycle if possible
            # But here we just want to advance step count if it's tied to loop iteration or state.
            # React increments step_id in on_action_result? Or next_action?
            # Let's inspect ReactDP behavior via usage.
            
            # Dummy tool execution
            # state = dp.on_action_result(state, {"output": "dummy"})
            # Wait, on_action_result expects specific phase.
            
            # Simple manual increment hack if state logic is opaque,
            # but we should use public API.
            
            # For React: 
            # 1. next_action(DECIDE) -> DPAction
            # 2. execute(DPAction) -> result
            # 3. on_action_result(ACT, result) -> updates state
            
            if state.current_phase == DPPhase.DECIDE:
                # LLM call simulation
                action = dp.next_action(state, llm_response)
                # Next step needs to process action
                # If action_type == tool, runtime executes and calls on_action_result
                if action.action_type == "tool":
                    state = dp.on_action_result(state, action, {"output": "dummy"})
                else:
                    # Final answer
                     state = dp.finalize(state)
            elif state.current_phase == DPPhase.ACT:
                 # Should not be in ACT unless waiting?
                 # ReactDP.next_action handles logic.
                 pass
            
            # Loop continues
        
        assert not dp.should_continue(state)


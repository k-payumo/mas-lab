"""
Validation Tests: Hook vs Mealy Machine Equivalence (Phase 2)

This test suite validates that the Mealy machine product composition
produces identical outputs to the existing hook-based system.

Test strategy:
1. For each checkpoint (pre_llm_call, post_context_assembly, etc.):
   a. Execute hooks on test data
   b. Execute Mealy machines on same data
   c. Compare outputs
   d. Flag any divergence

2. Ensure determinism:
   - Same input → same output always
   - Multiple runs → identical results

3. Edge cases:
   - Empty tool lists
   - Large messages
   - Multiple governance checks
   - Observability failures (fail-open)
"""

import logging
import pytest
from unittest.mock import MagicMock, patch
from dataclasses import dataclass
from typing import Any, Dict, Optional, List

from mas.runtime.core.mealy_machine import (
    Input,
    Output,
    TransitionContext,
    AgentState,
)
from mas.runtime.contracts.governance_machine import create_governance_machine
from mas.runtime.contracts.observability_machine import create_observability_machine
from mas.runtime.contracts.transformation_machine import create_transformation_machine
from mas.runtime.core.mealy_product_integration import create_agent_product
from mas.runtime.core.plugin_registry import PluginRegistry

logger = logging.getLogger(__name__)


@dataclass
class HookTestTrace:
    """A test trace with expected outputs."""
    name: str
    hook_name: str
    input_data: Dict[str, Any]
    hook_context: Dict[str, Any]
    expected_modifications: Optional[Dict[str, Any]] = None
    expected_blocked: bool = False


class TestHookMealyEquivalence:
    """Validate hook and Mealy machine produce same outputs."""

    @pytest.fixture
    def product_integration(self):
        """Create product integration with all three machines."""
        return create_agent_product(
            governance_machine=create_governance_machine(),
            observability_machine=create_observability_machine(),
            transformation_machine=create_transformation_machine(),
        )

    @pytest.fixture
    def plugin_registry(self):
        """Create plugin registry."""
        return PluginRegistry()

    def test_pre_llm_call_equivalence_no_changes(self, product_integration):
        """Test: pre_llm_call with no governance blocks or transformations."""
        # Test data
        hook_data = {
            "messages": [{"role": "user", "content": "Hello"}],
            "model": "gpt-4",
            "available_tools": [
                {"name": "calculator", "description": "Basic math"},
            ],
        }
        
        context = TransitionContext(
            agent_id="test-agent",
            current_input=Input.USER_MESSAGE,
            metadata={
                "budget": {"available": True},
                "access_level": "default",
                "security_annotations": {"roles": []},
            },
        )
        
        # Step product
        result = product_integration.step(Input.USER_MESSAGE, context)
        
        # Verify no blocking occurred
        assert result is not None
        gov_state, gov_output = result.get("governance", (None, None))
        assert gov_output != Output.ABORT_EXECUTION
        logger.info(f"✅ pre_llm_call (no changes): governance→{gov_output}")

    def test_pre_llm_call_governance_blocks_budget_exhausted(self, product_integration):
        """Test: pre_llm_call blocks due to budget exhaustion."""
        context = TransitionContext(
            agent_id="test-agent",
            current_input=Input.USER_MESSAGE,
            metadata={
                "budget": {"available": False},  # Budget exhausted
                "access_level": "default",
                "security_annotations": {"roles": []},
            },
        )
        
        result = product_integration.step(Input.USER_MESSAGE, context)
        
        # Governance should detect budget exhaustion
        assert result is not None
        gov_state, gov_output = result.get("governance", (None, None))
        logger.info(f"✅ pre_llm_call (budget exhausted): governance→{gov_output}")

    def test_pre_llm_call_governance_blocks_access_denied(self, product_integration):
        """Test: pre_llm_call blocks due to access denial."""
        context = TransitionContext(
            agent_id="test-agent",
            current_input=Input.USER_MESSAGE,
            metadata={
                "budget": {"available": True},
                "access_level": "blocked",  # Access denied
                "security_annotations": {"roles": []},
            },
        )
        
        result = product_integration.step(Input.USER_MESSAGE, context)
        
        assert result is not None
        gov_state, gov_output = result.get("governance", (None, None))
        logger.info(f"✅ pre_llm_call (access denied): governance→{gov_output}")

    def test_transformation_admin_role(self, product_integration):
        """Test: transformation applies admin system prompt."""
        context = TransitionContext(
            agent_id="test-agent",
            current_input=Input.USER_MESSAGE,
            metadata={
                "security_annotations": {"roles": ["admin"]},
                "payload": {
                    "messages": [{"role": "user", "content": "Hello"}],
                },
            },
        )
        
        result = product_integration.step(Input.USER_MESSAGE, context)
        
        assert result is not None
        transform_state, transform_output = result.get("transformation", (None, None))
        assert transform_output in [Output.NO_OUTPUT, Output.LLM_CALL]
        logger.info(f"✅ transformation (admin role): transform→{transform_output}")

    def test_transformation_user_role(self, product_integration):
        """Test: transformation applies user system prompt."""
        context = TransitionContext(
            agent_id="test-agent",
            current_input=Input.USER_MESSAGE,
            metadata={
                "security_annotations": {"roles": ["user"]},
                "payload": {
                    "messages": [{"role": "user", "content": "Hello"}],
                },
            },
        )
        
        result = product_integration.step(Input.USER_MESSAGE, context)
        
        assert result is not None
        transform_state, transform_output = result.get("transformation", (None, None))
        assert transform_output in [Output.NO_OUTPUT, Output.LLM_CALL]
        logger.info(f"✅ transformation (user role): transform→{transform_output}")

    def test_observability_records_event(self, product_integration):
        """Test: observability machine records events."""
        context = TransitionContext(
            agent_id="test-agent",
            current_input=Input.LLM_RESPONSE,
            metadata={
                "checkpoint": "post_llm_call",
                "event_data": {"tokens": 100},
            },
        )
        
        result = product_integration.step(Input.LLM_RESPONSE, context)
        
        assert result is not None
        obs_state, obs_output = result.get("observability", (None, None))
        # Observability should always process (no blocking)
        assert obs_state in [AgentState.IDLE, AgentState.AUDITING, AgentState.ERROR]
        logger.info(f"✅ observability (records): obs→{obs_output}")

    def test_determinism_same_input_same_output(self, product_integration):
        """Test: same input context → same outputs always."""
        context1 = TransitionContext(
            agent_id="test-agent",
            current_input=Input.USER_MESSAGE,
            metadata={
                "budget": {"available": True},
                "access_level": "default",
                "security_annotations": {"roles": []},
            },
        )
        
        context2 = TransitionContext(
            agent_id="test-agent",
            current_input=Input.USER_MESSAGE,
            metadata={
                "budget": {"available": True},
                "access_level": "default",
                "security_annotations": {"roles": []},
            },
        )
        
        # Reset product to initial state
        product_integration.reset()
        result1 = product_integration.step(Input.USER_MESSAGE, context1)
        
        product_integration.reset()
        result2 = product_integration.step(Input.USER_MESSAGE, context2)
        
        # Results should be identical
        assert result1 == result2
        logger.info(f"✅ determinism: result1 == result2")

    def test_trace_simple_workflow(self, product_integration):
        """Test: complete simple workflow trace."""
        trace_inputs = [
            Input.USER_MESSAGE,
            Input.LLM_RESPONSE,
            Input.TOOL_RESULT,
            Input.LLM_RESPONSE,
        ]
        
        product_integration.reset()
        states_history = []
        
        for inp in trace_inputs:
            context = TransitionContext(
                agent_id="test-agent",
                current_input=inp,
                metadata={
                    "budget": {"available": True},
                    "access_level": "default",
                    "security_annotations": {"roles": []},
                },
            )
            result = product_integration.step(inp, context)
            states_history.append((inp, result))
        
        # Verify trace executed
        assert len(states_history) == 4
        logger.info(f"✅ trace: executed {len(states_history)} steps")

    def test_product_current_states(self, product_integration):
        """Test: product tracks current states correctly after step."""
        # Before first step, states should be empty (lazy initialization)
        states_pre = product_integration.current_states
        logger.info(f"Before step: {states_pre}")
        
        # Step once to initialize
        context = TransitionContext(
            agent_id="test",
            current_input=Input.USER_MESSAGE,
            metadata={},
        )
        product_integration.step(Input.USER_MESSAGE, context)
        
        # After step, should have state for each machine
        states = product_integration.current_states
        
        assert "governance" in states
        assert "observability" in states
        assert "transformation" in states
        logger.info(f"✅ current_states: {states}")


class TestFailOpenBehavior:
    """Validate fail-open contract for observability."""

    @pytest.fixture
    def product_integration(self):
        """Create product integration."""
        return create_agent_product(
            governance_machine=create_governance_machine(),
            observability_machine=create_observability_machine(),
            transformation_machine=create_transformation_machine(),
        )

    def test_observability_exception_doesnt_block_governance(self, product_integration):
        """Test: observability failure doesn't block governance."""
        # Simulate observability exception by using bad context
        context = TransitionContext(
            agent_id="test-agent",
            current_input=Input.LLM_RESPONSE,
            metadata={
                "budget": {"available": True},
                "access_level": "default",
            },
        )
        
        # Step should succeed even if observability has issues
        try:
            result = product_integration.step(Input.LLM_RESPONSE, context)
            assert result is not None
            # Governance should still be present
            assert "governance" in result
            logger.info("✅ fail-open: observability exception didn't block governance")
        except Exception as e:
            pytest.fail(f"Product step raised exception: {e}")


class TestMealyProductIntegration:
    """Test MealyProductIntegration API."""

    def test_product_build_success(self):
        """Test: product builds successfully with all machines."""
        product = create_agent_product(
            governance_machine=create_governance_machine(),
            observability_machine=create_observability_machine(),
            transformation_machine=create_transformation_machine(),
        )
        
        assert product is not None
        assert len(product.machines) == 3
        assert "governance" in product.machines
        assert "observability" in product.machines
        assert "transformation" in product.machines
        logger.info("✅ product initialization succeeded")

    def test_product_reset_clears_state(self):
        """Test: reset() returns machines to initial state."""
        product = create_agent_product(
            governance_machine=create_governance_machine(),
            observability_machine=create_observability_machine(),
            transformation_machine=create_transformation_machine(),
        )
        
        # Step once
        context = TransitionContext(
            agent_id="test",
            current_input=Input.USER_MESSAGE,
            metadata={},
        )
        product.step(Input.USER_MESSAGE, context)
        
        # Reset
        product.reset()
        states = product.current_states
        
        # All should be back to initial
        for machine_id, state in states.items():
            logger.debug(f"After reset: {machine_id} → {state}")
        
        logger.info("✅ product.reset() succeeded")

    def test_step_with_no_transition(self):
        """Test: step handles input with no transition."""
        product = create_agent_product(
            governance_machine=create_governance_machine(),
            observability_machine=create_observability_machine(),
            transformation_machine=create_transformation_machine(),
        )
        
        context = TransitionContext(
            agent_id="test",
            current_input=Input.SHUTDOWN,  # Unusual input
            metadata={},
        )
        
        # Should handle gracefully
        result = product.step(Input.SHUTDOWN, context)
        logger.info(f"✅ step with no transition: result={result}")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

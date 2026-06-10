"""test_cardinality_enforcement.py — Test Cardinality Constraints

This module tests that the product composition enforces cardinality constraints:
- Single instance: dp, coordination, transport, session, context, model, memory, tool
- Multiple instances: governance, observability

Run: python runtime/tests/test_cardinality_enforcement.py
"""

import pytest
from mas.runtime.core.mealy_product_integration import create_agent_product
from mas.runtime.contracts.observability_machine import create_observability_machine
from mas.runtime.contracts.dp_machine import create_dp_machine
from mas.runtime.contracts.coordination_machine import create_coordination_machine
from mas.runtime.contracts.tool_machine import create_tool_machine


def test_single_instance_valid():
    """Test that single-instance dimensions accept exactly one instance."""
    machines = {
        "observability": create_observability_machine(),
        "dp": create_dp_machine(pattern="ReAct"),
        "tool": create_tool_machine(),
    }
    
    # Should succeed (all single-instance)
    product = create_agent_product(machines=machines)
    assert len(product.machines) == 3
    print("✓ Single-instance dimensions accepted (dp, tool)")


def test_single_instance_violation_dp():
    """Test that multiple DP machines are rejected."""
    machines = {
        "observability": create_observability_machine(),
        "dp": create_dp_machine(pattern="ReAct"),
        "dp_backup": create_dp_machine(pattern="CoT"),  # Violation!
    }
    
    try:
        product = create_agent_product(machines=machines)
        assert False, "Should have raised ValueError for duplicate dp"
    except ValueError as e:
        assert "dp" in str(e).lower()
        assert "cardinality" in str(e).lower()
        print(f"✓ DP cardinality violation detected: {e}")


def test_single_instance_violation_coordination():
    """Test that multiple coordination machines are rejected."""
    machines = {
        "observability": create_observability_machine(),
        "coordination": create_coordination_machine(topology="supervised"),
        "coordination_secondary": create_coordination_machine(topology="sequential"),
    }
    
    try:
        product = create_agent_product(machines=machines)
        assert False, "Should have raised ValueError for duplicate coordination"
    except ValueError as e:
        assert "coordination" in str(e).lower()
        print(f"✓ Coordination cardinality violation detected: {e}")


def test_multiple_instance_observability():
    """Test that multiple observability machines are allowed."""
    machines = {
        "observability": create_observability_machine(),
        "observability_metrics": create_observability_machine(),
        "observability_traces": create_observability_machine(),
    }
    
    # Should succeed (observability allows multiple instances)
    product = create_agent_product(machines=machines)
    assert len(product.machines) == 3
    print("✓ Multiple observability instances accepted (3 channels)")


def test_multiple_instance_governance():
    """Test that multiple governance machines are allowed (when available)."""
    # Note: Governance is a proprietary extension, not available in OSS
    # This test documents the expected behavior
    
    machines = {
        "observability": create_observability_machine(),
        # Governance layers would go here when proprietary extensions are available:
        # "governance_auth": create_governance_machine(layer="auth"),
        # "governance_audit": create_governance_machine(layer="audit"),
    }
    
    product = create_agent_product(machines=machines)
    assert len(product.machines) >= 1
    print("✓ Governance multi-instance test skipped (proprietary extension not available)")


def test_mixed_single_and_multiple():
    """Test that single and multiple-instance dimensions can coexist."""
    machines = {
        # Multiple-instance
        "observability": create_observability_machine(),
        "observability_metrics": create_observability_machine(),
        # Single-instance
        "dp": create_dp_machine(pattern="ReAct"),
        "tool": create_tool_machine(),
    }
    
    product = create_agent_product(machines=machines)
    assert len(product.machines) == 4
    print("✓ Mixed single/multiple instances accepted")


def test_required_dimension_missing():
    """Test that missing required dimensions are detected."""
    machines = {
        "dp": create_dp_machine(pattern="ReAct"),
        "tool": create_tool_machine(),
        # observability missing!
    }
    
    try:
        product = create_agent_product(machines=machines, required={"observability"})
        assert False, "Should have raised ValueError for missing observability"
    except ValueError as e:
        assert "observability" in str(e).lower()
        assert "required" in str(e).lower()
        print(f"✓ Required dimension check detected missing observability: {e}")


def test_required_dimension_multi_instance():
    """Test that required check works with multi-instance dimensions."""
    machines = {
        "observability_events": create_observability_machine(),  # Suffixed name
        "dp": create_dp_machine(pattern="ReAct"),
    }
    
    # Should succeed: observability_events counts as observability
    product = create_agent_product(machines=machines, required={"observability"})
    assert "observability_events" in product.machines
    print("✓ Required check works with suffixed multi-instance names")


if __name__ == "__main__":
    print("=" * 80)
    print("Testing Cardinality Enforcement")
    print("=" * 80)
    print()
    
    test_single_instance_valid()
    test_single_instance_violation_dp()
    test_single_instance_violation_coordination()
    test_multiple_instance_observability()
    test_multiple_instance_governance()
    test_mixed_single_and_multiple()
    test_required_dimension_missing()
    test_required_dimension_multi_instance()
    
    print()
    print("=" * 80)
    print("All cardinality tests passed! ✓")
    print("=" * 80)

"""test_machine_composition.py — Test Mealy Machine Product Compositions

This module demonstrates various compositions of the 10 Mealy machine dimensions.

Run: python runtime/tests/test_machine_composition.py
"""

from mas.runtime.core.mealy_machine import Input
from mas.runtime.core.mealy_product_integration import create_agent_product

# Import all machine factories
from mas.runtime.contracts.observability_machine import create_observability_machine
from mas.runtime.contracts.transformation_machine import create_transformation_machine
from mas.runtime.contracts.context_machine import create_context_machine
from mas.runtime.contracts.tool_machine import create_tool_machine
from mas.runtime.contracts.model_machine import create_model_machine
from mas.runtime.contracts.memory_machine import create_memory_machine
from mas.runtime.contracts.dp_machine import create_dp_machine
from mas.runtime.contracts.coordination_machine import create_coordination_machine
from mas.runtime.contracts.transport_machine import create_transport_machine
from mas.runtime.contracts.session_machine import create_session_machine


def test_minimal_composition():
    """Test minimal agent with only observability."""
    machines = {"observability": create_observability_machine()}
    product = create_agent_product(machines=machines, required={"observability"})
    assert "observability" in product.machines
    assert len(product.machines) == 1
    print("✓ Minimal composition (1 dimension)")


def test_standard_composition():
    """Test standard agent with 6 dimensions."""
    machines = {
        "observability": create_observability_machine(),
        "transformation": create_transformation_machine(),
        "context": create_context_machine(strategy="standard"),
        "tool": create_tool_machine(),
        "model": create_model_machine(streaming=False),
        "dp": create_dp_machine(pattern="ReAct"),
    }
    product = create_agent_product(machines=machines, required={"observability"})
    assert len(product.machines) == 6
    for mid in machines:
        assert mid in product.machines
    print("✓ Standard composition (6 dimensions)")


def test_full_composition():
    """Test full agent with all 9 dimensions (governance is proprietary)."""
    machines = {
        # Infrastructure
        "transport": create_transport_machine(protocol="http"),
        "session": create_session_machine(checkpointing=True),
        "observability": create_observability_machine(),
        # Capability
        "tool": create_tool_machine(),
        "model": create_model_machine(streaming=True),
        "memory": create_memory_machine(backend="vector"),
        "context": create_context_machine(strategy="rag-first"),
        # Orchestration
        "dp": create_dp_machine(pattern="ReAct"),
        "coordination": create_coordination_machine(topology="supervised"),
    }
    product = create_agent_product(machines=machines, required={"observability"})
    assert len(product.machines) == 9
    print("✓ Full composition (9 dimensions)")


def test_dp_patterns():
    """Test different DP patterns."""
    for pattern in ["ReAct", "CoT", "Accumulator", "PlanExecute"]:
        machines = {
            "observability": create_observability_machine(),
            "dp": create_dp_machine(pattern=pattern),
        }
        product = create_agent_product(machines=machines)
        assert "dp" in product.machines
    print("✓ DP machine patterns (ReAct, CoT, Accumulator, PlanExecute)")


def test_coordination_topologies():
    """Test different coordination topologies."""
    for topology in ["supervised", "sequential", "graph", "convergence"]:
        machines = {
            "observability": create_observability_machine(),
            "coordination": create_coordination_machine(topology=topology),
        }
        product = create_agent_product(machines=machines)
        assert "coordination" in product.machines
    print("✓ Coordination topologies (supervised, sequential, graph, convergence)")


def test_model_streaming():
    """Test model machine with streaming enabled/disabled."""
    for streaming in [True, False]:
        machines = {
            "observability": create_observability_machine(),
            "model": create_model_machine(streaming=streaming),
        }
        product = create_agent_product(machines=machines)
        assert "model" in product.machines
    print("✓ Model machine streaming (enabled/disabled)")


def test_memory_backends():
    """Test memory machine with different backends."""
    for backend in ["vector", "kg", "sql"]:
        machines = {
            "observability": create_observability_machine(),
            "memory": create_memory_machine(backend=backend),
        }
        product = create_agent_product(machines=machines)
        assert "memory" in product.machines
    print("✓ Memory backends (vector, kg, sql)")


def test_context_strategies():
    """Test context machine with different strategies."""
    for strategy in ["standard", "rag-first", "minimal"]:
        machines = {
            "observability": create_observability_machine(),
            "context": create_context_machine(strategy=strategy),
        }
        product = create_agent_product(machines=machines)
        assert "context" in product.machines
    print("✓ Context strategies (standard, rag-first, minimal)")


def test_backward_compatibility():
    """Test old 3-parameter API (deprecated but should work)."""
    product = create_agent_product(
        governance_machine=None,
        observability_machine=create_observability_machine(),
        transformation_machine=create_transformation_machine(),
    )
    assert len(product.machines) == 2
    assert "observability" in product.machines
    assert "transformation" in product.machines
    print("✓ Backward compatibility (old 3-parameter API)")


if __name__ == "__main__":
    print("=" * 80)
    print("Testing Mealy Machine Compositions")
    print("=" * 80)
    print()
    
    test_minimal_composition()
    test_standard_composition()
    test_full_composition()
    test_dp_patterns()
    test_coordination_topologies()
    test_model_streaming()
    test_memory_backends()
    test_context_strategies()
    test_backward_compatibility()
    
    print()
    print("=" * 80)
    print("All tests passed! ✓")
    print("=" * 80)

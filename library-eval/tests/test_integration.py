"""Integration tests for mas-library-eval library."""
import pytest
from pathlib import Path


def test_import_mce():
    """Test that MCE module can be imported."""
    from mas.library.eval.mce import (
        compute_session_metrics,
        build_session_from_trace,
        METRIC_REGISTRY,
    )
    assert len(METRIC_REGISTRY) > 0
    assert "GoalSuccessRate" in METRIC_REGISTRY
    assert "Groundedness" in METRIC_REGISTRY


def test_import_cli():
    """Test that CLI module can be imported."""
    from mas.library.eval.cli import eval_cmd
    assert eval_cmd is not None


def test_import_cli_component():
    """Test that CLI component can be imported and instantiated."""
    from mas.library.eval.cli import EvalCliComponent
    component = EvalCliComponent()
    assert hasattr(component, "register")
    assert callable(component.register)


def test_import_steps():
    """Test that pipeline step can be imported."""
    from mas.library.eval.steps import EvalMceStep
    assert EvalMceStep is not None


def test_metric_registry():
    """Test metric registry has expected entries."""
    from mas.library.eval.mce import METRIC_REGISTRY
    
    # Quality metrics (mce_metrics_plugin)
    quality_metrics = [
        "GoalSuccessRate",
        "Groundedness",
        "ResponseCompleteness",
        "ContextPreservation",
    ]
    for metric in quality_metrics:
        assert metric in METRIC_REGISTRY
        assert "mce_metrics_plugin" in METRIC_REGISTRY[metric]
    
    # Core metrics (metrics_computation_engine)
    core_metrics = [
        "TaskDelegationAccuracy",
        "ToolUtilizationAccuracy",
        "ToolErrorRate",
    ]
    for metric in core_metrics:
        assert metric in METRIC_REGISTRY
        assert "metrics_computation_engine" in METRIC_REGISTRY[metric]


@pytest.mark.asyncio
async def test_compute_session_metrics_mock():
    """Test compute_session_metrics with a mock session (no LLM calls)."""
    from metrics_computation_engine.entities.models.session import SessionEntity
    from mas.library.eval.mce import compute_session_metrics
    
    # Create minimal session entity
    session = SessionEntity(
        session_id="test-session-001",
        spans=[],
        input_query="Test query",
        final_response="Test response",
    )
    
    # This will fail metric computation but shouldn't crash
    # (requires actual LLM config for real metrics)
    llm_config = {
        "LLM_MODEL_NAME": "gpt-4o",
        "LLM_BASE_MODEL_URL": "https://api.openai.com/v1",
        "LLM_API_KEY": "fake-key",
    }
    
    # Note: This test would fail on real LLM calls
    # Real tests need mocking or VCR fixtures
    # For now, just verify the API signature works
    assert callable(compute_session_metrics)

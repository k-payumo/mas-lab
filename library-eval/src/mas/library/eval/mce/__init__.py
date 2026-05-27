"""MCE v1 runner — compute quality metrics on MAS traces using metrics-computation-engine.

This module provides the main API for computing MCE v1 metrics on MAS traces.
It builds a SessionEntity from OTEL spans and runs metrics from the
mce_metrics_plugin (GoalSuccessRate, Groundedness, ResponseCompleteness, etc.).

Usage::

    from mas.lab.eval.mce_v1 import compute_session_metrics, build_session_from_trace

    # Load trace into SessionEntity
    session = build_session_from_trace("path/to/events.jsonl")

    # Compute metrics
    results = await compute_session_metrics(
        session=session,
        metrics=["GoalSuccessRate", "Groundedness"],
        llm_config={
            "LLM_MODEL_NAME": "azure/gpt-4o",
            "LLM_BASE_MODEL_URL": "https://llm-proxy.prod.outshift.ai/v1",
            "LLM_API_KEY": os.environ["OPENAI_API_KEY"],
        },
    )

    # results is a list of MetricResult objects
    for result in results:
        print(f"{result.metric_name}: {result.value} ({result.reasoning})")
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from metrics_computation_engine.entities.models.session import SessionEntity
from metrics_computation_engine.models.requests import LLMJudgeConfig
from metrics_computation_engine.models.eval import MetricResult

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Metric registry — maps friendly names to MCE v1 metric classes
# ---------------------------------------------------------------------------

METRIC_REGISTRY: Dict[str, str] = {
    # Quality metrics (mce_metrics_plugin)
    "GoalSuccessRate": "mce_metrics_plugin.session.goal_success_rate:GoalSuccessRate",
    "Groundedness": "mce_metrics_plugin.session.groundedness:Groundedness",
    "ResponseCompleteness": "mce_metrics_plugin.session.response_completeness:ResponseCompleteness",
    "ContextPreservation": "mce_metrics_plugin.session.context_preservation:ContextPreservation",
    "IntentRecognitionAccuracy": "mce_metrics_plugin.session.intent_recognition_accuracy:IntentRecognitionAccuracy",
    "WorkflowCohesionIndex": "mce_metrics_plugin.session.workflow_cohesion_index:WorkflowCohesionIndex",
    "Consistency": "mce_metrics_plugin.session.consistency:Consistency",
    "InformationRetention": "mce_metrics_plugin.session.information_retention:InformationRetention",
    "WorkflowEfficiency": "mce_metrics_plugin.session.workflow_efficiency:WorkflowEfficiency",
    "ComponentConflictRate": "mce_metrics_plugin.session.component_conflict_rate:ComponentConflictRate",
    
    # Core metrics (metrics_computation_engine)
    "TaskDelegationAccuracy": "metrics_computation_engine.metrics.span.task_delegation_accuracy:TaskDelegationAccuracy",
    "ToolUtilizationAccuracy": "metrics_computation_engine.metrics.span.tool_utilization_accuracy:ToolUtilizationAccuracy",
    "ToolError": "metrics_computation_engine.metrics.span.tool_error:ToolError",
    "ToolErrorRate": "metrics_computation_engine.metrics.session.tool_error_rate:ToolErrorRate",
    "AgentToAgentInteractions": "metrics_computation_engine.metrics.session.agent_to_agent_interactions:AgentToAgentInteractions",
    "AgentToToolInteractions": "metrics_computation_engine.metrics.session.agent_to_tool_interactions:AgentToToolInteractions",
    "CyclesCount": "metrics_computation_engine.metrics.session.cycles:CyclesCount",
}


# ---------------------------------------------------------------------------
# Main API
# ---------------------------------------------------------------------------

async def compute_session_metrics(
    session: SessionEntity,
    metrics: List[str],
    llm_config: Dict[str, Any] | LLMJudgeConfig,
    *,
    include_reasoning: bool = True,
) -> List[MetricResult]:
    """Compute MCE v1 metrics on a SessionEntity.

    Args:
        session: SessionEntity built from OTEL spans
        metrics: List of metric names (e.g., ["GoalSuccessRate", "Groundedness"])
        llm_config: LLM configuration dict or LLMJudgeConfig object
        include_reasoning: Include LLM reasoning in results (default: True)

    Returns:
        List of MetricResult objects with value, reasoning, and metadata

    Raises:
        ValueError: If metric name is not in registry
        RuntimeError: If metric computation fails
    """
    if isinstance(llm_config, dict):
        llm_config = LLMJudgeConfig(**llm_config)

    results: List[MetricResult] = []

    for metric_name in metrics:
        metric_cls = _import_metric(metric_name)
        if metric_cls is None:
            logger.error(f"Unknown metric: {metric_name}")
            continue

        try:
            metric = metric_cls()
            
            # Initialize metric with LLM model
            if hasattr(metric, "create_model"):
                model = metric.create_model(llm_config)
                metric.init_with_model(model)

            # Compute metric
            result = await metric.compute(session)
            results.append(result)

        except Exception as exc:
            logger.error(f"Metric {metric_name} failed: {exc}", exc_info=True)
            # Create error result
            from metrics_computation_engine.models.eval import MetricResult
            error_result = MetricResult(
                metric_name=metric_name,
                value=None,
                aggregation_level="session",
                category="error",
                app_name=getattr(session, "app_name", "unknown"),
                description=f"Computation failed: {exc}",
                unit="",
                reasoning="",
                span_id="",
                session_id=[session.session_id],
                source="native",
                entities_involved=[],
                edges_involved=[],
                success=False,
                metadata={},
                error_message=str(exc),
            )
            results.append(error_result)

    return results


def build_session_from_trace(
    trace_path: str | Path,
    *,
    session_id_filter: Optional[str] = None,
) -> SessionEntity:
    """Build a SessionEntity from an OTEL jsonl trace file.

    Args:
        trace_path: Path to events.jsonl trace file
        session_id_filter: Optional session ID to filter for

    Returns:
        SessionEntity ready for metric computation

    Raises:
        FileNotFoundError: If trace file doesn't exist
        ValueError: If trace is invalid or empty
    """
    from metrics_computation_engine.entities.core.trace_processor import (
        TraceProcessor,
        create_pseudo_grouped_sessions_from_file,
    )
    import json

    trace_path = Path(trace_path)
    if not trace_path.exists():
        raise FileNotFoundError(f"Trace file not found: {trace_path}")

    # Load raw traces
    raw_traces: List[Dict] = []
    with trace_path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    raw_traces.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    if not raw_traces:
        raise ValueError(f"No valid traces found in {trace_path}")

    # Create grouped sessions (matching API response format)
    grouped_sessions = create_pseudo_grouped_sessions_from_file(raw_traces)

    # Process into SessionSet
    processor = TraceProcessor()
    session_set = processor.process_grouped_sessions(
        grouped_sessions,
        session_id_filter=session_id_filter,
    )

    if not session_set.sessions:
        raise ValueError(f"No sessions found in trace {trace_path}")

    # Return first session (or filtered session)
    return session_set.sessions[0]


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _import_metric(name: str):
    """Import and return the MCE v1 metric class for *name*."""
    import importlib

    spec = METRIC_REGISTRY.get(name)
    if not spec:
        logger.warning(f"Unknown metric: {name}. Known: {list(METRIC_REGISTRY.keys())}")
        return None

    module_path, cls_name = spec.rsplit(":", 1)
    try:
        mod = importlib.import_module(module_path)
        return getattr(mod, cls_name)
    except Exception as exc:
        logger.error(f"Import error for metric {name} ({spec}): {exc}")
        return None

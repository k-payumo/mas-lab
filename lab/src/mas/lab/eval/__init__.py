"""mas.lab.eval — output quality evaluators.

Public API::

    from mas.lab.eval import evaluate_run, list_metrics, get_provider

    scores = evaluate_run(kg_path, ["goal_success_rate", "groundedness"])

Provider selection: ``"auto"`` (default) tries MCE v2 then falls back to v1.
"""
from mas.lab.eval.evaluator import (
    EvalProvider,
    MetricScore,
    evaluate_run,
    get_provider,
    list_metrics,
)

__all__ = [
    "EvalProvider",
    "MetricScore",
    "evaluate_run",
    "get_provider",
    "list_metrics",
]

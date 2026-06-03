"""Generic evaluation module — provider-agnostic metric computation.

Entry point for computing quality metrics from a knowledge graph.
Dispatches to the best available backend (``mce`` → ``mce_oss`` fallback).

Usage::

    from mas.lab.eval.evaluator import evaluate_run

    scores = evaluate_run(
        kg_path=Path("output/baseline/item1/r1/kg.json"),
        metrics=["GoalSuccessRate", "Groundedness"],
    )
    # {"GoalSuccessRate": {"value": 0.85, "reasoning": "...", "error": None}}

Provider selection::

    evaluate_run(kg_path, metrics, provider="auto")      # default
    evaluate_run(kg_path, metrics, provider="mce")       # mce meta-package
    evaluate_run(kg_path, metrics, provider="mce_oss")   # metrics_computation_engine (OSS)
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List, Optional, TypedDict

logger = logging.getLogger(__name__)


class MetricScore(TypedDict):
    value: Optional[float]
    reasoning: str
    error: Optional[str]


class EvalProvider(ABC):
    """Abstract evaluation provider — computes metrics from a KG."""

    name: str = ""
    """Provider identifier (e.g. 'mce', 'mce_oss')."""

    @abstractmethod
    def compute(
        self,
        kg_path: Path,
        metric_names: List[str],
        *,
        response_agent_id: Optional[str] = None,
    ) -> Dict[str, MetricScore]:
        """Compute metrics for a single run from its knowledge graph.

        Returns metric_id → {value, reasoning, error}.
        """

    @abstractmethod
    def available_metrics(self) -> List[str]:
        """Return the list of metric IDs this provider supports."""


# ---------------------------------------------------------------------------
# Provider registry
# ---------------------------------------------------------------------------

_PROVIDER_ORDER = ["mce", "mce_oss"]
# Note: "locomo" is not in auto-discovery — it requires explicit provider="locomo"
# since it reads a different data format (locomo_qa_gt.json vs KG metrics).

# Runtime registry — populated by register_provider().  Lab pipeline steps load
# domain-specific providers from lab-local files and register them here so that
# get_provider(name) works for the lifetime of the process without modifying
# the core evaluator module.
_RUNTIME_PROVIDERS: Dict[str, EvalProvider] = {}


def register_provider(name: str, provider: EvalProvider) -> None:
    """Register a provider instance with the MCE wrapper at runtime.

    Called by pipeline steps that load lab-local provider implementations
    (e.g. ``eval_trip_planner_gt`` loading from ``eval/trip_planner_gt.py``).
    After registration, ``get_provider(name)`` returns this instance for the
    lifetime of the process.

    Args:
        name:     Provider identifier, e.g. ``"trip_planner_gt"``.
        provider: Fully-initialised EvalProvider instance.
    """
    _RUNTIME_PROVIDERS[name] = provider


def get_provider(name: str = "auto") -> EvalProvider:
    """Instantiate an evaluation provider by name.

    Args:
        name: ``"auto"`` (try mce then mce_oss), ``"mce"``, or ``"mce_oss"``.

    Raises:
        RuntimeError: If no provider is available.
    """
    if name == "auto":
        for candidate in _PROVIDER_ORDER:
            try:
                return _make_provider(candidate)
            except ImportError:
                logger.debug("Provider %r not available, trying next", candidate)
                continue
        raise RuntimeError(
            "No evaluation provider available. "
            "Install mce (meta-package) or metrics_computation_engine (OSS)."
        )
    return _make_provider(name)


def _make_provider(name: str) -> EvalProvider:
    """Import and instantiate a provider.  Raises ImportError if deps missing."""
    if name in _RUNTIME_PROVIDERS:
        return _RUNTIME_PROVIDERS[name]
    if name == "mce":
        from mas.lab.eval.providers.mce import MCEProvider
        return MCEProvider()
    elif name == "mce_oss":
        from mas.lab.eval.providers.mce_oss import MCEOSSProvider
        return MCEOSSProvider()
    # Legacy alias
    elif name == "mce_v1":
        from mas.lab.eval.providers.mce import MCEProvider
        return MCEProvider()
    elif name == "locomo":
        from mas.lab.eval.providers.locomo import LoCoMoProvider
        return LoCoMoProvider()
    elif name == "adversarial":
        from mas.lab.eval.providers.adversarial import AdversarialProvider
        return AdversarialProvider()
    else:
        raise ValueError(f"Unknown eval provider: {name!r}")


# ---------------------------------------------------------------------------
# Convenience API
# ---------------------------------------------------------------------------

def evaluate_run(
    kg_path: Path,
    metrics: List[str],
    *,
    provider: str = "auto",
    response_agent_id: Optional[str] = None,
) -> Dict[str, MetricScore]:
    """Compute metrics for a single run from its knowledge graph.

    This is the main entry point. Selects the best available provider
    and delegates computation.

    Args:
        kg_path: Path to kg.json (output of normalize_events step).
        metrics: List of metric IDs to compute.
        provider: ``"auto"``, ``"mce"``, or ``"mce_oss"``.
        response_agent_id: Override root agent detection.

    Returns:
        Dict mapping metric_id → {value, reasoning, error}.
    """
    p = get_provider(provider)
    logger.info("evaluate_run: provider=%s, kg=%s, metrics=%s", p.name, kg_path, metrics)
    return p.compute(kg_path, metrics, response_agent_id=response_agent_id)


def list_metrics(provider: str = "auto") -> List[str]:
    """Return available metric IDs from the selected provider."""
    return get_provider(provider).available_metrics()

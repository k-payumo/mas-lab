"""MCE v1 evaluation provider — legacy subset.

Provides a curated subset of metrics from the ``mce`` package, using the
same underlying engine as MCE v2 but with a hand-picked metric list and
direct per-metric computation via :class:`KGContextExtractor`.

This provider is the default public provider for OSS tutorials and examples.

.. note::

    ``mce_v1`` uses the ``mce`` package and computes metrics individually
    without dependency resolution.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from mas.lab.eval.evaluator import EvalProvider, MetricScore

logger = logging.getLogger(__name__)


class MCEv1Provider(EvalProvider):
    """Legacy provider — curated metric subset, direct computation.

    Uses ``KGContextExtractor`` to read kg.json and then computes
    MCE LLM-as-judge metrics against the extracted context.
    """

    name = "mce_v1"

    def __init__(self) -> None:
        from mce.engine.llm import LLMService  # noqa: F401

    def compute(
        self,
        kg_path: Path,
        metric_names: List[str],
        *,
        response_agent_id: Optional[str] = None,
    ) -> Dict[str, MetricScore]:
        from mas.lab.eval.mce.runner import (
            compute_session_metrics,
            install_openai_llm_service,
        )

        install_openai_llm_service()
        return compute_session_metrics(
            trace_path=kg_path,
            metric_names=metric_names,
            response_agent_id=response_agent_id,
            from_kg=True,
        )

    def available_metrics(self) -> List[str]:
        from mas.lab.eval.mce.runner import ALL_SESSION_METRICS
        return list(ALL_SESSION_METRICS)

"""MCE OSS evaluation provider (``metrics_computation_engine``).

Wraps the opensource ``metrics_computation_engine`` package.  Unlike the
``mce`` meta-package (which reads from a KG natively), the OSS version
defaults to OTel span ingestion via an API.  This provider bridges the
gap by converting our kg.json into the span-based format that the OSS
engine expects.

NOT YET IMPLEMENTED — this is the plugin slot for the opensource engine.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Optional

from mas.lab.eval.evaluator import EvalProvider, MetricScore

logger = logging.getLogger(__name__)


class MCEOSSProvider(EvalProvider):
    """Evaluation provider backed by ``metrics_computation_engine`` (OSS).

    Converts kg.json → OTel-style spans → OSS metric computation.

    Raises :class:`ImportError` at construction if the
    ``metrics_computation_engine`` package is not installed.
    """

    name = "mce_oss"

    def __init__(self) -> None:
        import metrics_computation_engine  # noqa: F401

    def compute(
        self,
        kg_path: Path,
        metric_names: List[str],
        *,
        response_agent_id: Optional[str] = None,
    ) -> Dict[str, MetricScore]:
        raise NotImplementedError(
            "MCE OSS provider not yet implemented. "
            "Use provider='mce' (requires the mce meta-package)."
        )

    def available_metrics(self) -> List[str]:
        return []

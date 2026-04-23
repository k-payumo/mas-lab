"""Deprecated compat shim — use ``mas.lab.eval.providers.mce`` instead."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional


def _discover_all_metric_ids() -> List[str]:
    try:
        from mce.core.registry import discover_all_metrics
        return sorted({m.metric_id for m in discover_all_metrics()})
    except ImportError:
        return []


ALL_SESSION_METRICS_V2: List[str] = _discover_all_metric_ids()


def compute_session_metrics_v2(
    trace_path: Path,
    metric_names: List[str],
    response_agent_id: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """Backward compat — delegates to :class:`MCEProvider`."""
    from mas.lab.eval.providers.mce import MCEProvider

    return MCEProvider().compute(
        trace_path,
        metric_names,
        response_agent_id=response_agent_id,
    )

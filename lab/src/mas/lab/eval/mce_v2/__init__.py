"""Deprecated compat shim — use ``mas.lab.eval.providers.mce`` instead."""

from mas.lab.eval.mce_v2.runner import (
    ALL_SESSION_METRICS_V2,
    compute_session_metrics_v2,
)

__all__ = [
    "ALL_SESSION_METRICS_V2",
    "compute_session_metrics_v2",
]

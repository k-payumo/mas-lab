"""Deprecated compat shim — use ``mas.lab.eval.mce`` directly."""

from mas.lab.eval.mce.runner import (
    ALL_SESSION_METRICS,
    compute_session_metrics,
)

__all__ = [
    "ALL_SESSION_METRICS",
    "compute_session_metrics",
]

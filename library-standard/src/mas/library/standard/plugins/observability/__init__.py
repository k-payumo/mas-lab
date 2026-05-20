"""Observability plugins — the three canonical telemetry implementations.

Each plugin implements the ObservabilityPluginBase contract
(observability_contract.py) — all contract methods are enforced at
class definition time via __init_subclass__ validation.

Layout::

    observability/
        __init__.py       ← this file (re-exports)
        exporters.py      ← shared OTel span exporters
        middleware.py     ← MiddlewareChain
        recorder.py       ← EventRecorder / NullRecorder / InMemoryRecorder
        native/
            plugin.py     ← NativeObservabilityPlugin (events.jsonl)
        otel/
            plugin.py     ← MasOtelPlugin (pure OpenTelemetry spans)
        observe_sdk/
            plugin.py     ← ObserveSDKPlugin (ioa_observe conventions, OTel SDK only)
"""

from mas.library.standard.plugins.observability.native.plugin import NativeObservabilityPlugin
from mas.library.standard.plugins.observability.otel.plugin import MasOtelPlugin
from mas.library.standard.plugins.observability.observe_sdk.plugin import ObserveSDKPlugin
from mas.library.standard.plugins.observability.recorder import (
    EventRecorder,
    NullRecorder,
    InMemoryRecorder,
)
from mas.library.standard.plugins.observability.middleware import MiddlewareChain

__all__ = [
    "NativeObservabilityPlugin",
    "MasOtelPlugin",
    "ObserveSDKPlugin",
    "EventRecorder",
    "NullRecorder",
    "InMemoryRecorder",
    "MiddlewareChain",
]

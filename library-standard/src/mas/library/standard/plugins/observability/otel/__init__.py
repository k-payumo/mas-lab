"""Pure OpenTelemetry observability plugin — OTel spans via SDK."""

# Backward-compat re-exports: converter lived here before moving to lib/
from mas.library.standard.lib.observability.otel.converter import (
    OTEL_AVAILABLE,
    JSONLineFileSpanExporter,
    MasOtelConverter,
)
from mas.library.standard.plugins.observability.otel.plugin import MasOtelPlugin

__all__ = [
    "MasOtelPlugin",
    "JSONLineFileSpanExporter",
    "MasOtelConverter",
    "OTEL_AVAILABLE",
]

"""Pure OpenTelemetry observability plugin — OTel spans via SDK."""

from mas.library.standard.plugins.observability.otel.plugin import MasOtelPlugin
# Backward-compat re-exports: converter lived here before moving to lib/
from mas.library.standard.lib.observability.otel.converter import (
    JSONLineFileSpanExporter,
    MasOtelConverter,
    OTEL_AVAILABLE,
)

__all__ = [
    "MasOtelPlugin",
    "JSONLineFileSpanExporter",
    "MasOtelConverter",
    "OTEL_AVAILABLE",
]

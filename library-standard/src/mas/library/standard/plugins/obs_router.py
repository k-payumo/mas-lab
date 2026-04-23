"""Observability Router — routed export policy by sensitivity and consumer (GV7).

Implements the three-tier routing model from ``oc-observability.md``:

    local → specialist agent → platform

Each trace event is classified by sensitivity, retention class, and consumer.
The router applies a configurable ``ExportPolicy`` to decide which events
go to which sink.  Events that are too sensitive for platform export stay
local; events needing cognitive analysis are promoted to the specialist tier.

This is the missing "policy engine" layer between raw trace events
and downstream consumers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

try:
    from mas.runtime.plugins.execution_trace import (
        ObservabilityLevel,
        TraceEvent,
        classify_event_level,
    )
except ImportError:  # execution_trace is internal-only
    ObservabilityLevel = None  # type: ignore[misc,assignment]
    TraceEvent = None  # type: ignore[misc,assignment]
    classify_event_level = None  # type: ignore[assignment]


# ===================================================================
# Routing enums
# ===================================================================


class RoutingSink(str, Enum):
    """Where an event should be exported."""
    LOCAL = "local"
    SPECIALIST = "specialist"
    PLATFORM = "platform"


class Sensitivity(str, Enum):
    """How sensitive an event's payload is."""
    PUBLIC = "public"       # safe for platform export
    INTERNAL = "internal"   # ok for specialist, not platform
    SENSITIVE = "sensitive"  # local only (credentials, PII)


class RetentionClass(str, Enum):
    """How long the event should be stored."""
    EPHEMERAL = "ephemeral"   # discard after session
    SESSION = "session"       # keep for session lifetime
    INCIDENT = "incident"     # keep until incident closed
    LONG_TERM = "long_term"   # permanent archive


# ===================================================================
# Export policy
# ===================================================================


@dataclass
class ExportRule:
    """One rule in an export policy.

    Matches events by kind pattern and/or observability level, then
    assigns routing metadata.
    """
    kind_prefix: Optional[str] = None    # match events whose kind starts with this
    level: Optional[ObservabilityLevel] = None
    sink: RoutingSink = RoutingSink.LOCAL
    sensitivity: Sensitivity = Sensitivity.INTERNAL
    retention: RetentionClass = RetentionClass.SESSION
    consumer: str = ""  # target consumer name


@dataclass
class ExportPolicy:
    """Ordered set of routing rules.  First match wins.

    The policy is evaluated top-to-bottom; the first rule whose
    ``kind_prefix`` and ``level`` match the event determines routing.
    A catch-all rule with no prefix/level should be last.
    """
    rules: List[ExportRule] = field(default_factory=list)

    def match(self, event: TraceEvent) -> Optional[ExportRule]:
        """Return the first matching rule, or None."""
        evt_level = classify_event_level(event.kind)
        for rule in self.rules:
            if rule.kind_prefix and not event.kind.startswith(rule.kind_prefix):
                continue
            if rule.level is not None and evt_level != rule.level:
                continue
            return rule
        return None

    @classmethod
    def default(cls) -> "ExportPolicy":
        """Sensible default: L1 → platform, L2 → specialist, L3 → local."""
        return cls(rules=[
            ExportRule(
                level=ObservabilityLevel.L3_COGNITIVE,
                sink=RoutingSink.LOCAL,
                sensitivity=Sensitivity.INTERNAL,
                retention=RetentionClass.SESSION,
                consumer="cognitive_analysis",
            ),
            ExportRule(
                kind_prefix="governance",
                sink=RoutingSink.SPECIALIST,
                sensitivity=Sensitivity.INTERNAL,
                retention=RetentionClass.INCIDENT,
                consumer="guardrail",
            ),
            ExportRule(
                level=ObservabilityLevel.L2_INTERPRET,
                sink=RoutingSink.SPECIALIST,
                sensitivity=Sensitivity.INTERNAL,
                retention=RetentionClass.SESSION,
                consumer="evaluator",
            ),
            ExportRule(
                level=ObservabilityLevel.L1_OBSERVE,
                sink=RoutingSink.PLATFORM,
                sensitivity=Sensitivity.PUBLIC,
                retention=RetentionClass.LONG_TERM,
                consumer="otel",
            ),
            # catch-all
            ExportRule(
                sink=RoutingSink.LOCAL,
                sensitivity=Sensitivity.INTERNAL,
                retention=RetentionClass.SESSION,
            ),
        ])


# ===================================================================
# ObservabilityRouter — the policy engine
# ===================================================================


class ObservabilityRouter:
    """Routes trace events to sinks based on export policy (GV7).

    Parameters
    ----------
    policy:
        Export policy to apply.  Defaults to ``ExportPolicy.default()``.
    sinks:
        Optional dict mapping ``RoutingSink`` → callable(event_dict).
        If not provided, events are classified but not dispatched.
    """

    def __init__(
        self,
        policy: Optional[ExportPolicy] = None,
        sinks: Optional[Dict[RoutingSink, Callable[[Dict[str, Any]], None]]] = None,
    ) -> None:
        self._policy = policy or ExportPolicy.default()
        self._sinks = sinks or {}
        self._routed_log: List[Dict[str, Any]] = []

    @property
    def routed_log(self) -> List[Dict[str, Any]]:
        """Ordered log of routing decisions for audit."""
        return list(self._routed_log)

    def route(self, event: TraceEvent) -> Dict[str, Any]:
        """Classify and optionally dispatch a trace event.

        Returns the routing metadata dict (also set on ``event.routing``).
        """
        rule = self._policy.match(event)
        if rule is None:
            routing = {
                "sink": RoutingSink.LOCAL.value,
                "sensitivity": Sensitivity.INTERNAL.value,
                "retention_class": RetentionClass.SESSION.value,
                "consumer": "",
            }
        else:
            routing = {
                "sink": rule.sink.value,
                "sensitivity": rule.sensitivity.value,
                "retention_class": rule.retention.value,
                "consumer": rule.consumer,
            }

        routing["observability_level"] = classify_event_level(event.kind).value
        event.routing = routing
        self._routed_log.append({
            "event_id": event.event_id,
            "kind": event.kind,
            **routing,
        })

        # Dispatch to sink if registered
        sink_key = RoutingSink(routing["sink"])
        handler = self._sinks.get(sink_key)
        if handler is not None:
            handler(event.to_dict())

        return routing

    def route_batch(self, events: List[TraceEvent]) -> List[Dict[str, Any]]:
        """Route multiple events, return list of routing metadata."""
        return [self.route(e) for e in events]

    def summary(self) -> Dict[str, Any]:
        """Summary of routing decisions by sink."""
        counts: Dict[str, int] = {}
        for entry in self._routed_log:
            sink = entry.get("sink", "local")
            counts[sink] = counts.get(sink, 0) + 1
        return {
            "total_routed": len(self._routed_log),
            "by_sink": counts,
        }

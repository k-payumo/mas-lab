"""
Normalized schema definitions for benchmark outputs.

Standardizes:
- Event schema (events.jsonl)
- Metrics schema (metrics.csv)
- Run info schema (run_info.json)

All steps emit this schema; consumers read the same structure.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
import json
from enum import Enum


class EventKind(Enum):
    """Enumeration of event kinds."""
    
    # Execution events
    RUN_START = "run_start"
    RUN_END = "run_end"
    AGENT_MESSAGE = "agent_message"
    TOOL_INVOKED = "tool_invoked"
    TOOL_RESULT = "tool_result"
    ERROR = "error"
    
    # Evaluation events
    EVAL_START = "eval_start"
    EVAL_END = "eval_end"
    METRIC_COMPUTED = "metric_computed"
    
    # System events
    CACHE_HIT = "cache_hit"
    CACHE_MISS = "cache_miss"


@dataclass
class NormalizedEvent:
    """Normalized event format."""
    
    kind: str
    """Event kind (from EventKind enum)."""
    
    timestamp: str
    """ISO 8601 timestamp with microseconds."""
    
    properties: Dict[str, Any] = field(default_factory=dict)
    """Event-specific properties."""
    
    def to_jsonl_line(self) -> str:
        """Serialize to JSONL line."""
        return json.dumps({
            "kind": self.kind,
            "timestamp": self.timestamp,
            "properties": self.properties,
        })
    
    @staticmethod
    def from_jsonl_line(line: str) -> "NormalizedEvent":
        """Parse from JSONL line."""
        data = json.loads(line)
        return NormalizedEvent(
            kind=data["kind"],
            timestamp=data["timestamp"],
            properties=data["properties"],
        )


@dataclass
class NormalizedMetric:
    """A single metric measurement.
    
    NOTE: ``metric`` (not ``metric_name``) matches the live column convention
    used by collect_metrics, compute_ci, ci_plot and all downstream steps.
    """
    
    scenario: str
    """Scenario/condition name."""
    
    item_id: str
    """Dataset item ID."""
    
    metric: str
    """Metric name (e.g., 'answer_relevancy', 'goal_success_rate')."""
    
    value: float
    """Metric value."""
    
    cache_key: Optional[str] = None
    """Unified cache key linking this metric row to its execution trace."""
    
    run_hash: Optional[str] = None
    """Content-addressed trace hash (run_info.json run_hash)."""
    
    confidence_low: Optional[float] = None
    """Lower bound of 95% confidence interval."""
    
    confidence_high: Optional[float] = None
    """Upper bound of 95% confidence interval."""
    
    unit: str = ""
    """Optional unit (e.g., 'seconds', '%')."""
    
    tags: Dict[str, str] = field(default_factory=dict)
    """Optional tags for filtering (e.g., {'category': 'reasoning'})."""
    
    def to_csv_row(self) -> Dict[str, Any]:
        """Convert to CSV row dict."""
        return {
            "scenario": self.scenario,
            "item_id": self.item_id,
            "metric": self.metric,
            "value": self.value,
            "cache_key": self.cache_key,
            "run_hash": self.run_hash,
            "confidence_low": self.confidence_low,
            "confidence_high": self.confidence_high,
            "unit": self.unit,
            "tags": json.dumps(self.tags) if self.tags else "",
        }


@dataclass
class NormalizedRunInfo:
    """Execution summary for a single run."""
    
    cache_key: str
    """Cache key (manifest_hash + item_id + overlays)."""
    
    manifest_hash: str
    """Manifest file hash."""
    
    overlay_hashes: List[str]
    """Overlay file hashes."""
    
    item_id: str
    """Dataset item ID."""
    
    scenario: str
    """Scenario name."""
    
    status: str
    """'success', 'failure', 'timeout', etc."""
    
    latency_ms: float
    """Execution latency in milliseconds."""
    
    timestamp: str
    """ISO 8601 timestamp when run completed."""
    
    error: Optional[str] = None
    """Error message if status == 'failure'."""
    
    metadata: Dict[str, Any] = field(default_factory=dict)
    """Additional metadata."""
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict for JSON serialization."""
        return {
            "cache_key": self.cache_key,
            "manifest_hash": self.manifest_hash,
            "overlay_hashes": self.overlay_hashes,
            "item_id": self.item_id,
            "scenario": self.scenario,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "timestamp": self.timestamp,
            "error": self.error,
            "metadata": self.metadata,
        }
    
    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "NormalizedRunInfo":
        """Create from dict."""
        return NormalizedRunInfo(**data)


# CSV headers for metrics (matches live collect_metrics column convention)
NORMALIZED_METRICS_COLUMNS = [
    "scenario",
    "item_id",
    "metric",
    "value",
    "cache_key",
    "run_hash",
    "confidence_low",
    "confidence_high",
    "unit",
    "tags",
]

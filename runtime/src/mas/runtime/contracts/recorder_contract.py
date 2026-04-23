"""Recorder Contract - Event recording and observability interface.

Paper Reference: Section 4.5 - "Recorder Contract"

The Recorder Contract enables swappable event recording backends:
- JSONL file recording (EventRecorder)
- OpenTelemetry integration (OTelRecorder)
- CloudWatch/DataDog/Prometheus exporters
- In-memory recording for testing

Key Design: Injection + Interface
    ObservabilityPlugin accepts ANY RecorderContract implementation via injection.
    This combines dependency injection (loose coupling) with interface contracts
    (clear API expectations).

Pattern:
    1. RecorderContract defines the interface
    2. EventRecorder/OTelRecorder/etc. implement RecorderContract
    3. ObservabilityPlugin receives RecorderContract via __init__
    4. Plugin delegates to injected recorder

This is NOT "inheritance vs injection" - it's BOTH working together.
"""

from typing import Any, Dict, Optional
from abc import ABC, abstractmethod


class RecorderContract(ABC):
    """Base interface for event recording and trace emission.
    
    This contract enables swappable recording backends while maintaining
    a consistent API for event emission, flushing, and lifecycle management.
    
    Design Principle:
        Recorders are INJECTED into ObservabilityPlugin, not inherited.
        This contract defines the interface that injected recorders must implement.
    
    Implementations:
        - EventRecorder (JSONL file output)
        - OTelRecorder (OpenTelemetry spans)
        - CloudWatchRecorder (AWS CloudWatch)
        - InMemoryRecorder (testing)
    """
    
    @abstractmethod
    def emit(self, event: Dict[str, Any]) -> None:
        """Emit a structured event to the recording backend.
        
        Args:
            event: Structured event payload. The core schema is intentionally
                small so JSONL recorders, OTel exporters, and test doubles can
                all implement the same contract:
                {
                    "kind": <str>,
                    "timestamp": <float>,
                    "agent_id": <str, optional>,
                    "call_id": <uuid, optional>,
                    "parent_call_id": <uuid | null, optional>,
                    ... backend-specific attributes ...
                }

                JSONL-style recorders typically emit lifecycle events such as
                ``execution_start``, ``llm_call_end``, or ``tool_call_start``.
                Span-oriented recorders may enrich events with fields such as
                ``trace_id`` or ``span_id`` before exporting them.
        
        Raises:
            Exception: If recording backend unavailable or event malformed
        """
        pass
    
    def flush(self) -> None:
        """Flush buffered events to persistent storage.
        
        Called at:
        - Agent termination (graceful shutdown)
        - Checkpoint creation (ensure durability)
        - Explicit flush request
        
        Default: No-op (for unbuffered recorders)
        """
        pass
    
    def close(self) -> None:
        """Close recorder and release resources.
        
        Called during cleanup (context manager exit, agent shutdown).
        Ensures all events flushed and connections closed.
        
        Default: Calls flush() then no-op
        """
        self.flush()
    
    def __enter__(self):
        """Context manager entry."""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - ensures proper cleanup."""
        self.close()
        return False

"""Event recording for observability and replay.

This module provides JSONL-based event recording for:
- Evaluation and testing
- Replay and debugging
- UI feed integration
"""

import json
import os
import time
from pathlib import Path
from typing import Any, Dict

from mas.runtime.contracts.recorder_contract import RecorderContract


class EventRecorder(RecorderContract):
    """Write minimal JSONL events for evaluation and replay.
    
    Emits events to:
    1. JSONL file for permanent storage
    2. UI feed (optional) for real-time visualization
    """
    
    def __init__(self, output_path: Path, feed_path: Path | None = None) -> None:
        """Initialize recorder.
        
        Args:
            output_path: Path to JSONL output file
            feed_path: Optional path to UI feed file
        """
        self.output_path = output_path
        self.feed_path = feed_path
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        if self.feed_path:
            self.feed_path.parent.mkdir(parents=True, exist_ok=True)
    
    def emit(self, event: Dict[str, Any]) -> None:
        """Emit an event to JSONL and optional UI feed.
        
        Args:
            event: Event dictionary to record
        
        Raises:
            IOError: If JSONL write fails (disk full, permission denied)
            
        Note: UI feed failures are logged but don't raise exceptions.
        """
        # Normalize event fields
        if "kind" not in event and "type" in event:
            event["kind"] = event["type"]
        event["timestamp"] = time.time()
        
        # Tag with run ID if available
        if "run_id" not in event:
            run_id = os.getenv("UI_RUN_ID")
            if run_id:
                event["run_id"] = run_id
        
        # Write to JSONL file (CRITICAL - must succeed)
        try:
            with self.output_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event) + "\n")
        except IOError as e:
            # Re-raise critical write failures
            raise IOError(f"Failed to write event to {self.output_path}: {e}") from e
        
        # Emit to UI feed if configured (OPTIONAL - failure OK)
        if self.feed_path:
            try:
                # Lazy import to avoid circular dependency
                from ..ui_feed import emit_ui_event
                emit_ui_event(self.feed_path, event, source="recorder")
            except Exception as e:
                # Log but don't fail on UI feed errors
                import logging
                logger = logging.getLogger(__name__)
                logger.warning("Failed to emit to UI feed: %s", e)
    
    def flush(self) -> None:
        """Flush buffered events (no-op for immediate writes)."""
        # EventRecorder writes immediately to disk, no buffering
        # This method exists for RecorderContract compliance
        pass
    
    def close(self) -> None:
        """Close recorder and release resources."""
        # EventRecorder doesn't maintain open file handles
        # This method exists for RecorderContract compliance
        pass
    
    def __enter__(self):
        """Context manager entry."""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit, calls flush and close."""
        self.flush()
        self.close()


class NullRecorder(RecorderContract):
    """No-op recorder — used when MAS_NO_LOG=1.

    Satisfies the RecorderContract interface without writing anything to disk.
    All calls are silently dropped.  Useful for dry-runs, tests, or when the
    caller only wants live eval metrics without a persistent JSONL trace.
    """

    def __init__(self) -> None:
        pass

    def emit(self, event: Dict[str, Any]) -> None:
        pass

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


class InMemoryRecorder(RecorderContract):
    """In-memory event recorder for tests and pipeline integration.

    Collects emitted events in a list accessible via ``.events``.
    No disk I/O is performed.  Useful for:
    - Unit tests that assert on emitted events without filesystem side-effects
    - Pipeline steps that feed events directly to the MCE without serialization
    - The branching-point replay mechanism (prefix events loaded into memory)
    """

    def __init__(self) -> None:
        self.events: list[Dict[str, Any]] = []

    def emit(self, event: Dict[str, Any]) -> None:
        if "kind" not in event and "type" in event:
            event["kind"] = event["type"]
        event.setdefault("timestamp", time.time())
        self.events.append(event)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def clear(self) -> None:
        """Discard all collected events."""
        self.events.clear()

    def get_events(self, kind: str | None = None) -> list[Dict[str, Any]]:
        """Return events, optionally filtered by kind."""
        if kind is None:
            return list(self.events)
        return [e for e in self.events if e.get("kind") == kind]
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass

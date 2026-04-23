"""Progress event model used for streaming updates."""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass, field

try:
    from llama_index.core.workflow import Event
    from pydantic import Field
    from pydantic import SerializationInfo
    from pydantic import field_serializer

    class ProgressEvent(Event):
        """Progress event compatible with llama-index workflows."""

        uuid: str = Field(default_factory=lambda: str(uuid.uuid4()))
        timestamp: datetime.datetime = Field(
            default_factory=lambda: datetime.datetime.now()
        )
        parent_event: str | None = None
        msg: str

        @field_serializer("timestamp")
        def serialize_timestamp(
            self,
            timestamp: datetime.datetime,
            _info: SerializationInfo,
        ) -> float:
            return timestamp.timestamp()
except ImportError:
    @dataclass
    class _FallbackProgressEvent:
        """Fallback progress event without llama-index dependency."""

        msg: str
        uuid: str = field(default_factory=lambda: str(uuid.uuid4()), repr=False)
        timestamp: datetime.datetime = field(default_factory=datetime.datetime.now, repr=False)
        parent_event: str | None = None

        def serialize_timestamp(self) -> float:
            return self.timestamp.timestamp()

    ProgressEvent = _FallbackProgressEvent  # type: ignore[assignment]

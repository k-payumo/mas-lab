"""Shared data types for memory building blocks.

All memory plugins share these types for interoperability.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class SessionEventType(str, Enum):
    """Typed session event categories for S3 evidence compatibility.

    Each message appended to a session can be annotated with an event type
    so ``mas-lab`` can distinguish conversation turns from compaction
    summaries, tool results, system injections, etc.
    """

    USER_TURN = "user_turn"
    ASSISTANT_TURN = "assistant_turn"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    SYSTEM_INJECTION = "system_injection"
    COMPACTION_SUMMARY = "compaction_summary"
    DELEGATION_START = "delegation_start"
    DELEGATION_END = "delegation_end"
    CHECKPOINT = "checkpoint"
    ERROR = "error"
    CUSTOM = "custom"


class SessionRecord:
    """One persisted session transcript.

    Mirrors OpenClaw's per-session messages.json structure.
    Each message is a dict: ``{"role": str, "content": str, "ts": float, ...}``.
    """

    __slots__ = ("session_id", "agent_id", "messages", "metadata",
                 "created_at", "updated_at", "compaction_count", "_dirty",
                 "parent_session_id", "spawn_depth", "subagent_role")

    def __init__(
        self,
        session_id: str,
        agent_id: str,
        messages: Optional[List[Dict[str, Any]]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        parent_session_id: Optional[str] = None,
        spawn_depth: int = 0,
        subagent_role: str = "main",
    ):
        self.session_id = session_id
        self.agent_id = agent_id
        self.messages: List[Dict[str, Any]] = messages or []
        self.metadata: Dict[str, Any] = metadata or {}
        self.created_at: float = time.time()
        self.updated_at: float = self.created_at
        self.compaction_count: int = 0
        self._dirty: bool = False
        self.parent_session_id: Optional[str] = parent_session_id
        self.spawn_depth: int = spawn_depth
        self.subagent_role: str = subagent_role

    def append(self, msg: Dict[str, Any]) -> None:
        if "ts" not in msg:
            msg = {**msg, "ts": time.time()}
        # S3: auto-classify event type if not already set
        if "_event_type" not in msg:
            msg = {**msg, "_event_type": self._classify_event(msg)}
        self.messages.append(msg)
        self.updated_at = time.time()
        self._dirty = True

    def append_typed(
        self,
        role: str,
        content: Any,
        event_type: str,
        event_metadata: Optional[Dict[str, Any]] = None,
        **extra: Any,
    ) -> None:
        """Append a typed event with explicit classification (S3).

        Parameters
        ----------
        role:
            Message role (user, assistant, system, tool).
        content:
            Message content.
        event_type:
            A ``SessionEventType`` value or custom string.
        event_metadata:
            Structured event-specific metadata dict.
        """
        msg: Dict[str, Any] = {
            "role": role,
            "content": content,
            "ts": time.time(),
            "_event_type": event_type,
        }
        if event_metadata:
            msg["_event_metadata"] = event_metadata
        msg.update(extra)
        self.messages.append(msg)
        self.updated_at = time.time()
        self._dirty = True

    @staticmethod
    def _classify_event(msg: Dict[str, Any]) -> str:
        """Infer event type from message role and content (best-effort)."""
        role = msg.get("role", "")
        content = str(msg.get("content", ""))
        if role == "user":
            return SessionEventType.USER_TURN
        if role == "assistant":
            return SessionEventType.ASSISTANT_TURN
        if role == "tool":
            return SessionEventType.TOOL_RESULT
        if role == "system":
            if "[Conversation summary" in content:
                return SessionEventType.COMPACTION_SUMMARY
            return SessionEventType.SYSTEM_INJECTION
        return SessionEventType.CUSTOM

    def events_by_type(self, event_type: str) -> List[Dict[str, Any]]:
        """Filter messages by event type (S3 query helper)."""
        return [m for m in self.messages if m.get("_event_type") == event_type]

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "messages": self.messages,
            "metadata": self.metadata,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "compaction_count": self.compaction_count,
        }
        if self.parent_session_id is not None:
            d["parent_session_id"] = self.parent_session_id
        if self.spawn_depth:
            d["spawn_depth"] = self.spawn_depth
        if self.subagent_role != "main":
            d["subagent_role"] = self.subagent_role
        return d


@dataclass
class MemoryEntry:
    """A single chunk/result from memory retrieval."""

    id: str
    source: str
    text: str
    score: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)
    chunk_info: Optional[Dict[str, Any]] = None


@dataclass
class MemoryFile:
    """A workspace memory file (MEMORY.md concept).

    Agents can read/write structured memory files that persist across sessions.
    This is the in-code representation; workspace backends handle actual I/O.
    """

    path: str
    content: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)

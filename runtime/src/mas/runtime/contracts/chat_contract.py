"""ChatContract — abstract protocol for room-based chat messaging.

Provides the contract layer for a multi-room chat system that can be
used as a Discord/Slack replacement within the MAS framework.

Architecture
------------
``ChatContract`` defines the protocol; implementations provide the
physical backing:

    InMemoryChatServer  — single-process, asyncio-based (tests, local MAS)
    (future)            — Redis-backed, or federated

Integration points:

    ChatBotPlugin       — wraps a ChatContract so an agent can participate
                          in rooms as a bot (SensorContract for inbound
                          messages + ToolContract for sending messages).

    ChatUIHandler       — HTTP handler that serves a web UI and REST/SSE
                          endpoints, registered on AgentHTTPServerPlugin.

Message model
-------------
Messages are plain dicts with the following keys:

    id       : str       — unique message id
    room     : str       — room name
    sender   : str       — sender identifier
    content  : str       — message body (text)
    ts       : float     — timestamp (epoch seconds)
    metadata : dict      — optional extra data (reactions, thread, etc.)
"""

from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Union

from .content_types import Content, content_to_api, content_to_str


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class ChatMessage:
    """One message in a chat room."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    room: str = ""
    sender: str = ""
    content: Content = ""
    ts: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "room": self.room,
            "sender": self.sender,
            "content": content_to_api(self.content),
            "ts": self.ts,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ChatMessage":
        return cls(
            id=d.get("id", uuid.uuid4().hex[:12]),
            room=d.get("room", ""),
            sender=d.get("sender", ""),
            content=d.get("content", ""),
            ts=d.get("ts", time.time()),
            metadata=d.get("metadata", {}),
        )


@dataclass
class ChatRoom:
    """Metadata for one chat room."""

    name: str
    topic: str = ""
    members: List[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "topic": self.topic,
            "members": list(self.members),
            "created_at": self.created_at,
            "metadata": self.metadata,
        }


# ---------------------------------------------------------------------------
# ChatContract ABC
# ---------------------------------------------------------------------------


class ChatContract(ABC):
    """Abstract protocol for room-based multi-party chat.

    Lifecycle::

        server = InMemoryChatServer()
        await server.start()

        await server.create_room("general", topic="Main channel")
        await server.join_room("general", "alice")

        await server.send_message("general", "alice", "Hello!")

        history = await server.get_history("general", limit=50)
        async for msg in server.subscribe("general", "bob"):
            ...

        await server.stop()
    """

    @abstractmethod
    async def start(self) -> None:
        """Initialize the chat backend.  Must be idempotent."""

    @abstractmethod
    async def stop(self) -> None:
        """Gracefully shut down.  Must be idempotent."""

    # -- Room management --

    @abstractmethod
    async def create_room(
        self,
        name: str,
        *,
        topic: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> ChatRoom:
        """Create a new room.  Raise ``ValueError`` if it already exists."""

    @abstractmethod
    async def delete_room(self, name: str) -> None:
        """Delete a room and its history."""

    @abstractmethod
    async def list_rooms(self) -> List[ChatRoom]:
        """Return all rooms."""

    @abstractmethod
    async def get_room(self, name: str) -> Optional[ChatRoom]:
        """Return room info or ``None``."""

    # -- Membership --

    @abstractmethod
    async def join_room(self, room: str, member: str) -> None:
        """Add *member* to *room*.  No-op if already present."""

    @abstractmethod
    async def leave_room(self, room: str, member: str) -> None:
        """Remove *member* from *room*.  No-op if not present."""

    @abstractmethod
    async def list_members(self, room: str) -> List[str]:
        """Return current members of *room*."""

    # -- Messaging --

    @abstractmethod
    async def send_message(
        self,
        room: str,
        sender: str,
        content: str,
        *,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> ChatMessage:
        """Post a message to *room*. Returns the created ``ChatMessage``."""

    @abstractmethod
    async def get_history(
        self,
        room: str,
        *,
        limit: int = 100,
        before: Optional[float] = None,
    ) -> List[ChatMessage]:
        """Return up to *limit* messages from *room*, newest first.

        If *before* is set, only messages older than that timestamp.
        """

    @abstractmethod
    async def subscribe(
        self,
        room: str,
        member: str,
    ) -> AsyncIterator[ChatMessage]:
        """Yield new messages as they arrive in *room* (async generator).

        The subscription lasts until cancelled or the server is stopped.
        """
        ...  # pragma: no cover — abstract

    # -- Optional callbacks (for synchronous listeners) --

    def on_message(self, callback: Callable[[ChatMessage], None]) -> None:
        """Register a global message callback (optional, not all
        implementations support this)."""

"""TransportContract — abstract transport layer for inter-agent messaging.

Separates *transport* concerns from *messaging protocol* concerns:

    TransportContract: HOW messages are physically delivered
                       (SLIM, HTTP, gRPC, in-memory event queue)

    MessageContract:   WHAT messages mean
                       (intent, payload, correlation ID, schema version)

Composability
-------------
``A2APlugin`` accepts a ``TransportContract`` for dependency injection::

    slim = SlimPlugin(config=slim_config)   # implements TransportContract
    a2a  = A2APlugin(agent_id="sre", transport=slim)

Built-in implementations:

    - ``SlimPlugin``         — real SLIM/A2A transport (aether-agents)
    - ``InMemoryTransport``  — single-process (tests, local MAS)

Type definitions
----------------
``MessageType`` and ``MessagePriority`` live here (not in a plugin) so
they can be imported by any plugin without creating a plugin→plugin
dependency.  Both ``a2a_plugin.py`` and ``a2a_message_adapter.py`` import
them from this module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Shared message type / priority enums
# ---------------------------------------------------------------------------


class MessageType(Enum):
    """SLIM message types."""
    REQUEST = "request"        # Task delegation request
    RESPONSE = "response"      # Response to a request
    INFORM = "inform"          # Information broadcast
    QUERY = "query"            # Information query
    DIRECTIVE = "directive"    # Imperative command
    SUBSCRIBE = "subscribe"    # Subscribe to agent events
    UNSUBSCRIBE = "unsubscribe"  # Unsubscribe from events


class MessagePriority(Enum):
    """Message delivery priority levels."""
    LOW = 0
    NORMAL = 1
    HIGH = 2
    URGENT = 3


# ---------------------------------------------------------------------------
# TransportContract ABC
# ---------------------------------------------------------------------------


class TransportContract(ABC):
    """Abstract transport layer for inter-agent message delivery.

    Implementors handle the physical delivery channel.  Callers (e.g.
    ``A2APlugin``) use ``send()`` without knowing whether SLIM, HTTP,
    or an in-memory queue is underneath.

    Lifecycle::

        transport = SlimPlugin(config=...)
        await transport.start()
        response = await transport.send("agent-B", payload, msg_type=MessageType.REQUEST)
        await transport.stop()
    """

    @abstractmethod
    async def start(self) -> None:
        """Initialize and start the transport.

        Must be idempotent — calling twice must not raise.
        """

    @abstractmethod
    async def stop(self) -> None:
        """Gracefully shut down the transport.

        Must be idempotent — calling twice must not raise.
        """

    @abstractmethod
    async def send(
        self,
        recipient: str,
        content: Any,
        *,
        msg_type: MessageType = MessageType.REQUEST,
        priority: MessagePriority = MessagePriority.NORMAL,
        in_reply_to: Optional[str] = None,
        wait_for_response: bool = False,
        timeout: float = 30.0,
    ) -> Any:
        """Send content to *recipient* and return the raw transport response.

        ``wait_for_response=False`` (default) returns ``None`` immediately.
        ``wait_for_response=True`` blocks until a response arrives or *timeout*
        seconds elapse (returns ``None`` on timeout).
        """

    @property
    @abstractmethod
    def is_ready(self) -> bool:
        """``True`` when the transport is initialized and ready to send."""


# ---------------------------------------------------------------------------
# In-memory transport (tests / local single-process MAS)
# ---------------------------------------------------------------------------


class InMemoryTransport(TransportContract):
    """Simple in-process transport using asyncio queues.

    All messages are delivered within the same Python process.
    Suitable for unit tests and single-machine MAS configurations.
    """

    def __init__(self) -> None:
        import asyncio
        self._queues: dict[str, asyncio.Queue] = {}
        self._started = False

    async def start(self) -> None:
        self._started = True

    async def stop(self) -> None:
        self._started = False

    @property
    def is_ready(self) -> bool:
        return self._started

    def _get_queue(self, agent_id: str):
        import asyncio
        if agent_id not in self._queues:
            self._queues[agent_id] = asyncio.Queue()
        return self._queues[agent_id]

    async def send(
        self,
        recipient: str,
        content: Any,
        *,
        msg_type: MessageType = MessageType.REQUEST,
        priority: MessagePriority = MessagePriority.NORMAL,
        in_reply_to: Optional[str] = None,
        wait_for_response: bool = False,
        timeout: float = 30.0,
    ) -> Any:
        envelope = {
            "recipient": recipient,
            "content": content,
            "msg_type": msg_type.value,
            "priority": priority.value,
            "in_reply_to": in_reply_to,
        }
        await self._get_queue(recipient).put(envelope)
        return None

    async def receive(self, agent_id: str, timeout: float = 30.0) -> Optional[Any]:
        """Receive the next message addressed to *agent_id*.

        Returns ``None`` on timeout.
        """
        import asyncio
        try:
            return await asyncio.wait_for(self._get_queue(agent_id).get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None

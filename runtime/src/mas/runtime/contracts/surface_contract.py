"""Surface adapter — multi-surface ingress/egress through plugins.

A ``SurfaceAdapter`` is a plugin that connects one delivery surface
(Slack, Teams, Discord, web, CLI, HTTP, WebSocket, email…) to the agent runtime
through the standard hook system.

How it works
────────────
1. The adapter converts surface-specific input (a Slack event, an HTTP
    POST, a WebSocket message) into a ``ChannelMessage`` and fires
   ``user_input``.
2. The agent processes the task through the normal hook pipeline.
3. The adapter hooks ``user_output`` to convert the agent's response back
   into the surface-specific format and deliver it.

This decouples the agent from any specific delivery surface.  Adding
a new surface is adding a plugin — no changes to the core runtime.

Relationship to GatewayContract
───────────────────────────────
``GatewayContract`` manages agent lifecycle and message routing at the
deployment level.  ``SurfaceAdapter`` manages the translation between
an external surface and the internal ``ChannelMessage`` format.  A
``GatewayContract`` implementation uses zero or more ``SurfaceAdapter``
plugins to connect to the outside world.
"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

from mas.runtime.contracts.base import CapabilityContract, Cardinality
from mas.runtime.contracts.content_types import Content


@dataclass
class SurfaceEnvelope:
    """Normalized envelope for surface-specific input/output.

    Adapters convert surface-native events into this format before
    injecting them into the hook pipeline.
    """

    surface_type: str            # "slack", "discord", "web", "cli", "http", "websocket", "email"
    channel_id: str = ""         # surface-native channel ID
    sender_id: str = ""          # surface-native sender ID
    thread_id: str = ""          # surface-native thread/conversation ID
    content: Content = ""        # text content or multimodal parts
    attachments: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    reply_to: Optional[str] = None  # for threaded replies


class SurfaceAdapter(CapabilityContract):
    """Base class for surface adapters.

    A surface adapter translates between an external communication
    surface and the agent runtime's internal message format.

    Subclasses implement:
    - ``surface_type``: identifies which surface this adapter handles
    - ``ingest()``: convert surface-native input → SurfaceEnvelope
    - ``deliver()``: convert agent response → surface-native output
    - ``start()`` / ``stop()``: lifecycle hooks for long-running adapters
      (e.g. WebSocket listeners, polling loops)
    """

    contract_id = "surface"
    cardinality = Cardinality.AT_MOST_ONE

    @property
    @abstractmethod
    def surface_type(self) -> str:
        """Return the surface type identifier (e.g. 'slack', 'web')."""
        ...

    @abstractmethod
    def ingest(self, raw_event: Dict[str, Any]) -> SurfaceEnvelope:
        """Convert a surface-native event into a SurfaceEnvelope.

        Args:
            raw_event: The raw event from the external surface.

        Returns:
            Normalized SurfaceEnvelope for the hook pipeline.
        """
        ...

    @abstractmethod
    def deliver(self, envelope: SurfaceEnvelope, response: Dict[str, Any]) -> Any:
        """Deliver an agent response back to the external surface.

        Args:
            envelope: The original inbound envelope (for reply routing).
            response: The agent's response dict.

        Returns:
            Surface-specific delivery confirmation.
        """
        ...

    def start(self) -> None:
        """Start the adapter (for long-running listeners). Optional."""
        pass

    def stop(self) -> None:
        """Stop the adapter. Optional."""
        pass

    def on_user_output(self, data: Any, **context: Any) -> Any:
        """Hook handler: intercept user_output to deliver via this surface.

        Default implementation checks if the output context matches this
        adapter's surface_type and calls deliver() if so.
        """
        surface = context.get("surface_type", "")
        if surface == self.surface_type:
            envelope = context.get("envelope")
            if envelope:
                self.deliver(envelope, data)
        return data

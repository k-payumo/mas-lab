"""SensorContract — inbound signal interface (dual of ToolContract).

Paper Reference: Section 4 - "Inbound Signal Boundary"

ToolContract answers "how does the agent act on the world?"
SensorContract answers "how does the world signal the agent?"

Design principle
----------------
An agent is a function::

    (AgentState, Signal) → (NewAgentState, Action)

``ToolContract`` covers the *Action* side.
``SensorContract`` covers the *Signal* side.

Signals are the **primary input** to any agent. They include:

* Human channel messages (Telegram, Slack, WhatsApp, WebChat, CLI)
* Physical sensors (camera frame, microphone transcript, GPS location)
* System events (webhook, cron tick, email arrival, screen capture)
* Inter-agent directed events (distinct from TransportContract which handles
  the delivery; SensorContract normalises the *received* event into the
  hook plane regardless of origin)

Relationship to existing contracts
------------------------------------
``UserIOPlugin``   — a SensorContract where the signal source is a *human*
                     communicating over a text channel.
``TransportContract`` — handles HOW a message is delivered between agents;
                        SensorContract normalises WHAT the agent receives,
                        from *any* source, before it enters the hook plane.

User I/O is a special case of Sensor
--------------------------------------
``UserIOPlugin`` should extend ``SensorContract``. The channel type
(``"human_text"``, ``"voice"``, ``"camera"``) is declared in ``SensorEvent.modality``.

Hook plane integration
-----------------------
Every inbound signal MUST pass through these hooks::

    on_sensor_event(event)      →  pre_sensor_event hook
                                →  agent loop (LLM receives normalised event)
                                →  post_sensor_event hook

This makes the sensor boundary a governed/auditable checkpoint — just like
``ToolContract`` makes the tool boundary governed.

Multi-modal support
-------------------
Modality is declared via ``SensorEvent.modality``:
- ``"text"``       — plain text (channels, CLI)
- ``"voice"``      — ASR transcript + optional raw audio bytes
- ``"image"``      — camera frame / uploaded image
- ``"screen"``     — screen capture
- ``"location"``   — GPS / IP geolocation
- ``"event"``      — generic system event (webhook, cron, email)
- ``"sensor"``     — arbitrary physical sensor (IoT, embedded, robotics)

For embedded / autonomous agents, custom modalities are supported via
``SensorEvent.modality = "custom/<type>"``.

Session and contact identity
-----------------------------
``SensorEvent`` carries ``session_id`` and ``contact_id`` so the agent can
route the event to the correct ``SessionContract`` state (see session_contract.py).

Example::

    class TelegramSensor(SensorContract):
        def get_modality(self) -> str:
            return "text"

        def get_source(self) -> str:
            return "telegram"

        async def pull(self) -> "SensorEvent | None":
            msg = await self._bot.get_next_message()
            if msg is None:
                return None
            return SensorEvent(
                source=self.get_source(),
                modality=self.get_modality(),
                content=msg.text,
                contact_id=str(msg.from_user.id),
                session_id=f"telegram:{msg.chat.id}",
                raw=msg,
            )

        async def push_reply(self, session_id: str, content: Any) -> None:
            chat_id = session_id.split(":", 1)[1]
            await self._bot.send_message(chat_id, str(content))
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.base import BasePlugin, Cardinality  # L3->L3


@dataclass
class SensorEvent:
    """Normalised inbound signal from any source.

    This is the canonical envelope that enters the hook plane regardless
    of whether the signal originated from a human typing on Telegram, a
    cron tick, a camera frame, or an IoT sensor reading.

    Fields
    ------
    source:
        Logical name of the signal source. Examples: ``"telegram"``,
        ``"slack"``, ``"cli"``, ``"camera"``, ``"cron"``, ``"webhook"``.
    modality:
        Signal modality: ``"text"``, ``"voice"``, ``"image"``, ``"screen"``,
        ``"location"``, ``"event"``, ``"sensor"``, ``"custom/<type>"``.
    content:
        Primary signal content (str for text, bytes for binary, dict for events).
    session_id:
        Identifier linking this event to a ``SessionContract`` state.
        Format: ``"<source>:<channel_or_chat_id>"``. E.g. ``"telegram:123456"``.
    contact_id:
        Identifier for the human or peer sending this signal.
        None for autonomous/machine-generated events (cron, webhook, sensor).
    timestamp:
        Unix epoch (float) when the event was created. Defaults to now.
    metadata:
        Source-specific extra metadata (e.g. message_id, lat/lng, duration).
    raw:
        Original unprocessed object from the source adapter (for advanced use).
    """

    source: str
    modality: str
    content: Any
    session_id: Optional[str] = None
    contact_id: Optional[str] = None
    timestamp: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)
    raw: Any = field(default=None, repr=False)


class SensorContract(BasePlugin):
    """Base interface for inbound signal sources.

    Cardinality: ZERO_OR_MORE — an agent may have any number of sensors.

    SensorContract is the **dual of ToolContract**:

    * ``ToolContract``   — agent → world (outgoing actions)
    * ``SensorContract`` — world → agent (incoming signals)

    Subclasses implement either:

    (a) **Pull model** — override ``pull()`` and let the runtime poll.
        Suitable for channels with polling APIs or async queues.

    (b) **Push model** — call ``emit_event(event)`` from an external
        callback (webhook handler, async message handler, etc.).
        The runtime subscribes via ``on_sensor_event``.

    Both models pass through ``pre_sensor_event`` / ``post_sensor_event``
    hooks, making the inbound boundary **auditable and governable** just
    like the tool boundary.

    Multimodal support
    ------------------
    Override ``get_modality()`` to declare the signal modality.
    Override ``get_source()`` to declare the source identifier.

    Reply channel
    -------------
    Override ``push_reply(session_id, content)`` to send a response back
    over the same channel. This closes the request/response loop for
    interactive channels.
    """

    contract_id = "sensor"
    cardinality = Cardinality.ZERO_OR_MORE

    # ------------------------------------------------------------------
    # Source identity (override in subclasses)
    # ------------------------------------------------------------------

    def get_source(self) -> str:
        """Logical name of the signal source. E.g. ``"telegram"``, ``"cli"``."""
        return self.__class__.__name__.lower().replace("sensor", "")

    def get_modality(self) -> str:
        """Primary modality: ``"text"``, ``"voice"``, ``"image"``, etc."""
        return "text"

    def list_sensors(self) -> List[Dict[str, Any]]:
        """Describe the sensors this plugin provides.

        Returns a list of sensor descriptors (analogous to ``list_tools()``).
        """
        return [{
            "source": self.get_source(),
            "modality": self.get_modality(),
            "description": self.get_description(),
        }]

    def get_description(self) -> str:
        """Human-readable description of this sensor."""
        return ""

    # ------------------------------------------------------------------
    # Pull model
    # ------------------------------------------------------------------

    async def pull(self) -> Optional[SensorEvent]:
        """Fetch the next pending signal (non-blocking).

        Returns ``None`` when no signal is available.
        Subclasses implementing the pull model MUST override this.
        """
        return None

    # ------------------------------------------------------------------
    # Push model
    # ------------------------------------------------------------------

    def emit_event(self, event: SensorEvent) -> None:
        """Enqueue an event from an external callback.

        The runtime (or agent loop) calls ``on_sensor_event()`` which
        consumes events emitted here.  Subclasses implementing the push
        model call this from e.g. a Telegram handler coroutine.
        """
        self._pending.append(event)

    def _drain_pending(self) -> List[SensorEvent]:
        """Drain all pending push-model events. Used by the runtime."""
        drained, self._pending = self._pending, []
        return drained

    def __init__(self) -> None:
        super().__init__()
        self._pending: List[SensorEvent] = []

    # ------------------------------------------------------------------
    # Reply channel (optional)
    # ------------------------------------------------------------------

    async def push_reply(self, session_id: str, content: Any) -> None:
        """Send a reply back over this sensor's channel.

        Override to implement bidirectional channels (human messaging,
        voice TTS, WebChat, etc.). Default is a no-op.

        Args:
            session_id: The session to reply to.
            content:    Reply payload (str for text, bytes for audio, etc.).
        """

    # ------------------------------------------------------------------
    # Hook plane integration
    # ------------------------------------------------------------------

    def on_pre_sensor_event(self, event: SensorEvent, **kwargs: Any) -> Optional[SensorEvent]:
        """Hook: called BEFORE the event enters the agent loop.

        Override to:
        - Filter / redact PII (governance: data sovereignty C6)
        - Validate the contact is in the allowlist (security: HITL pairing)
        - Attach session_id / contact_id enrichment
        - Rate-limit inbound signals (governance: resource exhaustion C3)

        Return ``None`` to drop the event silently.
        Return a (possibly modified) ``SensorEvent`` to let it through.
        """
        return event

    def on_post_sensor_event(self, event: SensorEvent, response: Any, **kwargs: Any) -> None:
        """Hook: called AFTER the agent loop has processed the event.

        Override to:
        - Deliver the agent response via ``push_reply``
        - Emit observability telemetry
        - Update session state
        """

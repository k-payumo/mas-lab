"""Message Contract — inter-agent communication interface.

The Message Contract enables simple, protocol-agnostic inter-agent messaging:

- Intent types (task, query, response, error)
- Schema versioning for safe protocol evolution
- Correlation IDs for distributed tracing
- Structured payloads

Design: Two levels of abstraction
----------------------------------
``MessageContract`` covers the common case: send a structured message, get a
confirmation.  Plugins that need richer delivery semantics (queues,
priorities, pub/sub) implement ``MessageContract`` AND expose additional
protocol-specific methods.

    MessageContract = the minimal universal interface
    Transport-specific plugin = opt-in rich features

Hook usage:
    - ``pre_agent_communication``:  validate before sending
    - ``post_agent_communication``: log/trace after sending
"""

from typing import Any, Dict, Optional
from uuid import uuid4

from mas.runtime.contracts.base import BasePlugin, Cardinality  # L3->L3


class MessageContract(BasePlugin):
    """Base interface for inter-agent messaging.

    Provides a minimal, protocol-agnostic contract for sending structured
    messages between agents.  Transport-specific plugins (HTTP, gRPC, custom)
    implement this interface and may add protocol-specific methods on top.
    """

    async def send_message(
        self,
        target_agent_id: str,
        message: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send a message to another agent.

        Args:
            target_agent_id: Recipient agent identifier.
            message: Payload dict.  Minimum required fields::

                {
                    "intent_type": "task" | "query" | "response" | "error",
                    "payload": <any>
                }

            correlation_id: Distributed trace ID.  Auto-generated if omitted.

        Returns:
            Delivery confirmation::

                {
                    "status": "sent" | "error",
                    "message_id": <uuid>,
                    "correlation_id": <uuid>,
                    "target_agent_id": <str>,
                    "timestamp": <float>
                }

        Raises:
            NotImplementedError: Subclass must implement.
            ValueError: If required message fields are missing.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement send_message()."
        )

    def receive_message(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """Handle an incoming message.  Override to process received messages.

        Args:
            message: Incoming message dict.

        Returns:
            Processed message or acknowledgment dict.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} does not implement receive_message()."
        )

    # --- Hooks ---------------------------------------------------------------

    def pre_agent_communication(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Called before sending a message.  Validates fields and injects defaults.

        Default implementation:
        - Asserts ``intent_type`` and ``payload`` are present.
        - Injects ``schema_version = "v1.0"`` if absent.
        - Injects a ``correlation_id`` UUID if absent.

        Override to add authorization, rate limiting, or custom telemetry.
        """
        message = context.get("message", {})
        for field in ("intent_type", "payload"):
            if field not in message:
                raise ValueError(f"Message missing required field '{field}'.")

        message.setdefault("schema_version", "v1.0")
        context.setdefault("correlation_id", str(uuid4()))
        return context

    def post_agent_communication(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Called after a message is sent.  No-op by default.

        Override for audit logging, latency tracking, etc.
        """
        return context


"""Message Contract - Inter-agent communication interface.

Paper Reference: Section 4.1 - "Message Contract (Intent + Schema)"

The Message Contract enables SIMPLE inter-agent messaging with:
- Intent types (task, query, response, error)
- Schema versioning (safe protocol evolution)
- Correlation IDs (distributed tracing)
- Structured payloads

Design Philosophy: TWO LEVELS OF ABSTRACTION

    Level 1: MessageContract (SIMPLE, universal)
    - Basic messaging for 90% of use cases
    - Protocol-agnostic (HTTP, WebSocket, gRPC, in-memory)
    - Minimal fields: intent, payload, correlation_id
    
    Level 2: Rich Protocols (ADVANCED, protocol-specific)
    - A2A/SLIM: Queues, priorities, 7 message types, pub/sub, async handlers
    - Protocol-specific features when needed
    
    Plugins can implement BOTH:
    - A2APlugin implements MessageContract (simple send_message)
    - PLUS exposes rich SLIM methods (send_slim_message with queues/priorities)

Analogy:
    MessageContract = HTTP (simple, universal)
    A2A/SLIM = GraphQL (rich, specific, but can expose HTTP endpoint too)

Hook Usage:
    - pre_agent_communication: Validate BEFORE sending message
    - post_agent_communication: Log/trace AFTER message sent
"""

from typing import Any, Dict, Optional
from uuid import uuid4

from mas.runtime.contracts.base import BasePlugin  # L3->L3


class MessageContract(BasePlugin):
    """Base interface for inter-agent messaging.
    
    This is a SIMPLE messaging contract for basic agent communication.
    For rich protocols (A2A/SLIM with queues, priorities, pub/sub), plugins
    can implement MessageContract AND expose protocol-specific methods.
    
    Implementations:
    - A2APlugin: Implements MessageContract + rich SLIM features
    - HTTPMessagePlugin: Simple HTTP-based messaging
    - WebSocketMessagePlugin: Real-time bidirectional messaging
    - InMemoryMessagePlugin: Testing/single-process
    
    Design:
        Plugins that implement MessageContract provide SIMPLE send_message().
        Advanced plugins (A2A/SLIM) ALSO expose rich protocol methods.
        Code using simple messaging uses MessageContract.
        Code needing queues/priorities uses protocol-specific methods.
    """
    
    async def send_message(
        self, 
        target_agent_id: str, 
        message: Dict[str, Any],
        correlation_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Send simple message to another agent (ASYNC).
        
        This is the SIMPLE interface. Advanced plugins (A2A/SLIM) also expose
        rich protocol methods (send_slim_message with priorities/queues).
        
        Args:
            target_agent_id: Target agent identifier (e.g., "agent_L2")
            message: Message payload with fields:
                {
                    "intent_type": "task" | "query" | "response" | "error",
                    "schema_version": "v1.0" (optional, defaults to v1.0),
                    "payload": <actual data>
                }
            correlation_id: Optional correlation ID (auto-generated if not provided)
        
        Returns:
            Send confirmation:
            {
                "status": "sent" | "error",
                "message_id": <uuid>,
                "correlation_id": <uuid>,
                "target_agent_id": <str>,
                "timestamp": <float>
            }
        
        Raises:
            NotImplementedError: Must be implemented by subclass
            ValueError: If message missing required fields
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} must implement send_message(). "
            "This is the SIMPLE messaging interface (intent + payload + correlation_id)."
        )
    
    def receive_message(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """Receive message from another agent (optional).
        
        Args:
            message: Incoming message with contract fields
        
        Returns:
            Processed message or acknowledgment
        
        Raises:
            NotImplementedError: Optional - implement if agent receives messages
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} does not implement receive_message(). "
            "Override this if agent receives inter-agent messages."
        )
    
    # Hook methods (with default validation)
    
    def pre_agent_communication(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Hook called BEFORE sending message to another agent.
        
        Default implementation validates required fields and injects defaults.
        Override to add authorization, rate limiting, etc.
        
        Args:
            context: {
                "target_agent_id": str,
                "message": dict,
                "source_agent_id": str,
                "correlation_id": str (optional),
            }
        
        Returns:
            Modified context (or raise exception to block)
        
        Raises:
            ValueError: If message validation fails
        """
        message = context.get("message", {})
        required_fields = ["intent_type", "payload"]
        
        for field in required_fields:
            if field not in message:
                raise ValueError(
                    f"Message missing required field '{field}'. "
                    f"Required: {required_fields}"
                )
        
        # Inject schema version if not present
        if "schema_version" not in message:
            message["schema_version"] = "v1.0"
        
        # Inject correlation ID if not present
        if "correlation_id" not in context:
            context["correlation_id"] = str(uuid4())
        
        return context
    
    def post_agent_communication(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Hook called AFTER sending message to another agent.
        
        Default: No-op. Override for audit logging, performance tracking, etc.
        
        Args:
            context: {
                "target_agent_id": str,
                "message": dict,
                "result": dict,
                "source_agent_id": str,
                "correlation_id": str,
                "send_time_ms": float,
            }
        
        Returns:
            Modified context
        """
        return context
    
    # Extended hooks for A2A with sender/receiver/group tracking
    
    def pre_message_send(
        self, 
        sender: str, 
        receiver: str, 
        message: Dict[str, Any],
        group: Optional[str] = None,
        task_id: Optional[str] = None
    ) -> None:
        """Hook called BEFORE message sent (A2A-specific).
        
        More explicit than pre_agent_communication with:
        - sender/receiver as separate args (not buried in context dict)
        - group concept (for broadcast/multicast)
        - task_id for TBAC governance
        
        Override to:
        - Validate sender/receiver authorization (TBAC)
        - Check group membership
        - Emit telemetry event with sender/receiver/group
        - Apply rate limiting per sender
        
        Args:
            sender: Sending agent ID
            receiver: Receiving agent ID (or "*" for broadcast, "group:name" for multicast)
            message: Message payload
            group: Optional group context (e.g., "sre-team", "data-analysts")
            task_id: Optional task context for TBAC enforcement
        
        Example:
            def pre_message_send(self, sender, receiver, message, group, task_id):
                # TBAC: Check if sender can message receiver in this task
                if task_id and hasattr(self, 'tbac'):
                    context = self.tbac.get_task_context(task_id)
                    if not self.tbac.check_agent_communication(sender, receiver, context):
                        raise TBACViolation(f\"{sender} cannot message {receiver} in task {task_id}\")
                
                # Emit telemetry (now we have sender/receiver/group)
                if hasattr(self, 'recorder'):
                    self.recorder.emit({
                        \"kind\": \"message_send\",
                        \"sender\": sender,
                        \"receiver\": receiver,
                        \"group\": group,
                        \"task_id\": task_id,
                        \"message_id\": message.get(\"msg_id\")
                    })
        """
        pass
    
    def post_message_send(
        self, 
        sender: str, 
        receiver: str, 
        message_id: str,
        success: bool,
        group: Optional[str] = None,
        task_id: Optional[str] = None
    ) -> None:
        """Hook called AFTER message sent (A2A-specific).
        
        Override to:
        - Audit successful sends
        - Log failures with sender/receiver
        - Update delivery metrics (latency, success rate)
        
        Args:
            sender: Sending agent ID
            receiver: Receiving agent ID
            message_id: Unique message identifier
            success: Whether send succeeded
            group: Optional group context
            task_id: Optional task context
        """
        pass
    
    def post_message_receive(
        self, 
        sender: str, 
        receiver: str, 
        message_id: str,
        group: Optional[str] = None,
        task_id: Optional[str] = None
    ) -> None:
        """Hook called AFTER message received (A2A-specific).
        
        CRITICAL: This tracks ACTUAL reception, not just logical send.
        Without this hook, we only know message was sent, not who received it.
        
        For A2A logical addressing (\"group:sre-team\"), this tells us which
        specific agent instance actually processed the message.
        
        Override to:
        - Track end-to-end message flow (send → receive confirmed)
        - Emit reception event with actual receiver
        - Calculate end-to-end latency
        - Audit message delivery for compliance
        
        Args:
            sender: Sending agent ID
            receiver: Receiving agent ID (ACTUAL recipient, not logical address)
            message_id: Unique message identifier
            group: Optional group context
            task_id: Optional task context
        
        Example:
            def post_message_receive(self, sender, receiver, message_id, group, task_id):
                # Now we know WHO actually received it
                if hasattr(self, 'recorder'):
                    self.recorder.emit({
                        \"kind\": \"message_receive\",
                        \"sender\": sender,
                        \"receiver\": receiver,  # Actual receiver, not \"*\" or \"group:name\"
                        \"message_id\": message_id,
                        \"group\": group,
                        \"task_id\": task_id
                    })
        """
        pass

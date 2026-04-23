"""MAS Ontology Extensions for A2A Communication and TBAC.

This module extends the MAS ontology with:
1. A2A message tracking (sender, receiver, group)
2. Task-Based Access Control (TBAC) fields
3. MAS governance context

Ontology Classes:
-----------------
- A2AMessageEvent: Inter-agent message with full provenance
- TaskContext: Task execution context for TBAC
- AgentGroup: Logical grouping for multicast/broadcast
- TBACPolicy: Task-based authorization rules


Integration:
------------
These classes map to OTel semantic conventions and MAS ontology RDF schema.

Example Usage:
--------------
```python
from mas.library.standard.plugins.obs_ontology import A2AMessageEvent, TaskContext, MASContext

# Define MAS Context
mas_ctx = MASContext(
    mas_id="medtrip",
    title="Medical Trip Assistant",
    intent="Coordinate medical logistics for patient release",
    version="1.0.0"
)

# Track A2A message with full context
msg_event = A2AMessageEvent(
    message_id="msg-123",
    sender="agent-L1",
    receiver="agent-L2",
    msg_type="REQUEST",
    group="sre-team",
    task_id="task-456",
    trace_id="trace-xyz"
)

# TBAC context
task_ctx = TaskContext(
    task_id="task-456",
    task_type="INCIDENT_RESPONSE",
    agent_id="agent-L1",
    initiator="user-alice",
    allowed_tools=["read_logs", "restart_service"],
    allowed_agents=["agent-L2", "agent-L3"]
)
```

Turtle Schema (for MAS ontology PR):
----------------------------------------
See ONTOLOGY_EXTENSIONS.md for full RDF schema.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set



@dataclass
class MASContext:
    """MAS System Context.
    
    Defines the overall scope and intent of the Multi-Agent System.
    This provides the high-level 'Why' for the system's existence,
    which is critical for:
    - Governance (is the system acting within its charter?)
    - Explanation (why was this MAS instantiated?)
    - User trust (clear title and intent)
    
    Fields:
    -------
    - mas_id: Unique system identifier (e.g., "medtrip-v1")
    - title: Human-readable title
    - intent: The overall goal/charter of the MAS
    - version: Semantic version
    """
    mas_id: str
    title: str
    intent: str
    version: str = "0.1.0"
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            "mas_id": self.mas_id,
            "title": self.title,
            "intent": self.intent,
            "version": self.version,
            "metadata": self.metadata
        }


class EventKind(Enum):
    """Event types for A2A communication."""
    MESSAGE_SEND = "message_send"               # Logical send initiated
    MESSAGE_SEND_COMPLETE = "message_send_complete"  # Send confirmed/failed
    MESSAGE_RECEIVE = "message_receive"         # Message actually received by agent


@dataclass
class A2AMessageEvent:
    """A2A message event with full provenance.
    
    Critical fields for observability:
    - sender/receiver: Who sent to whom (not buried in metadata)
    - group: Logical group context (for multicast/broadcast)
    - task_id: Task context for TBAC enforcement
    - trace_id: OpenTelemetry trace for distributed tracing
    
    Why this matters:
    -----------------
    Without sender/receiver/group tracking, we can only observe:
        "Agent sent message X"
    But NOT:
        "Agent A sent message X to Agent B in context of task T, B received it"
    
    This makes it impossible to:
    - Verify message delivery (send != receive)
    - Enforce TBAC (agent communication rules)
    - Audit inter-agent interactions for compliance
    - Debug message routing issues (broadcast/multicast)
    """
    message_id: str
    kind: EventKind
    sender: str
    receiver: str  # Actual receiver (not "*" or "group:X")
    msg_type: str  # REQUEST, RESPONSE, INFORM, QUERY, etc.
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    
    # Context fields (optional but recommended)
    group: Optional[str] = None  # Group context (e.g., "sre-team", "data-analysts")
    task_id: Optional[str] = None  # Task context for TBAC
    trace_id: Optional[str] = None  # OTel trace ID
    span_id: Optional[str] = None  # OTel span ID
    
    # Metadata
    content_type: Optional[str] = None  # e.g., "application/json"
    priority: Optional[str] = None  # LOW, NORMAL, HIGH, URGENT
    correlation_id: Optional[str] = None  # For request-response correlation
    in_reply_to: Optional[str] = None  # Original message ID (for responses)
    
    # Success tracking (for MESSAGE_SEND_COMPLETE)
    success: Optional[bool] = None
    error: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict for emission via EventRecorder."""
        return {
            "kind": self.kind.value,
            "message_id": self.message_id,
            "sender": self.sender,
            "receiver": self.receiver,
            "msg_type": self.msg_type,
            "timestamp": self.timestamp.isoformat(),
            "group": self.group,
            "task_id": self.task_id,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "content_type": self.content_type,
            "priority": self.priority,
            "correlation_id": self.correlation_id,
            "in_reply_to": self.in_reply_to,
            "success": self.success,
            "error": self.error
        }


@dataclass
class TaskContext:
    """Task execution context for TBAC.
    
    TBAC Key Principle:
    -------------------
    Task is the natural boundary for governance in MAS.
    Policies defined at task level (not just tool level) because:
    - Task = unit of work assigned to agent
    - Task has clear initiator, scope, allowed resources
    - Task boundary enables "why" questions ("agent did X in context of task Y")
    
    Fields:
    -------
    - task_id: Unique task identifier
    - task_type: READ_ONLY, WRITE, INCIDENT_RESPONSE, etc.
    - agent_id: Agent executing the task
    - initiator: Who requested the task (user or upstream agent)
    - allowed_tools: Tools permitted in this task scope
    - allowed_agents: Agents this task can communicate with
    - trace_id: OTel trace for observability
    - group: Agent group context
    """
    task_id: str
    task_type: str  # TaskType enum value
    agent_id: str
    initiator: str  # User ID or agent ID
    
    # Authorization scope
    allowed_tools: Set[str] = field(default_factory=set)
    allowed_agents: Set[str] = field(default_factory=set)
    
    # Context
    trace_id: Optional[str] = None
    group: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            "task_id": self.task_id,
            "task_type": self.task_type,
            "agent_id": self.agent_id,
            "initiator": self.initiator,
            "allowed_tools": list(self.allowed_tools),
            "allowed_agents": list(self.allowed_agents),
            "trace_id": self.trace_id,
            "group": self.group,
            "metadata": self.metadata
        }


@dataclass
class AgentGroup:
    """Logical agent group for multicast/broadcast.
    
    Use cases:
    ----------
    - Broadcast to all SRE agents: "group:sre-team"
    - Load balance requests to replicated service: "group:data-processor"
    - Role-based messaging: "group:admin"
    
    Fields:
    -------
    - group_id: Unique group identifier (e.g., "sre-team")
    - members: Current member agent IDs
    - strategy: "broadcast" (all), "round-robin" (one), "sticky" (session affinity)
    """
    group_id: str
    members: Set[str] = field(default_factory=set)
    strategy: str = "broadcast"  # broadcast | round-robin | sticky
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def add_member(self, agent_id: str) -> None:
        """Add agent to group."""
        self.members.add(agent_id)
    
    def remove_member(self, agent_id: str) -> None:
        """Remove agent from group."""
        self.members.discard(agent_id)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            "group_id": self.group_id,
            "members": list(self.members),
            "strategy": self.strategy,
            "metadata": self.metadata
        }


@dataclass
class TBACPolicy:
    """Task-Based Access Control policy.
    
    Example Policy:
    ---------------
    ```python
    policy = TBACPolicy(
        policy_id="incident-response-policy",
        allowed_task_types=["INCIDENT_RESPONSE"],
        allowed_tools=["read_logs", "restart_service", "page_oncall"],
        allowed_agents=["agent-L1", "agent-L2"],  # Can only message these agents
        required_role="sre"  # Agent must have SRE role
    )
    ```
    
    Enforcement Points:
    -------------------
    1. pre_task_start: Check if agent authorized for task type
    2. pre_tool_call: Check if tool allowed in task scope
    3. pre_message_send: Check if inter-agent communication allowed
    """
    policy_id: str
    allowed_task_types: List[str] = field(default_factory=list)
    allowed_tools: Set[str] = field(default_factory=set)
    allowed_agents: Set[str] = field(default_factory=set)
    required_role: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            "policy_id": self.policy_id,
            "allowed_task_types": self.allowed_task_types,
            "allowed_tools": list(self.allowed_tools),
            "allowed_agents": list(self.allowed_agents),
            "required_role": self.required_role
        }


# Helper functions for emission

def emit_message_send(
    recorder: Any,
    sender: str,
    receiver: str,
    message_id: str,
    msg_type: str,
    group: Optional[str] = None,
    task_id: Optional[str] = None,
    trace_id: Optional[str] = None
) -> None:
    """Emit message send event.
    
    Args:
        recorder: EventRecorder instance
        sender: Sending agent ID
        receiver: Receiving agent ID
        message_id: Unique message identifier
        msg_type: Message type (REQUEST, RESPONSE, etc.)
        group: Optional group context
        task_id: Optional task context
        trace_id: Optional OTel trace ID
    """
    event = A2AMessageEvent(
        message_id=message_id,
        kind=EventKind.MESSAGE_SEND,
        sender=sender,
        receiver=receiver,
        msg_type=msg_type,
        group=group,
        task_id=task_id,
        trace_id=trace_id
    )
    recorder.emit(event.to_dict())


def emit_message_receive(
    recorder: Any,
    sender: str,
    receiver: str,
    message_id: str,
    msg_type: str,
    group: Optional[str] = None,
    task_id: Optional[str] = None,
    trace_id: Optional[str] = None
) -> None:
    """Emit message receive event.
    
    CRITICAL: This tracks ACTUAL reception.
    
    Args:
        recorder: EventRecorder instance
        sender: Sending agent ID
        receiver: Receiving agent ID (ACTUAL receiver, not logical address)
        message_id: Unique message identifier
        msg_type: Message type
        group: Optional group context
        task_id: Optional task context
        trace_id: Optional OTel trace ID
    """
    event = A2AMessageEvent(
        message_id=message_id,
        kind=EventKind.MESSAGE_RECEIVE,
        sender=sender,
        receiver=receiver,  # Actual receiver (not "*" or "group:X")
        msg_type=msg_type,
        group=group,
        task_id=task_id,
        trace_id=trace_id
    )
    recorder.emit(event.to_dict())

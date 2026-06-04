"""GatewayContract — persistent agent lifecycle and channel routing.

The Gateway is the **L1 Infrastructure** contract that manages:
- Agent lifecycle (start, stop, restart, health)
- Channel binding (HTTP, WebSocket, CLI, Discord, Slack → agent sessions)
- Session routing (incoming message → correct agent session)
- Arrival policy (what happens when a message arrives to a busy agent)
- Cron scheduling (periodic heartbeat tasks)

Architecture (KG Layer Model)
-----------------------------
- **L1 Infrastructure**: resource mapping, durable execution, health
- Generalizes the existing ``chat_server.py`` + ``mas-lab demo`` into
  a formal contract boundary.

Relationship to existing code
-----------------------------
The Gateway UNIFIES existing pieces:

    chat_server.py      →  Channel adapter (HTTP/SSE)
    ChatContract        →  Session binding
    InMemoryChatServer  →  Agent message dispatch
    mas-lab demo        →  Gateway lifecycle management
    FileSessionStore    →  Session binding persistence
    DelegationContract  →  Inter-agent routing
    RoutingContract     →  Topology governance

Design principle
----------------
The gateway is a **deployment concern**, not a per-agent contract.
There is one gateway per MAS instance; it manages all agents in that
instance.

Channel adapters are pluggable.  Each adapter translates an external
protocol (HTTP, WebSocket, Discord API, etc.) into a normalized
``ChannelMessage`` that the gateway routes to the target agent session.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from .base import CapabilityContract, Cardinality
from .content_types import Content

# ---------------------------------------------------------------------------
# Channel message — normalised input from any adapter
# ---------------------------------------------------------------------------


@dataclass
class ChannelMessage:
    """Normalized message from an external channel.

    Any channel adapter (HTTP, WebSocket, Discord, etc.) converts its
    native format into a ChannelMessage before handing it to the gateway.
    """

    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    channel_type: str = ""  # "http", "websocket", "discord", "slack", "cli"
    channel_id: str = ""  # adapter-specific (e.g. Discord channel ID)
    sender_id: str = ""  # normalized user identity
    content: "Content" = ""  # str or List[ContentPart] for multimodal
    thread_id: str = ""  # for threaded conversations
    timestamp: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)
    attachments: List[Dict[str, Any]] = field(default_factory=list)  # raw attachments from channel


# ---------------------------------------------------------------------------
# Agent info — registered agent in the gateway
# ---------------------------------------------------------------------------


@dataclass
class AgentInfo:
    """Registered agent in the gateway."""

    agent_id: str = ""
    status: str = "stopped"  # stopped, starting, running, error
    config: Dict[str, Any] = field(default_factory=dict)
    registered_at: float = field(default_factory=time.time)
    session_count: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Arrival policy — what happens when a message arrives to a busy agent
# ---------------------------------------------------------------------------


class ArrivalPolicy(str, Enum):
    """Policy for handling incoming messages when agent is busy."""

    QUEUE = "queue"  # Queue the message, process after current task
    INTERRUPT = "interrupt"  # Interrupt current task, handle new message
    REJECT = "reject"  # Reject the message (return busy status)
    MERGE = "merge"  # Merge into current context


# ---------------------------------------------------------------------------
# Channel adapter — abstract interface for external channels
# ---------------------------------------------------------------------------


@dataclass
class ChannelBinding:
    """Binds a channel identity to an agent session."""

    channel_type: str
    channel_id: str
    sender_id: str
    agent_id: str
    session_id: str
    thread_id: str = ""
    created_at: float = field(default_factory=time.time)
    # CP7: stable session key for policy evaluation
    session_key: str = ""


# ---------------------------------------------------------------------------
# GatewayContract — the formal boundary
# ---------------------------------------------------------------------------


class GatewayContract(CapabilityContract):
    """Persistent agent lifecycle and channel routing contract.

    The gateway is a **deployment-level** contract.  There is one per
    MAS instance.  It manages all agents, channels, and sessions.

    Implementations
    ---------------
    - ``LocalGateway`` — in-process gateway for local/demo use
    - (future) ``DistributedGateway`` — multi-process with Redis/Postgres
    """

    contract_id = "gateway"
    cardinality = Cardinality.AT_MOST_ONE

    # -- Agent lifecycle --

    def register_agent(
        self, agent_id: str, config: Dict[str, Any]
    ) -> AgentInfo:
        """Register an agent with the gateway.

        The agent is not started — it is registered for lifecycle
        management.
        """
        raise NotImplementedError

    def start_agent(self, agent_id: str) -> AgentInfo:
        """Start a registered agent."""
        raise NotImplementedError

    def stop_agent(self, agent_id: str) -> AgentInfo:
        """Stop a running agent (graceful shutdown)."""
        raise NotImplementedError

    def list_agents(self) -> List[AgentInfo]:
        """Return all registered agents with their status."""
        raise NotImplementedError

    def get_agent(self, agent_id: str) -> Optional[AgentInfo]:
        """Return info for a specific agent, or None."""
        raise NotImplementedError

    # -- Message routing --

    def route_message(self, message: ChannelMessage) -> Dict[str, Any]:
        """Route an incoming channel message to the correct agent.

        Steps:
        1. Resolve channel binding (channel_id + sender_id → agent session)
        2. Check arrival policy (busy agent handling)
        3. Dispatch to agent's handle_task()
        4. Return response

        Returns a dict with at least ``{"response": str, "agent_id": str}``.
        """
        raise NotImplementedError

    # -- Session binding --

    def bind_session(
        self,
        channel_type: str,
        channel_id: str,
        sender_id: str,
        agent_id: str,
        thread_id: str = "",
    ) -> ChannelBinding:
        """Bind a channel identity to an agent session.

        Creates or retrieves the session for this channel+sender+agent
        combination.
        """
        raise NotImplementedError

    def resolve_binding(
        self,
        channel_type: str,
        channel_id: str,
        sender_id: str,
        thread_id: str = "",
    ) -> Optional[ChannelBinding]:
        """Look up existing binding for a channel identity."""
        raise NotImplementedError

    # -- Arrival policy --

    def set_arrival_policy(
        self, agent_id: str, policy: ArrivalPolicy
    ) -> None:
        """Set the arrival policy for an agent."""
        raise NotImplementedError

    # -- Cron --

    def schedule_task(
        self,
        agent_id: str,
        cron_expr: str,
        task: str,
        task_id: Optional[str] = None,
    ) -> str:
        """Schedule a periodic task for an agent.

        Returns the task_id.
        """
        raise NotImplementedError

    def cancel_task(self, task_id: str) -> bool:
        """Cancel a scheduled task.  Returns True if found and cancelled."""
        raise NotImplementedError

    # -- Channel adapters --

    def register_channel_adapter(
        self,
        channel_type: str,
        adapter: Any,
    ) -> None:
        """Register a channel adapter (HTTP, WebSocket, Discord, etc.)."""
        raise NotImplementedError

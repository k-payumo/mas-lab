"""Transport Plugins - Agent Communication Backends.

This demonstrates the correct architecture:
- Transport is a PLUGIN, not hard-coded in MasRuntime
- Different transport backends (local, HTTP, gRPC) swap via registry
- Transport selection happens via plugin composition, not constructor params
  
Available Plugins:
- LocalTransportPlugin: In-process communication (dev/testing)
- SLIMTransportPlugin: Semantic Layer for Inter-agent Messaging
- HTTPTransportPlugin: HTTP/REST communication (distributed)
- GRPCTransportPlugin: gRPC communication (high-performance)
- MailboxTransportPlugin: Async message queuing
"""

import json
from typing import TYPE_CHECKING, Any, Dict, Optional
from urllib import request as urllib_request

from ..core_plugins import BasePlugin

if TYPE_CHECKING:
    from mas.runtime.runtime import AgentRuntime


class TransportPlugin(BasePlugin):
    """Base transport abstraction."""
    
    transport_protocol: str = "unknown"
    
    def send_via_transport(
        self,
        destination: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Send data via transport protocol.
        
        Args:
            destination: Destination identifier
            payload: Data to send
        
        Returns:
            Response from destination
        """
        raise NotImplementedError


class LocalTransportPlugin(TransportPlugin):
    """Local in-process transport for development/testing.
    
    Replaces L4LocalTransport in MasRuntime. Routes tasks to local agent
    instances via direct method calls (no network).
    
    Architecture:
    - Injected via MasRuntime during _build_agents()
    - Agent discovery via attach_mas(agents_registry)
    - Compatible with TransportPlugin interface (send_via_transport)
    - Adds convenience methods: send() and send_async()
    
    Example:
        transport = LocalTransportPlugin()
        transport.attach_mas(mas.agents)  # Called by MasRuntime
        result = transport.send("agent_L2", {"command": "process"})
    """
    
    transport_protocol: str = "local"
    
    def __init__(self):
        super().__init__()
        self.agents: Dict[str, "AgentRuntime"] = {}
    
    def attach_mas(self, agents: Dict[str, "AgentRuntime"]) -> None:
        """Attach MAS agent registry for routing.
        
        Called by MasRuntime after agent instantiation.
        
        Args:
            agents: Registry of agent_id -> AgentRuntime instances
        """
        self.agents = agents
    
    def send(self, target_agent: str, task: Dict[str, Any]) -> Dict[str, Any]:
        """Send task to local agent (sync).
        
        Args:
            target_agent: Agent ID (e.g., "agent_L2")
            task: Task payload
        
        Returns:
            Agent response
        
        Raises:
            KeyError: If target agent not found
        """
        if target_agent not in self.agents:
            raise KeyError(f"Agent {target_agent} not found in registry")
        
        agent = self.agents[target_agent]
        return agent.handle_task(task)
    
    async def send_async(
        self,
        target_agent: str,
        task: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Send task to local agent (async).

        Uses ``asyncio.to_thread()`` so the sync ``handle_task()`` runs on
        a thread-pool worker without blocking the event loop.

        Args:
            target_agent: Agent ID
            task: Task payload

        Returns:
            Agent response
        """
        import asyncio
        return await asyncio.to_thread(self.send, target_agent, task)
    
    def send_via_transport(
        self,
        destination: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """TransportPlugin interface compatibility.
        
        Maps send_via_transport → send() for protocol consistency.
        """
        return self.send(destination, payload)


class SLIMTransportPlugin(TransportPlugin):
    """SLIM (Semantic Layer for Inter-agent Messaging) transport.
    
    Adds semantic metadata layer on top of A2A communication.
    """
    
    transport_protocol: str = "slim"
    
    def __init__(
        self,
        a2a_plugin: Optional[Any] = None,
        ontologies: Optional[list] = None,
    ):
        """Initialize SLIM transport.
        
        Args:
            a2a_plugin: Underlying A2A plugin
            ontologies: List of ontology URIs
        """
        self.a2a_plugin = a2a_plugin
        self.ontologies = ontologies or []
    
    async def send_via_transport(
        self,
        destination: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Send via SLIM protocol.
        
        Args:
            destination: Agent ID
            payload: Message payload
        
        Returns:
            Response from agent
        """
        if not self.a2a_plugin:
            raise RuntimeError(
                "SLIM requires A2A plugin. "
                "Initialize with a2a_plugin parameter."
            )
        
        # Enrich payload with SLIM metadata
        slim_payload = {
            "protocol": "slim",
            "version": "1.0",
            "semantic_type": payload.get("type", "message"),
            "ontology": self.ontologies,
            "content": payload,
        }
        
        # Use A2A as underlying transport
        response = await self.a2a_plugin.send_message(
            recipient=destination,
            content=slim_payload,
        )
        
        return response


# GRPCTransportPlugin, HybridTransportPlugin, and GRPCAgentServer are
# implemented in tp_grpc.py (requires grpcio + generated stubs).
# They are re-exported here for convenience.
try:
    from .tp_grpc import (  # noqa: F401
        GRPCAgentServer,
        GRPCTransportPlugin,
        HybridTransportPlugin,
    )
except Exception:
    # grpcio not installed or stubs not generated — stubs only available
    # after `uv pip install grpcio` and proto compilation.
    class GRPCTransportPlugin(TransportPlugin):  # type: ignore[no-redef]
        """Stub: install grpcio and generate proto stubs to use the real implementation."""
        transport_protocol: str = "grpc"

        def send_via_transport(self, destination: str, payload: Dict[str, Any]) -> Dict[str, Any]:
            raise ImportError(
                "GRPCTransportPlugin requires grpcio.  "
                "Run: uv pip install grpcio  then generate stubs — see "
                "mas/runtime/proto/agent_runtime.proto for instructions."
            )


class HTTPTransportPlugin(TransportPlugin):
    """HTTP/REST transport for web-based communication."""
    
    transport_protocol: str = "http"
    
    def __init__(self, timeout: float = 30.0):
        """Initialize HTTP transport.
        
        Args:
            timeout: Request timeout in seconds
        """
        self.timeout = timeout
    
    def send_via_transport(
        self,
        destination: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Send via HTTP/REST.
        
        Args:
            destination: HTTP URL
            payload: JSON payload
        
        Returns:
            JSON response
        """
        req = urllib_request.Request(
            destination,
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        
        with urllib_request.urlopen(req, timeout=self.timeout) as response:
            result = json.loads(response.read().decode())
        
        return result


class MailboxTransportPlugin(TransportPlugin):
    """Mailbox transport for async message queuing.
    
    Messages stored in mailbox, retrieved later.
    """
    
    transport_protocol: str = "mailbox"
    
    def __init__(self):
        """Initialize mailbox transport."""
        self._mailboxes: Dict[str, list] = {}
    
    def send_via_transport(
        self,
        destination: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Send to mailbox (async, no response).
        
        Args:
            destination: Mailbox ID
            payload: Message payload
        
        Returns:
            Acknowledgment
        """
        if destination not in self._mailboxes:
            self._mailboxes[destination] = []
        
        self._mailboxes[destination].append(payload)
        
        return {
            "status": "queued",
            "mailbox": destination,
            "queue_size": len(self._mailboxes[destination]),
        }
    
    def retrieve_messages(
        self,
        mailbox: str,
        limit: Optional[int] = None,
    ) -> list:
        """Retrieve messages from mailbox.
        
        Args:
            mailbox: Mailbox ID
            limit: Max messages to retrieve
        
        Returns:
            List of messages
        """
        if mailbox not in self._mailboxes:
            return []
        
        messages = self._mailboxes[mailbox]
        
        if limit:
            result = messages[:limit]
            self._mailboxes[mailbox] = messages[limit:]
        else:
            result = messages
            self._mailboxes[mailbox] = []
        
        return result

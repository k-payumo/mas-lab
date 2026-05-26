"""gRPC transport for agent-runtime — Phase 1 implementation.

Provides:
- ``GRPCTransportPlugin``   — client side; replaces ``LocalTransportPlugin``
                              when agents run in separate processes.
- ``GRPCAgentServer``       — server side; wraps an ``AgentRuntime`` and
                              exposes it over gRPC so remote kernels can
                              call it.
- ``HybridTransportPlugin`` — routes calls locally (in-process) or via gRPC
                              depending on which agents are registered as
                              local vs remote.  This is the recommended
                              plugin during a phased migration: local agents
                              have zero overhead, remote agents are isolated.

PREREQUISITES
─────────────
1. Install grpc dependencies (once, into the workspace venv):

       uv pip install grpcio grpcio-tools

2. Generate the Python stubs from the proto file (from workspace root):

       python -m grpc_tools.protoc \\
         -I agent-runtime/src/mas/runtime/proto \\
         --python_out=agent-runtime/src/mas/runtime/proto \\
         --grpc_python_out=agent-runtime/src/mas/runtime/proto \\
         agent-runtime/src/mas/runtime/proto/agent_runtime.proto

3. The generated files (agent_runtime_pb2.py, agent_runtime_pb2_grpc.py)
   must be present in the proto/ package before importing this module.

USAGE — client (GRPCTransportPlugin)
──────────────────────────────────────
    from mas.library.standard.plugins.transport.grpc import GRPCTransportPlugin

    # Each agent runs its GRPCAgentServer on a Unix socket.
    transport = GRPCTransportPlugin(addresses={
        "sre":   "unix:///tmp/mas/sre.sock",
        "comms": "unix:///tmp/mas/comms.sock",
    })

    # Use exactly like LocalTransportPlugin:
    result = transport.send("sre", {"prompt": "P99 latency spiked"})

USAGE — server (GRPCAgentServer)
──────────────────────────────────
    from mas.library.standard.plugins.transport.grpc import GRPCAgentServer
    from mas.runtime.runtime import MasRuntime

    runtime = MasRuntime(config, config_path, flavour=flavour)
    agent = runtime.agents["sre"]

    server = GRPCAgentServer(agent=agent, address="unix:///tmp/mas/sre.sock")
    server.start()          # non-blocking; runs in a background thread
    # ... do stuff ...
    server.stop()

USAGE — hybrid (HybridTransportPlugin)
────────────────────────────────────────
Replace LocalTransportPlugin with HybridTransportPlugin in MasRuntime to get
process isolation for specific agents without migrating everything at once:

    transport = HybridTransportPlugin()
    transport.attach_mas(all_local_agents)        # in-process agents
    transport.register_remote("risk", "unix:///tmp/mas/risk.sock")
    # "risk" agent is now isolated; all others remain in-process.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent import futures
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional

from .local import TransportPlugin

if TYPE_CHECKING:
    from mas.runtime.runtime import AgentRuntime

logger = logging.getLogger(__name__)

# Version broadcast in Ping responses so the kernel can detect stale processes.
_SERVER_VERSION = "0.1.0"


# ---------------------------------------------------------------------------
# Lazy import helpers for generated protobuf stubs
# ---------------------------------------------------------------------------

def _import_grpc():
    """Import grpc with a helpful error if not installed."""
    try:
        import grpc
        return grpc
    except ImportError as exc:
        raise ImportError(
            "grpcio is required for GRPCTransportPlugin. "
            "Install it with: uv pip install grpcio"
        ) from exc


def _import_stubs():
    """Import the generated proto stubs with a helpful generation hint."""
    try:
        from mas.runtime.proto import agent_runtime_pb2, agent_runtime_pb2_grpc
        return agent_runtime_pb2, agent_runtime_pb2_grpc
    except ImportError as exc:
        raise ImportError(
            "Generated gRPC stubs not found. "
            "Run the following command from the workspace root to generate them:\n\n"
            "    python -m grpc_tools.protoc \\\n"
            "        -I agent-runtime/src/mas/runtime/proto \\\n"
            "        --python_out=agent-runtime/src/mas/runtime/proto \\\n"
            "        --grpc_python_out=agent-runtime/src/mas/runtime/proto \\\n"
            "        agent-runtime/src/mas/runtime/proto/agent_runtime.proto\n\n"
            "Install grpcio-tools first: uv pip install grpcio-tools"
        ) from exc


# ---------------------------------------------------------------------------
# Server side: GRPCAgentServer
# ---------------------------------------------------------------------------

class _TaskServicer:
    """Implements the TaskService gRPC servicer for a single AgentRuntime.

    One instance serves exactly one agent.  All task handling is synchronous
    and delegated to ``agent.handle_task()``.  The gRPC server runs the
    servicer in a thread pool (see ``GRPCAgentServer``).
    """

    def __init__(self, agent: "AgentRuntime") -> None:
        self._agent = agent
        self._agent_id: str = getattr(agent, "agent_id", "unknown")

    def HandleTask(self, request: Any, context: Any) -> Any:
        """Handle an incoming TaskRequest; return a TaskResponse."""
        pb2, _ = _import_stubs()
        t0 = time.monotonic()
        try:
            task = json.loads(request.payload_json)
            result = self._agent.handle_task(task)
            duration_ms = int((time.monotonic() - t0) * 1000)
            return pb2.TaskResponse(
                payload_json=json.dumps(result),
                duration_ms=duration_ms,
            )
        except Exception as exc:
            logger.exception("GRPCAgentServer: handle_task failed for agent=%s", self._agent_id)
            duration_ms = int((time.monotonic() - t0) * 1000)
            return pb2.TaskResponse(
                error=str(exc),
                duration_ms=duration_ms,
            )

    def Ping(self, request: Any, context: Any) -> Any:
        pb2, _ = _import_stubs()
        return pb2.PingResponse(
            agent_id=self._agent_id,
            version=_SERVER_VERSION,
        )


class GRPCAgentServer:
    """Serves a single ``AgentRuntime`` over gRPC.

    Typical usage::

        server = GRPCAgentServer(agent=runtime.agents["sre"],
                                 address="unix:///tmp/mas/sre.sock")
        server.start()
        # ...
        server.stop()

    The server runs in a background thread pool — ``start()`` is non-blocking.
    Call ``wait_for_termination()`` to block until the server stops.

    Address formats:
    - Unix socket:  ``"unix:///tmp/mas/sre.sock"``
    - TCP:          ``"[::]:50051"`` or ``"localhost:50051"``
    - TLS:          pass ``credentials`` kwarg (see grpc docs)
    """

    def __init__(
        self,
        agent: "AgentRuntime",
        address: str,
        max_workers: int = 4,
        credentials: Optional[Any] = None,
    ) -> None:
        self._agent = agent
        self._address = address
        self._max_workers = max_workers
        self._credentials = credentials
        self._server: Optional[Any] = None

    def start(self) -> None:
        """Start the gRPC server (non-blocking)."""
        grpc = _import_grpc()
        pb2, pb2_grpc = _import_stubs()

        self._server = grpc.server(
            futures.ThreadPoolExecutor(max_workers=self._max_workers),
            options=[
                ("grpc.max_receive_message_length", 64 * 1024 * 1024),  # 64 MB
                ("grpc.max_send_message_length", 64 * 1024 * 1024),
            ],
        )

        servicer = _TaskServicer(self._agent)
        pb2_grpc.add_TaskServiceServicer_to_server(servicer, self._server)

        if self._credentials:
            self._server.add_secure_port(self._address, self._credentials)
        else:
            self._server.add_insecure_port(self._address)

        # Clean up a stale socket file if present (Unix sockets only).
        if self._address.startswith("unix://"):
            socket_path = Path(self._address.replace("unix://", "", 1))
            socket_path.parent.mkdir(parents=True, exist_ok=True)
            if socket_path.exists():
                socket_path.unlink()

        self._server.start()
        agent_id = getattr(self._agent, "agent_id", "?")
        logger.info("GRPCAgentServer: agent=%s listening on %s", agent_id, self._address)

    def stop(self, grace: float = 2.0) -> None:
        """Stop the server, waiting up to ``grace`` seconds for in-flight RPCs."""
        if self._server is not None:
            self._server.stop(grace)
            logger.info("GRPCAgentServer: stopped (address=%s)", self._address)

    def wait_for_termination(self) -> None:
        """Block until the server is stopped."""
        if self._server is not None:
            self._server.wait_for_termination()


# ---------------------------------------------------------------------------
# Client side: GRPCTransportPlugin
# ---------------------------------------------------------------------------

class GRPCTransportPlugin(TransportPlugin):
    """gRPC transport plugin — drop-in replacement for LocalTransportPlugin.

    Each agent's gRPC server is addressed by a socket/host string.  Channels
    are created lazily on the first ``send()`` call and cached for reuse.

    Example::

        transport = GRPCTransportPlugin(addresses={
            "sre":   "unix:///tmp/mas/sre.sock",
            "comms": "unix:///tmp/mas/comms.sock",
        })

        # Same interface as LocalTransportPlugin:
        result = transport.send("sre", {"prompt": "..."})

    The plugin satisfies the ``TransportContract`` interface — use it
    anywhere ``LocalTransportPlugin`` is used today.
    """

    transport_protocol: str = "grpc"

    def __init__(
        self,
        addresses: Optional[Dict[str, str]] = None,
        timeout: float = 30.0,
        credentials: Optional[Any] = None,
    ) -> None:
        """
        Args:
            addresses: Mapping of agent_id → gRPC address.
                       Addresses can be Unix socket paths ("unix:///tmp/mas/x.sock")
                       or TCP endpoints ("host:port").
            timeout:   RPC deadline in seconds.
            credentials: Optional ``grpc.ChannelCredentials`` for TLS.
        """
        super().__init__()
        self._addresses: Dict[str, str] = addresses or {}
        self._timeout = timeout
        self._credentials = credentials
        self._channels: Dict[str, Any] = {}   # agent_id -> grpc.Channel
        self._stubs: Dict[str, Any] = {}      # agent_id -> TaskServiceStub

    def register_agent(self, agent_id: str, address: str) -> None:
        """Register (or update) the address for an agent.
        
        Safe to call after construction.  Closes an existing channel if the
        address changes.
        """
        if self._addresses.get(agent_id) != address:
            self._close_channel(agent_id)
        self._addresses[agent_id] = address

    def attach_mas(self, agents: Dict[str, Any]) -> None:
        """``LocalTransportPlugin`` compatibility shim.

        When ``MasRuntime`` calls ``attach_mas(agents)`` at startup, this
        plugin ignores the in-process agent dict — it routes via gRPC only.
        Use ``HybridTransportPlugin`` if you want to mix in-process and
        remote agents.
        """
        logger.debug(
            "GRPCTransportPlugin.attach_mas() called with %d agents — "
            "in-process agents are ignored; routing is via gRPC addresses only.",
            len(agents),
        )

    def send(self, target_agent: str, task: Dict[str, Any]) -> Dict[str, Any]:
        """Send a task to a remote agent and return its response.

        Args:
            target_agent: Agent ID.
            task:         Task dict (same dict ``LocalTransportPlugin.send`` takes).

        Returns:
            Response dict from the remote agent.

        Raises:
            KeyError:    If no address is registered for ``target_agent``.
            RuntimeError: If the remote agent returns an error.
        """
        if target_agent not in self._addresses:
            raise KeyError(
                f"No gRPC address registered for agent '{target_agent}'. "
                f"Known agents: {sorted(self._addresses)}"
            )

        stub = self._get_stub(target_agent)
        pb2, _ = _import_stubs()

        run_id = os.environ.get("MAS_RUN_ID", "")
        caller_id = os.environ.get("MAS_CALLER_AGENT_ID", "")

        request = pb2.TaskRequest(
            agent_id=target_agent,
            payload_json=json.dumps(task),
            run_id=run_id,
            caller_agent_id=caller_id,
        )

        t0 = time.monotonic()
        try:
            response = stub.HandleTask(request, timeout=self._timeout)
        except Exception as exc:
            logger.error(
                "GRPCTransportPlugin: RPC failed for agent=%s: %s", target_agent, exc
            )
            raise RuntimeError(
                f"gRPC call to agent '{target_agent}' failed: {exc}"
            ) from exc

        if response.error:
            raise RuntimeError(
                f"Remote agent '{target_agent}' returned an error: {response.error}"
            )

        logger.debug(
            "GRPCTransportPlugin: agent=%s rpc_ms=%d",
            target_agent,
            response.duration_ms or int((time.monotonic() - t0) * 1000),
        )
        return json.loads(response.payload_json)

    def send_via_transport(
        self,
        destination: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """``TransportPlugin`` interface compatibility — delegates to ``send``."""
        return self.send(destination, payload)

    def ping(self, agent_id: str) -> bool:
        """Return True if the remote agent process is alive and responsive."""
        if agent_id not in self._addresses:
            return False
        try:
            stub = self._get_stub(agent_id)
            pb2, _ = _import_stubs()
            stub.Ping(pb2.PingRequest(agent_id=agent_id), timeout=2.0)
            return True
        except Exception:
            return False

    def close(self) -> None:
        """Close all open gRPC channels."""
        for agent_id in list(self._channels):
            self._close_channel(agent_id)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_stub(self, agent_id: str) -> Any:
        """Return a cached stub for ``agent_id``, creating it if needed."""
        if agent_id not in self._stubs:
            grpc = _import_grpc()
            _, pb2_grpc = _import_stubs()
            address = self._addresses[agent_id]
            if self._credentials:
                channel = grpc.secure_channel(address, self._credentials)
            else:
                channel = grpc.insecure_channel(
                    address,
                    options=[
                        ("grpc.max_receive_message_length", 64 * 1024 * 1024),
                        ("grpc.max_send_message_length", 64 * 1024 * 1024),
                    ],
                )
            self._channels[agent_id] = channel
            self._stubs[agent_id] = pb2_grpc.TaskServiceStub(channel)
        return self._stubs[agent_id]

    def _close_channel(self, agent_id: str) -> None:
        if agent_id in self._channels:
            self._channels.pop(agent_id).close()
            self._stubs.pop(agent_id, None)


# ---------------------------------------------------------------------------
# HybridTransportPlugin
# ---------------------------------------------------------------------------

class HybridTransportPlugin(TransportPlugin):
    """Routes tasks locally (in-process) or via gRPC, per agent.

    This is the recommended transport during a phased migration from a single
    Python process to a Rust/certified kernel with isolated plugin processes.

    Local agents (registered via ``attach_mas()``) are called with zero
    overhead — no serialisation, no network.

    Remote agents (registered via ``register_remote()``) are reached via
    gRPC over a Unix socket or TCP endpoint.

    Example — isolate the "risk" agent while keeping others in-process::

        transport = HybridTransportPlugin()
        transport.attach_mas(runtime.agents)          # all agents start local
        transport.register_remote("risk",             # migrate "risk" to gRPC
                                  "unix:///tmp/mas/risk.sock")
        # "risk" agent process must be started separately (GRPCAgentServer).

    Example — fully remote (pure gRPC, no local agents)::

        transport = HybridTransportPlugin()
        transport.register_remote("sre",   "unix:///tmp/mas/sre.sock")
        transport.register_remote("comms", "unix:///tmp/mas/comms.sock")
    """

    transport_protocol: str = "hybrid"

    def __init__(self, timeout: float = 30.0) -> None:
        super().__init__()
        self._local_agents: Dict[str, Any] = {}
        self._grpc: GRPCTransportPlugin = GRPCTransportPlugin(timeout=timeout)

    def attach_mas(self, agents: Dict[str, Any]) -> None:
        """Register all agents as local (in-process).  Called by MasRuntime."""
        self._local_agents.update(agents)

    def register_remote(self, agent_id: str, address: str) -> None:
        """Migrate an agent from in-process to remote gRPC.

        The agent is removed from the local registry and added to the gRPC
        registry.  Subsequent ``send()`` calls for this agent will go via gRPC.

        Args:
            agent_id: Agent to migrate.
            address:  gRPC address (e.g. ``"unix:///tmp/mas/sre.sock"``).
        """
        self._local_agents.pop(agent_id, None)
        self._grpc.register_agent(agent_id, address)

    def send(self, target_agent: str, task: Dict[str, Any]) -> Dict[str, Any]:
        """Route to local or gRPC transport based on registration."""
        if target_agent in self._local_agents:
            return self._local_agents[target_agent].handle_task(task)
        return self._grpc.send(target_agent, task)

    def send_via_transport(
        self,
        destination: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        return self.send(destination, payload)

    def ping(self, agent_id: str) -> bool:
        """True if the agent is reachable (local agents always return True)."""
        if agent_id in self._local_agents:
            return True
        return self._grpc.ping(agent_id)

    def close(self) -> None:
        """Close all gRPC channels."""
        self._grpc.close()

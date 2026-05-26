"""Plugin HTTP Server — isolated HTTP endpoint exposure for agent-runtime.

Provides :class:`AgentHTTPServerPlugin` (TypeA), which runs a lightweight
``ThreadingHTTPServer`` in a daemon thread.  Other plugins register endpoint
handlers by calling :meth:`AgentHTTPServerPlugin.register`.

Design principles
-----------------
* **Isolation** — this file imports only stdlib + contract layer.  No imports
  from ``runtime``, ``builder``, ``cli``, or any other runtime subsystem.
* **Minimal** — stdlib ``http.server`` only; no third-party HTTP framework.
* **Extensible** — any plugin can call ``http_plugin.register(method, path,
  handler)`` during ``attach_agent``.  The handler signature is::

      Handler = Callable[[RequestInfo], Tuple[int, dict]]

  where ``RequestInfo`` is a plain dict with keys:
  ``method``, ``path``, ``headers`` (dict), ``body`` (dict | None).

* **Ordered discovery** — when :meth:`AgentHTTPServerPlugin.attach_agent` is
  called, it tries to call ``register_endpoints(self)`` on every already-
  attached plugin that implements the method.  Plugins attached later do
  the same in reverse: in their own ``attach_agent`` they look for a
  pre-attached ``AgentHTTPServerPlugin`` and call
  ``http_plugin.register(...)`` directly.

Typical wiring (in CLI)
-----------------------
::

    # Build agent from manifest
    agent = builder.build()

    # Find or wire the HTTP server plugin
    http_plugin = agent.plugins.get_plugin_instance(AgentHTTPServerPlugin)
    if http_plugin:
        for p in agent.plugins.get_plugins():
            if hasattr(p.instance, "register_endpoints"):
                p.instance.register_endpoints(http_plugin)
        http_plugin.start()
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, ClassVar, Dict, List, Optional, Tuple

from mas.runtime.contracts.base import BasePlugin  # L4→L3 ✓

from .core_plugins import TypeAPlugin  # L4→L4 ✓

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

# A handler receives a RequestInfo dict and returns (http_status, response_body).
RequestInfo = Dict[str, Any]
Handler = Callable[[RequestInfo], Tuple[int, Dict[str, Any]]]


# ---------------------------------------------------------------------------
# Internal endpoint registry (thread-safe)
# ---------------------------------------------------------------------------

class _EndpointRegistry:
    """Thread-safe map of (METHOD, path) → Handler."""

    def __init__(self) -> None:
        self._routes: Dict[Tuple[str, str], Handler] = {}
        self._lock = threading.Lock()

    def register(self, method: str, path: str, handler: Handler) -> None:
        """Register *handler* for ``METHOD path``."""
        key = (method.upper(), path)
        with self._lock:
            self._routes[key] = handler
        logger.debug("AgentHTTP: registered %s %s", method.upper(), path)

    def registered_paths(self) -> List[Tuple[str, str]]:
        """Return a snapshot of registered (method, path) pairs."""
        with self._lock:
            return list(self._routes.keys())

    def dispatch(
        self, method: str, path: str, request: RequestInfo
    ) -> Tuple[int, Dict[str, Any]]:
        """Dispatch *request* to the matching handler.

        Returns ``(404, {"error": "not_found"})`` when no handler matches.
        """
        key = (method.upper(), path)
        with self._lock:
            handler = self._routes.get(key)
        if handler is None:
            return 404, {"error": "not_found", "path": path}
        try:
            return handler(request)
        except Exception as exc:
            logger.exception("Handler error for %s %s", method, path)
            return 500, {"error": str(exc)}


# ---------------------------------------------------------------------------
# HTTP request handler (stdlib BaseHTTPRequestHandler)
# ---------------------------------------------------------------------------

class _AgentRequestHandler(BaseHTTPRequestHandler):
    """Dispatches incoming HTTP requests to registered plugin handlers."""

    # Set to an _EndpointRegistry instance by AgentHTTPServerPlugin before start
    registry: _EndpointRegistry

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A002
        logger.debug("AgentHTTP: %s", fmt % args)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(length) if length else b""

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        data = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self) -> None:
        raw = self._read_body()
        try:
            body: Any = json.loads(raw) if raw else None
        except ValueError:
            body = None
        request: RequestInfo = {
            "method": self.command,
            "path": self.path,
            "headers": dict(self.headers),
            "body": body,
        }
        status, response = self.registry.dispatch(self.command, self.path, request)
        self._send_json(status, response)

    def do_GET(self) -> None:   # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def do_PUT(self) -> None:   # noqa: N802
        self._handle()


# ---------------------------------------------------------------------------
# Plugin
# ---------------------------------------------------------------------------

class AgentHTTPServerPlugin(TypeAPlugin):
    """TypeA plugin — runs a lightweight HTTP server for agent endpoint exposure.

    Other plugins register endpoints during ``attach_agent`` (or whenever the
    agent card or OASF spec becomes available) by calling::

        http = agent.plugins.get_plugin_instance(AgentHTTPServerPlugin)
        if http:
            http.register("GET", "/my-path", my_handler)

    The server is started by calling :meth:`start` (done by the CLI when the
    ``--serve-oasf`` flag is set).  It runs in a background daemon thread and
    does not block the agent loop.

    A built-in ``GET /health`` endpoint is always registered.

    Attributes
    ----------
    host : str
        Bind address (default ``"0.0.0.0"``).
    port : int
        Listen port (default ``8080``).
    """

    plugin_id: ClassVar[str] = "agent_http_server@v1"
    implements: ClassVar[List[str]] = ["http_server"]

    def __init__(self, host: str = "0.0.0.0", port: int = 8080) -> None:
        super().__init__()
        self.host = host
        self.port = port
        self._registry = _EndpointRegistry()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

        # Built-in health check — always available
        self._registry.register("GET", "/health", self._handle_health)

    # ------------------------------------------------------------------
    # Public API — called by other plugins
    # ------------------------------------------------------------------

    def register(self, method: str, path: str, handler: Handler) -> None:
        """Register a plugin endpoint.

        Parameters
        ----------
        method:
            HTTP verb (``"GET"``, ``"POST"``, …).
        path:
            URL path, e.g. ``"/oasf"`` or ``"/.well-known/agent-card"``.
        handler:
            Callable accepting a :data:`RequestInfo` dict and returning
            ``(http_status: int, response_body: dict)``.
        """
        self._registry.register(method, path, handler)

    def registered_paths(self) -> List[Tuple[str, str]]:
        """Return a list of all registered ``(method, path)`` pairs."""
        return self._registry.registered_paths()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def attach_agent(self, agent: Any) -> None:
        """Attach to agent and auto-wire any already-attached endpoint providers."""
        super().attach_agent(agent)
        # Discover plugins that were attached before us and can register endpoints.
        plugins_collection = getattr(agent, "plugins", None)
        if plugins_collection is not None:
            for entry in plugins_collection.get_plugins():
                instance = getattr(entry, "instance", entry)
                if hasattr(instance, "register_endpoints") and instance is not self:
                    try:
                        instance.register_endpoints(self)
                    except Exception:
                        logger.debug(
                            "register_endpoints failed for %s", instance.__class__.__name__
                        )

    def start(self) -> None:
        """Start the HTTP server in a background daemon thread.

        Safe to call multiple times — subsequent calls are no-ops.
        """
        if self._server is not None:
            return

        # Build a per-server handler class that binds to our registry.
        bound_handler = type(
            "_BoundHandler",
            (_AgentRequestHandler,),
            {"registry": self._registry},
        )
        server = ThreadingHTTPServer((self.host, self.port), bound_handler)
        server.allow_reuse_address = True
        self._server = server

        self._thread = threading.Thread(
            target=server.serve_forever,
            daemon=True,
            name="agent-http-server",
        )
        self._thread.start()

        paths = ", ".join(f"{m} {p}" for m, p in sorted(self._registry.registered_paths()))
        logger.info(
            "AgentHTTP: listening on %s:%d — endpoints: [%s]",
            self.host, self.port, paths,
        )

    def stop(self) -> None:
        """Gracefully stop the HTTP server."""
        if self._server is not None:
            self._server.shutdown()
            self._server = None
            logger.info("AgentHTTP: server stopped")

    # ------------------------------------------------------------------
    # Built-in handlers
    # ------------------------------------------------------------------

    @staticmethod
    def _handle_health(_request: RequestInfo) -> Tuple[int, Dict[str, Any]]:
        return 200, {"status": "ok"}

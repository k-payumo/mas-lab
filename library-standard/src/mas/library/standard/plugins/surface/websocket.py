"""WebSocket surface adapter — bidirectional real-time surface.

A ``SurfaceAdapter`` implementation for WebSocket connections using
the ``websockets`` library (optional dependency).  Falls back to a
thin asyncio TCP-based implementation when ``websockets`` is not
installed, useful for testing.

Architecture
────────────
  Client ──ws──▶  WebSocketSurfaceAdapter.start()
                   ├─ ingest(raw_event) → SurfaceEnvelope
                   ├─ handler({prompt, session_id, ...})
                   └─ deliver(envelope, response) → ws.send()

The adapter also exposes ``broadcast()`` for push notifications and
``on_user_output()`` hook handler for async delivery of streamed tokens.

Usage::

    adapter = WebSocketSurfaceAdapter(host="0.0.0.0", port=8765)
    adapter.attach_handler(agent_handler)
    adapter.start()  # asyncio event loop — blocks or use start_background()

Or in agent.yaml::

    plugins:
      - module_path: mas.runtime.plugins.surface_websocket
        class_name: WebSocketSurfaceAdapter
        params:
          host: "0.0.0.0"
          port: 8765
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Set

from mas.runtime.contracts.content_types import Content, ContentPart, content_to_api, content_to_str
from mas.runtime.contracts.surface_contract import SurfaceAdapter, SurfaceEnvelope

logger = logging.getLogger(__name__)


class WebSocketConnection:
    """Lightweight wrapper around a single WebSocket connection."""

    def __init__(
        self,
        ws: Any,
        connection_id: str = "",
        sender_id: str = "",
    ) -> None:
        self.ws = ws
        self.connection_id = connection_id or str(uuid.uuid4())
        self.sender_id = sender_id
        self.session_id = f"ws:{self.connection_id}"
        self.connected_at = time.time()

    async def send(self, data: str) -> None:
        await self.ws.send(data)

    async def close(self) -> None:
        await self.ws.close()


class WebSocketSurfaceAdapter(SurfaceAdapter):
    """WebSocket surface adapter for real-time bidirectional communication.

    Parameters
    ----------
    host:
        Bind address for the WebSocket server (default: ``"127.0.0.1"``).
    port:
        Port number (default: ``8765``).
    max_connections:
        Maximum concurrent connections (0 = unlimited, default: ``100``).
    auth_handler:
        Optional callable ``(connection_id, headers) -> bool`` for
        connection authentication.  Return False to reject.
    ping_interval:
        Seconds between keepalive pings (default: ``30``).
    """

    contract_id = "surface"

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        max_connections: int = 100,
        auth_handler: Optional[Callable[..., bool]] = None,
        ping_interval: float = 30.0,
    ) -> None:
        super().__init__()
        self.host = host
        self.port = port
        self.max_connections = max_connections
        self._auth_handler = auth_handler
        self.ping_interval = ping_interval
        self._handler: Optional[Callable[..., Dict[str, Any]]] = None
        self._connections: Dict[str, WebSocketConnection] = {}
        self._server: Any = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False

    @property
    def surface_type(self) -> str:
        return "websocket"

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    def attach_handler(self, handler: Callable[..., Dict[str, Any]]) -> None:
        """Attach the agent handler for processing tasks."""
        self._handler = handler

    # ------------------------------------------------------------------
    # SurfaceAdapter interface
    # ------------------------------------------------------------------

    def ingest(self, raw_event: Dict[str, Any]) -> SurfaceEnvelope:
        """Convert a WebSocket message into a SurfaceEnvelope.

        Expected raw_event keys:
        - ``text``: message content (required)
        - ``sender_id``: client identity (optional)
        - ``thread_id``: conversation thread (optional)
        - ``connection_id``: WebSocket connection ID (optional)
        - ``attachments``: list of {type, url/data, ...} dicts (optional)
        """
        text = raw_event.get("text", "")
        attachments = raw_event.get("attachments", [])
        content: Content = text

        # Convert attachments into multimodal content parts
        if attachments:
            parts = []
            if text:
                parts.append(ContentPart.text_part(text))
            for att in attachments:
                att_type = att.get("type", "")
                url = att.get("url", "")
                if att_type in ("image", "image_url") and url:
                    parts.append(ContentPart.image_url_part(url, detail=att.get("detail", "auto")))
                elif att_type == "audio" and url:
                    parts.append(ContentPart.audio_part(url))
                elif att_type == "file" and url:
                    parts.append(ContentPart.file_part(url))
            if parts:
                content = parts

        return SurfaceEnvelope(
            surface_type="websocket",
            channel_id=raw_event.get("connection_id", ""),
            sender_id=raw_event.get("sender_id", "anonymous"),
            thread_id=raw_event.get("thread_id", ""),
            content=content,
            attachments=attachments,
            metadata={
                "timestamp": time.time(),
                "source": "websocket",
                "connection_id": raw_event.get("connection_id", ""),
            },
        )

    def deliver(self, envelope: SurfaceEnvelope, response: Dict[str, Any]) -> Any:
        """Send agent response back through the WebSocket connection.

        Uses the connection_id from the envelope metadata to find the
        right WebSocket connection.
        """
        conn_id = envelope.metadata.get("connection_id", "")
        content = response.get("content", "")
        if not content:
            return None

        payload = json.dumps({
            "type": "response",
            "content": content_to_api(content) if not isinstance(content, str) else content,
            "session_id": envelope.thread_id,
            "timestamp": time.time(),
        })

        conn = self._connections.get(conn_id)
        if conn is None:
            logger.warning("[ws-surface] No connection %s for delivery", conn_id)
            return None

        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(conn.send(payload), self._loop)
        return content

    # ------------------------------------------------------------------
    # Server lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the WebSocket server (blocking).

        Runs the asyncio event loop in the current thread.
        Use ``start_background()`` for non-blocking startup.
        """
        if self._handler is None:
            raise RuntimeError(
                "WebSocketSurfaceAdapter.start() requires a handler. "
                "Call attach_handler(fn) first."
            )
        self._running = True
        asyncio.run(self._serve())

    def start_background(self) -> None:
        """Start the WebSocket server in a background thread."""
        if self._handler is None:
            raise RuntimeError(
                "WebSocketSurfaceAdapter.start_background() requires a handler."
            )
        self._running = True
        self._thread = threading.Thread(
            target=self._run_in_thread,
            daemon=True,
            name="ws-surface",
        )
        self._thread.start()

    def stop(self) -> None:
        """Signal the server to stop."""
        self._running = False
        if self._server is not None and self._loop:
            self._loop.call_soon_threadsafe(self._server.close)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        logger.info("[ws-surface] Stop requested")

    def _run_in_thread(self) -> None:
        """Run the async event loop in a background thread."""
        asyncio.run(self._serve())

    async def _serve(self) -> None:
        """Main async server loop."""
        try:
            import websockets  # type: ignore[import-untyped]
        except ImportError:
            logger.error(
                "[ws-surface] 'websockets' package not installed. "
                "Install with: uv add websockets"
            )
            return

        logger.info("[ws-surface] Starting on ws://%s:%d", self.host, self.port)
        self._loop = asyncio.get_running_loop()

        async with websockets.serve(
            self._handle_connection,
            self.host,
            self.port,
            ping_interval=self.ping_interval,
        ) as server:
            self._server = server
            # Wait until stop is requested
            while self._running:
                await asyncio.sleep(0.5)

        logger.info("[ws-surface] Server stopped")

    async def _handle_connection(self, ws: Any) -> None:
        """Handle a single WebSocket connection lifecycle."""
        conn = WebSocketConnection(ws=ws)

        # Enforce connection limit
        if self.max_connections and len(self._connections) >= self.max_connections:
            await ws.close(1013, "Max connections reached")
            return

        # Authentication
        if self._auth_handler is not None:
            headers = getattr(ws, "request_headers", {})
            if not self._auth_handler(conn.connection_id, headers):
                await ws.close(4001, "Authentication failed")
                return

        self._connections[conn.connection_id] = conn
        logger.info(
            "[ws-surface] Connection %s established (%d total)",
            conn.connection_id,
            len(self._connections),
        )

        try:
            async for raw_message in ws:
                await self._process_message(conn, raw_message)
        except Exception as exc:
            logger.warning(
                "[ws-surface] Connection %s error: %s",
                conn.connection_id,
                exc,
            )
        finally:
            self._connections.pop(conn.connection_id, None)
            logger.info(
                "[ws-surface] Connection %s closed (%d remaining)",
                conn.connection_id,
                len(self._connections),
            )

    async def _process_message(
        self, conn: WebSocketConnection, raw_message: str
    ) -> None:
        """Process a single incoming message."""
        try:
            data = json.loads(raw_message)
        except (json.JSONDecodeError, TypeError):
            # Treat as plain text
            data = {"text": str(raw_message)}

        data.setdefault("connection_id", conn.connection_id)
        data.setdefault("sender_id", conn.sender_id or "anonymous")

        envelope = self.ingest(data)

        if self._handler is None:
            return

        try:
            # Run handler in thread pool to avoid blocking the event loop
            response = await asyncio.get_running_loop().run_in_executor(
                None,
                self._handler,
                {
                    "prompt": envelope.content,
                    "session_id": conn.session_id,
                    "source": "websocket",
                    "metadata": envelope.metadata,
                },
            )
            # Send response back
            content = response.get("content", "") if response else ""
            if content:
                payload = json.dumps({
                    "type": "response",
                    "content": content,
                    "session_id": conn.session_id,
                    "timestamp": time.time(),
                })
                await conn.send(payload)
        except Exception as exc:
            logger.exception("[ws-surface] Handler error for %s", conn.connection_id)
            error_payload = json.dumps({
                "type": "error",
                "content": f"Internal error: {exc}",
                "timestamp": time.time(),
            })
            try:
                await conn.send(error_payload)
            except Exception:
                logger.debug("[ws-surface] Failed to send error payload (connection may be closed)")

    # ------------------------------------------------------------------
    # Push / broadcast
    # ------------------------------------------------------------------

    async def broadcast(self, message: str, exclude: Optional[Set[str]] = None) -> int:
        """Broadcast a message to all connected clients.

        Args:
            message: JSON string or plain text to broadcast.
            exclude: Set of connection_ids to skip.

        Returns:
            Number of clients the message was sent to.
        """
        exclude = exclude or set()
        sent = 0
        for conn_id, conn in list(self._connections.items()):
            if conn_id in exclude:
                continue
            try:
                await conn.send(message)
                sent += 1
            except Exception:
                logger.warning("[ws-surface] Broadcast failed for %s", conn_id)
        return sent

    # ------------------------------------------------------------------
    # Hook handler
    # ------------------------------------------------------------------

    def on_user_output(self, data: Any, **context: Any) -> Any:
        """Intercept user_output events targeted at the websocket surface."""
        surface = context.get("surface_type", "")
        if surface != "websocket":
            return data

        conn_id = context.get("connection_id", "")
        content = data if isinstance(data, str) else str(data)
        if not content.strip():
            return data

        payload = json.dumps({
            "type": "stream",
            "content": content,
            "timestamp": time.time(),
        })

        conn = self._connections.get(conn_id)
        if conn and self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(conn.send(payload), self._loop)

        return data

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

# Ensure root is in path if running standalone
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mas.lab.components.common.hooks import HookBus


class MitmProxy(BaseHTTPRequestHandler):
    """Base class for MITM proxies with hook integration and optional caching."""
    
    upstream_url: str = ""
    hook_bus: Optional[HookBus] = None
    mode: str = "relay"  # default mode
    
    def log_event(self, kind: str, payload: Dict[str, Any]) -> None:
        """Emit an event to the hook bus."""
        if self.hook_bus:
            self.hook_bus.emit({"kind": kind, "payload": payload})

    # 50 MB — generous for LLM responses, guards against OOM from malformed headers
    MAX_BODY_SIZE = 50 * 1024 * 1024

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        if length > self.MAX_BODY_SIZE:
            self.send_error(413, f"Request body too large ({length} bytes)")
            return b""
        if length > 0:
            return self.rfile.read(length)
        return b""

    def _send_json(self, payload: Dict[str, Any], status: int = 200, headers: Dict[str, str] = None) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _send_bytes(self, data: bytes, status: int = 200, headers: Dict[str, str] = None) -> None:
        self.send_response(status)
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        if "Content-Length" not in (headers or {}):
             self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _match_mode(self, allowed: list[str]) -> bool:
        return self.mode.lower() in [a.lower() for a in allowed]


class ProxyServer:
    """Generic ThreadingHTTPServer wrapper."""
    
    def __init__(
        self, 
        host: str, 
        port: int, 
        handler_class: type[MitmProxy], 
        upstream: str, 
        source: str,
        mode: str = "relay",
        extra_config: Dict[str, Any] = None
    ):
        self.host = host
        self.port = port
        self.upstream = upstream.rstrip("/")
        self.source = source
        self.mode = mode
        
        # Create a private subclass so multiple ProxyServer instances don't
        # overwrite each other's class-level config (race condition).
        private_handler = type(
            handler_class.__name__,
            (handler_class,),
            {
                "upstream_url": self.upstream,
                "mode": self.mode,
                "hook_bus": HookBus.from_env(default_hooks="ui", source=source),
            },
        )
        
        if extra_config:
            for k, v in extra_config.items():
                setattr(private_handler, k, v)
        
        self.server = ReusableThreadingHTTPServer((host, port), private_handler)
        logging.basicConfig(level=logging.INFO)
        self.logger = logging.getLogger(f"mitm.{source}")

    def run(self) -> None:
        self.logger.info(f"Starting {self.source} on {self.host}:{self.port} mode={self.mode} upstream={self.upstream}")
        try:
            self.server.serve_forever()
        except KeyboardInterrupt:
            self.logger.info("Stopping server...")
            self.server.shutdown()


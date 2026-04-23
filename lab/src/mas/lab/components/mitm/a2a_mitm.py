from __future__ import annotations

import os
import select
import socket
import sys
import threading
from pathlib import Path
from typing import Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mas.lab.components.common.hooks import HookBus


class TCPProxy:
    def __init__(self, listen: Tuple[str, int], upstream: Tuple[str, int], hook_bus: HookBus) -> None:
        self.listen = listen
        self.upstream = upstream
        self.hook_bus = hook_bus

    def start(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(self.listen)
        server.listen(5)
        while True:
            client_sock, _ = server.accept()
            threading.Thread(target=self._handle, args=(client_sock,), daemon=True).start()

    def _handle(self, client_sock: socket.socket) -> None:
        upstream_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream_sock.connect(self.upstream)
        # Relay raw bytes between client and upstream, logging byte counts.
        sockets = [client_sock, upstream_sock]
        while True:
            readable, _, _ = select.select(sockets, [], [])
            for sock in readable:
                data = sock.recv(4096)
                if not data:
                    client_sock.close()
                    upstream_sock.close()
                    return
                target = upstream_sock if sock is client_sock else client_sock
                target.sendall(data)
                self.hook_bus.emit({
                    "kind": "a2a_proxy",
                    "payload": {"bytes": len(data)}
                })


def main() -> None:
    host = os.getenv("A2A_MITM_HOST", "0.0.0.0")
    port = int(os.getenv("A2A_MITM_PORT", "15000"))
    upstream_host = os.getenv("A2A_MITM_UPSTREAM_HOST", "127.0.0.1")
    upstream_port = int(os.getenv("A2A_MITM_UPSTREAM_PORT", "50051"))

    hook_bus = HookBus.from_env(default_hooks="ui", source="a2a_mitm")
    proxy = TCPProxy((host, port), (upstream_host, upstream_port), hook_bus)
    proxy.start()


if __name__ == "__main__":
    main()

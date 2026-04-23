from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mas.lab.components.mitm.pkg import MitmProxy, ProxyServer


class OTelMitmHandler(MitmProxy):
    
    def do_POST(self) -> None:  # noqa: N802
        body = self._read_body()
        
        if self._match_mode(["discard", "drop"]):
            # Discard mode: pretend we accepted it
            # Return empty 200 OK as OTel expects
            self._send_bytes(b"", status=200)
            self.log_event("otlp_discard", {"path": self.path, "bytes": len(body)})
            return

        # Relay mode
        url = f"{self.upstream_url}{self.path}"
        headers = {k: v for k, v in self.headers.items() 
                  if k.lower() not in ("host", "content-length")}
        
        try:
            req = request.Request(url, data=body, headers=headers)
            with request.urlopen(req, timeout=10) as response:
                resp_body = response.read()
                resp_headers = {k: v for k, v in response.headers.items()}
                self._send_bytes(resp_body, response.status, resp_headers)
        except Exception as e:
            self.send_error(502, f"Upstream error: {e}")
            return

        self.log_event("otlp_proxy", {"path": self.path, "bytes": len(body)})


def main() -> None:
    upstream = os.getenv("OTEL_MITM_UPSTREAM", "http://127.0.0.1:4318")
    host = os.getenv("OTEL_MITM_HOST", "0.0.0.0")
    port = int(os.getenv("OTEL_MITM_PORT", "14318"))
    mode = os.getenv("OTEL_MITM_MODE", "relay")

    server = ProxyServer(host, port, OTelMitmHandler, upstream, "otel_mitm", mode)
    server.run()


if __name__ == "__main__":
    main()

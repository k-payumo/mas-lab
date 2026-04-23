from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from urllib import request
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mas.lab.components.mitm.pkg import MitmProxy, ProxyServer


def _load_cache(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(path: Path, cache: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2), encoding="utf-8")


class MCPMitmHandler(MitmProxy):
    cache_path: Path

    def _forward(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.upstream_url}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(url, data=data, headers={"Content-Type": "application/json"})
        with request.urlopen(req, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def _make_key(self, payload: Dict[str, Any]) -> str:
        relevant = {
            "method": payload.get("method"),
            "params": payload.get("params")
        }
        encoded = json.dumps(relevant, sort_keys=True)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def do_POST(self) -> None:  # noqa: N802
        body = self._read_body()
        try:
            payload = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json({}, 400)
            return

        response = None
        source = "upstream"
        
        if self._match_mode(["mock"]):
            cache = _load_cache(self.cache_path)
            key = self._make_key(payload)
            if key in cache:
                response = cache[key]
                source = "cache"
            else:
                response = {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "error": {"code": -32601, "message": "Method not found in mock cache"}
                }
                source = "mock_miss"
        else:
            try:
                response = self._forward(self.path, payload)
                if self._match_mode(["record"]):
                    try:
                        cache = _load_cache(self.cache_path)
                        key = self._make_key(payload)
                        cache[key] = response
                        _save_cache(self.cache_path, cache)
                    except Exception as e:
                        print(f"Failed to cache MCP response: {e}", file=sys.stderr)
            except Exception as e:
                response = {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "error": {"code": -32603, "message": str(e)}
                }

        self.log_event("mcp_proxy", {
            "path": self.path, 
            "request": payload, 
            "response": response,
            "mode": self.mode,
            "source": source
        })
        self._send_json(response)


def main() -> None:
    upstream = os.getenv("MCP_MITM_UPSTREAM", "http://127.0.0.1:9090")
    host = os.getenv("MCP_MITM_HOST", "0.0.0.0")
    port = int(os.getenv("MCP_MITM_PORT", "19090"))
    mode = os.getenv("MCP_MITM_MODE", "relay")
    cache_path = Path(os.getenv("MCP_CACHE_PATH", "artifacts/mcp_cache.json")).resolve()

    server = ProxyServer(host, port, MCPMitmHandler, upstream, "mcp_mitm", mode,
                        extra_config={"cache_path": cache_path})
    server.run()


if __name__ == "__main__":
    main()

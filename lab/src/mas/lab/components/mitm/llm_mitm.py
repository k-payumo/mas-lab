from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from urllib import request, error
from typing import Any, Dict

# Ensure root is in path
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mas.lab.components.mitm.pkg import MitmProxy, ProxyServer
from mas.library.standard.mock_llm import load_cache, lookup_response, resolve_cache_path, store_response, make_key


class LLMMitmHandler(MitmProxy):
    cache_path: Path

    def _forward_llm(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.upstream_url}/v1/chat/completions"
        data = json.dumps(payload).encode("utf-8")
        
        headers = {"Content-Type": "application/json"}
        auth = self.headers.get("Authorization")
        if auth:
            headers["Authorization"] = auth
        
        req = request.Request(url, data=data, headers=headers)
        try:
            with request.urlopen(req, timeout=60) as response:
                return json.loads(response.read().decode("utf-8"))
        except error.HTTPError as e:
            err_body = e.read().decode("utf-8")
            try:
                return json.loads(err_body)
            except:
                return {"error": {"message": f"Upstream error: {e}", "code": e.code}}
        except Exception as e:
            raise e

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in ["/v1/chat/completions", "/chat/completions"]:
            self.send_error(404, "Not Found")
            return

        body = self._read_body()
        try:
            payload = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json({}, 400)
            return

        model = str(payload.get("model", "unknown"))
        messages = payload.get("messages", [])
        response = None
        source = "upstream"

        if self._match_mode(["mock", "replay"]):
            cache = load_cache(self.cache_path)
            content, usage, src = lookup_response(cache, model, messages)
            if content:
                print(f"[CACHE HIT] {model}")
                response = {
                    "id": f"mock-{make_key(model, messages)[:8]}",
                    "object": "chat.completion",
                    "created": 0,
                    "model": model,
                    "choices": [
                       {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
                    ],
                    "usage": usage
                }
                source = "cache"
            elif self._match_mode(["replay"]):
                 print(f"[CACHE MISS] {model} (Replay Mode - Failure)")
                 response = {
                    "error": {
                        "message": f"Mock miss for model {model}. No matching response in cache. Mode=replay",
                        "type": "mock_error",
                        "code": "model_not_found"
                    }
                }
                 source = "mock_miss"
            else:
                response = {
                    "error": {
                        "message": f"Mock miss for model {model}. No matching response in cache.",
                        "type": "mock_error",
                        "code": "model_not_found"
                    }
                }
                source = "mock_miss"

        # RELAY/RECORD STRATEGY
        else:
            print(f"[UPSTREAM] {model}")
            try:
                response = self._forward_llm(payload)
                if self._match_mode(["record"]) and "choices" in response:
                    try:
                        choice = response["choices"][0]
                        content = choice["message"]["content"]
                        usage = response.get("usage")
                        # Inject answer into cache
                        store_response(self.cache_path, model, messages, content, usage)
                        print(f"[CACHE STORE] {model}")
                    except Exception as e:
                        print(f"Failed to record response: {e}", file=sys.stderr)
            except Exception as e:
                print(f"[UPSTREAM ERROR] {e}", file=sys.stderr)
                response = {"error": {"message": f"Proxy error: {str(e)}", "type": "proxy_error"}}

        self.log_event("llm_proxy", {
            "mode": self.mode,
            "source": source,
            "model": model,
            "messages_count": len(messages),
            "response_id": response.get("id"),
            "status": "ok" if "error" not in response else "error"
        })

        status = 200
        if "error" in response and source == "mock_miss":
            status = 404
        elif "error" in response:
            status = 500

        self._send_json(response, status=status)
    
    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()


def main() -> None:
    upstream = os.getenv("LLM_MITM_UPSTREAM", "https://llm-proxy.prod.outshift.ai")
    host = os.getenv("LLM_MITM_HOST", "0.0.0.0")
    port = int(os.getenv("LLM_MITM_PORT", "18000"))
    mode = os.getenv("LLM_MITM_MODE", "relay")
    
    server = ProxyServer(host, port, LLMMitmHandler, upstream, "llm_mitm", mode, 
                        extra_config={"cache_path": resolve_cache_path()})
    server.run()

if __name__ == "__main__":
    main()

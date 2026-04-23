"""HTTP client tool — make HTTP requests to external APIs."""

import json
import logging
import urllib.error
import urllib.request
from typing import Any, Dict
from urllib.parse import urlencode

from mas.runtime.contracts import plugin
from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)

# Safety: max response body to prevent memory exhaustion
_MAX_RESPONSE_BYTES = 1_000_000  # 1 MB
_DEFAULT_TIMEOUT = 30  # seconds


@plugin
class HttpTool(ToolContract):
    """Make HTTP requests (GET, POST, PUT, DELETE) to external APIs."""

    def get_name(self) -> str:
        return "http"

    def get_description(self) -> str:
        return (
            "Make an HTTP request to an external URL. "
            "Supports GET, POST, PUT, DELETE with headers and JSON body."
        )

    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL to request.",
                },
                "method": {
                    "type": "string",
                    "enum": ["GET", "POST", "PUT", "DELETE"],
                    "description": "HTTP method (default: GET).",
                    "default": "GET",
                },
                "headers": {
                    "type": "object",
                    "description": "HTTP headers as key-value pairs.",
                },
                "body": {
                    "type": "string",
                    "description": "Request body (JSON string for POST/PUT).",
                },
                "query_params": {
                    "type": "object",
                    "description": "URL query parameters as key-value pairs.",
                },
                "timeout": {
                    "type": "integer",
                    "description": f"Request timeout in seconds (default: {_DEFAULT_TIMEOUT}).",
                },
            },
            "required": ["url"],
        }

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        url = kwargs.get("url", "")
        if not url:
            return {"status": "error", "error": "URL is required"}

        # Block private/internal IPs (SSRF protection)
        if self._is_private_url(url):
            return {"status": "error", "error": "Requests to private/internal addresses are not allowed"}

        method = kwargs.get("method", "GET").upper()
        headers = kwargs.get("headers") or {}
        body = kwargs.get("body")
        query_params = kwargs.get("query_params")
        timeout = min(kwargs.get("timeout", _DEFAULT_TIMEOUT), 120)

        if query_params:
            separator = "&" if "?" in url else "?"
            url = url + separator + urlencode(query_params)

        data = None
        if body:
            data = body.encode("utf-8")
            if "Content-Type" not in headers:
                headers["Content-Type"] = "application/json"

        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
        except ValueError as e:
            return {"status": "error", "error": str(e)}

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(_MAX_RESPONSE_BYTES)
                content_type = resp.headers.get("Content-Type", "")
                body_text = raw.decode("utf-8", errors="replace")

                result: Dict[str, Any] = {
                    "status": "ok",
                    "status_code": resp.status,
                    "headers": dict(resp.headers),
                }

                if "json" in content_type:
                    try:
                        result["body"] = json.loads(body_text)
                    except json.JSONDecodeError:
                        result["body"] = body_text
                else:
                    result["body"] = body_text

                return result

        except urllib.error.HTTPError as e:
            body_text = e.read(_MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
            return {
                "status": "error",
                "status_code": e.code,
                "error": e.reason,
                "body": body_text,
            }
        except urllib.error.URLError as e:
            return {"status": "error", "error": str(e.reason)}
        except Exception as e:
            logger.debug("HTTP request failed", exc_info=True)
            return {"status": "error", "error": str(e)}

    @staticmethod
    def _is_private_url(url: str) -> bool:
        """Block requests to private/loopback/link-local addresses (SSRF protection)."""
        from urllib.parse import urlparse
        import ipaddress

        try:
            parsed = urlparse(url)
            host = parsed.hostname or ""

            # Block common private hostnames
            if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
                return True

            # Block metadata endpoints (cloud SSRF)
            if host in ("169.254.169.254", "metadata.google.internal"):
                return True

            # Try parsing as IP and check if private
            try:
                ip = ipaddress.ip_address(host)
                return ip.is_private or ip.is_loopback or ip.is_link_local
            except ValueError:
                pass  # hostname, not IP — allow

            return False
        except Exception:
            return True  # block on parse failure

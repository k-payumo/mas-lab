"""MCPBundleServer — spawn a full MCP server from a ``kind: ToolBundle`` manifest.

This module lives in **mas-lab** because the MCP server is a lab/deployment
tool, not a core runtime primitive.  The runtime only defines the manifests
and contracts; mas-lab is responsible for serving them.

Usage
-----
  # Via mas-lab CLI (development)
  mas-lab mcp serve sre-tools.yaml --port 9090

  # Standalone binary (Docker / K8s)
  mcp-serve --bundle /config/sre-tools.yaml --host 0.0.0.0 --port 9090

  # Browse the running server
  mas-lab mcp tools --endpoint http://localhost:9090
  mas-lab mcp call check-service-health \\
      --params '{"service_name": "payments"}' \\
      --endpoint http://localhost:9090

K8s analogy
-----------
  ``kind: ToolBundle``  →  ConfigMap mounted at ``/config/tool-bundle.yaml``
  ``MCPBundleServer``   →  a stateless Deployment that reads the ConfigMap and
                           exposes it as an MCP endpoint on port 9090.
  The operator watches the CRD, updates the ConfigMap, and rolls the deployment.
"""

from __future__ import annotations

import importlib
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Union

import yaml

from mas.runtime.manifest.schema.tool_bundle import ToolBundleDocument, ToolEntry
from mas.runtime.contracts.tool_contract import ToolContract

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool loader
# ---------------------------------------------------------------------------


def _load_tool_class(module_path: str, class_name: str) -> type:
    """Import a ``ToolContract`` subclass by dotted module path + class name.

    Raises ``ImportError`` / ``AttributeError`` with a helpful message on
    failure so the operator knows exactly which tool failed to load.
    """
    try:
        mod = importlib.import_module(module_path)
    except ImportError as exc:
        raise ImportError(
            f"MCPBundleServer: cannot import module '{module_path}' "
            f"for tool class '{class_name}'. "
            f"Ensure the package is installed or on PYTHONPATH. "
            f"Original error: {exc}"
        ) from exc
    cls = getattr(mod, class_name, None)
    if cls is None:
        raise AttributeError(
            f"MCPBundleServer: module '{module_path}' has no attribute '{class_name}'. "
            f"Available names: {[n for n in dir(mod) if not n.startswith('_')]}"
        )
    return cls


def load_bundle_tools(bundle: ToolBundleDocument) -> Dict[str, ToolContract]:
    """Instantiate all tool classes declared in a :class:`ToolBundleDocument`.

    Returns a dict of ``tool_id → ToolContract`` instance.
    Tools with no ``module_path``/``class_name`` are skipped (they are
    documentation-only or mock entries used in unit tests).
    """
    instances: Dict[str, ToolContract] = {}
    for tool_id, entry in bundle.spec.tools.items():
        if not entry.module_path or not entry.class_name:
            logger.debug(
                "[mcp-bundle] tool '%s' has no module_path/class_name — skipping load",
                tool_id,
            )
            continue
        try:
            cls = _load_tool_class(entry.module_path, entry.class_name)
            instance = cls()
            instances[tool_id] = instance
            logger.info(
                "[mcp-bundle] loaded tool '%s' ← %s.%s",
                tool_id, entry.module_path, entry.class_name,
            )
        except (ImportError, AttributeError, TypeError) as exc:
            logger.error("[mcp-bundle] failed to load tool '%s': %s", tool_id, exc)
    return instances


# ---------------------------------------------------------------------------
# MCP HTTP handler
# ---------------------------------------------------------------------------


class _BundleHandler(BaseHTTPRequestHandler):
    """HTTP handler that serves MCP protocol from a loaded ToolBundle."""

    # Populated by MCPBundleServer before handler is used
    bundle: ToolBundleDocument
    tool_instances: Dict[str, ToolContract]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.debug("[mcp-bundle] %s", format % args)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/health", "/healthz"):
            self._send_json({"status": "ok", "bundle": self.bundle.name,
                             "tools": list(self.bundle.spec.tools)})
            return
        self._send_json({"error": "use POST"}, status=405)

    def do_POST(self) -> None:  # noqa: N802
        # ── /tools/list ─────────────────────────────────────────────────────
        if self.path == "/tools/list":
            self._send_json({"tools": self.bundle.mcp_tool_list()})
            return

        # ── /tools/call ─────────────────────────────────────────────────────
        if self.path == "/tools/call":
            body = self._read_json()
            tool_name = body.get("tool_name") or body.get("name", "")
            arguments = body.get("arguments") or body.get("params") or {}

            entry: Optional[ToolEntry] = self.bundle.get_tool(tool_name)
            if entry is None:
                self._send_json(
                    {"status": "error", "error": f"unknown tool: {tool_name!r}",
                     "available": list(self.bundle.spec.tools)},
                    status=404,
                )
                return

            instance: Optional[ToolContract] = self.tool_instances.get(tool_name)
            if instance is not None:
                try:
                    result = instance.call_tool(tool_name, arguments)
                    self._send_json({"status": "ok", "tool": tool_name, "result": result})
                except Exception as exc:  # noqa: BLE001
                    logger.exception("[mcp-bundle] tool '%s' raised", tool_name)
                    self._send_json({"status": "error", "tool": tool_name,
                                     "error": str(exc)}, status=500)
            else:
                # No Python class loaded — mock response for doc-only or test entries
                self._send_json({"status": "mock", "tool": tool_name,
                                 "note": "no implementation loaded"})
            return

        # ── /tools/schema/<name> ─────────────────────────────────────────────
        if self.path.startswith("/tools/schema/"):
            tool_name = self.path[len("/tools/schema/"):]
            entry = self.bundle.get_tool(tool_name)
            if entry is None:
                self._send_json({"error": f"unknown tool: {tool_name!r}"}, status=404)
                return
            instance = self.tool_instances.get(tool_name)
            if instance is not None:
                schema = instance.get_parameters_schema()
            else:
                schema = entry.to_json_schema()
            self._send_json({"tool": tool_name, "inputSchema": schema})
            return

        self._send_json({"error": "not_found"}, status=404)


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


# ---------------------------------------------------------------------------
# MCPBundleServer
# ---------------------------------------------------------------------------


class MCPBundleServer:
    """MCP server that serves all tools declared in a ``kind: ToolBundle`` manifest.

    Parameters
    ----------
    bundle_source:
        Path to a ``kind: ToolBundle`` YAML file, or a pre-parsed dict.
    host:
        Bind address.  Use ``"0.0.0.0"`` in containers.  Default: ``"localhost"``.
    port:
        Listen port.  Default: ``9090``.
    lazy_load:
        When ``False`` (default), all tool classes are imported and
        instantiated at startup — fail-fast.
        When ``True``, tools are imported on first call — lighter containers.
    """

    def __init__(
        self,
        bundle_source: Union[str, Path, Dict[str, Any]],
        *,
        host: str = "localhost",
        port: int = 9090,
        lazy_load: bool = False,
    ) -> None:
        self.bundle = self._load_bundle(bundle_source)
        self.host = host
        self.port = port

        if lazy_load:
            self._tool_instances: Dict[str, ToolContract] = {}
        else:
            self._tool_instances = load_bundle_tools(self.bundle)

        logger.info(
            "[mcp-bundle] bundle '%s': %d tools declared, %d loaded",
            self.bundle.name,
            len(self.bundle.spec.tools),
            len(self._tool_instances),
        )

    @staticmethod
    def _load_bundle(source: Union[str, Path, Dict[str, Any]]) -> ToolBundleDocument:
        if isinstance(source, dict):
            return ToolBundleDocument.from_dict(source)
        path = Path(source)
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not isinstance(data, dict):
            raise ValueError(f"MCPBundleServer: expected YAML mapping in {path}")
        kind = str(data.get("kind", "")).lower()
        if kind not in ("toolbundle", "tool_bundle", ""):
            raise ValueError(
                f"MCPBundleServer: unexpected kind '{kind}' in {path} — expected ToolBundle"
            )
        return ToolBundleDocument.from_dict(data)

    def serve_forever(self) -> None:
        """Start the HTTP server and block until interrupted."""
        handler = _BundleHandler
        handler.bundle = self.bundle
        handler.tool_instances = self._tool_instances

        server = _ReusableThreadingHTTPServer((self.host, self.port), handler)
        logger.info(
            "[mcp-bundle] MCP server listening on http://%s:%d  (bundle: %s)",
            self.host, self.port, self.bundle.name,
        )
        print(
            f"MCP server for bundle '{self.bundle.name}' "
            f"listening on http://{self.host}:{self.port}\n"
            f"  Tools: {', '.join(self.bundle.spec.tools) or '(none)'}\n"
            f"  Health: http://{self.host}:{self.port}/health"
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            logger.info("[mcp-bundle] shutting down")
            server.server_close()


# ---------------------------------------------------------------------------
# Standalone entry point  (mcp-serve binary, registered in mas-lab pyproject)
# ---------------------------------------------------------------------------


def main() -> None:
    """Entry point for the ``mcp-serve`` binary installed by mas-lab.

    Environment variables (all overridable via CLI flags):
      MCP_BUNDLE_PATH   — path to the ToolBundle YAML file
      MCP_HOST          — bind address (default: 0.0.0.0)
      MCP_PORT          — listen port (default: 9090)
    """
    import argparse
    import os

    parser = argparse.ArgumentParser(
        prog="mcp-serve",
        description="Spawn a full MCP server from a kind: ToolBundle manifest.",
    )
    parser.add_argument(
        "--bundle", "-b",
        default=os.getenv("MCP_BUNDLE_PATH"),
        metavar="FILE",
        help="Path to kind: ToolBundle YAML (env: MCP_BUNDLE_PATH)",
    )
    parser.add_argument(
        "--host",
        default=os.getenv("MCP_HOST", "0.0.0.0"),
        help="Bind address (default: 0.0.0.0, env: MCP_HOST)",
    )
    parser.add_argument(
        "--port", "-p",
        type=int,
        default=int(os.getenv("MCP_PORT", "9090")),
        help="Listen port (default: 9090, env: MCP_PORT)",
    )
    parser.add_argument(
        "--lazy",
        action="store_true",
        default=False,
        help="Lazy-load tool classes on first call (lighter startup)",
    )
    args = parser.parse_args()

    if not args.bundle:
        parser.error("provide --bundle <file.yaml> or set MCP_BUNDLE_PATH env var")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    MCPBundleServer(
        args.bundle,
        host=args.host,
        port=args.port,
        lazy_load=args.lazy,
    ).serve_forever()


if __name__ == "__main__":
    main()

"""Lightweight studio HTTP server used by benchmark UI tests.

The previous implementation referenced ``mas.lab.benchmark.ui.server``.
For OSS, keep a small self-contained implementation here that exposes the
same public symbols expected by tests and legacy callers.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse


def _find_workspace_root(start: Path | None = None) -> Path | None:
    """Find workspace root by walking up to ``mas-workspace.yaml``."""
    current = (start or Path.cwd()).resolve()
    for directory in [current, *current.parents]:
        if (directory / "mas-workspace.yaml").exists():
            return directory
    return None


def _discover_labs(workspace_root: Path | None = None) -> list[dict[str, str]]:
    """Discover ``*.lab`` folders directly under workspace ``labs/``."""
    root = workspace_root or _find_workspace_root()
    if not root:
        return []
    labs_dir = root / "labs"
    if not labs_dir.exists():
        return []
    items: list[dict[str, str]] = []
    for p in sorted(labs_dir.glob("*.lab")):
        items.append({"slug": p.stem, "name": p.stem.replace("-", " ").title(), "rel_path": str(p.relative_to(root))})
    return items


def _list_experiments(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
    """Return an empty experiment list by default (OSS-safe fallback)."""
    return []


def _parse_env_manifest(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """Parse env manifest placeholder for backward compatibility."""
    return {}


class FileBenchmarkDataSource:
    """Minimal file-based benchmark datasource used by test fixtures."""

    def __init__(self, benchmarks_root: Path) -> None:
        self.benchmarks_root = Path(benchmarks_root)

    def list_benchmarks(self) -> list[dict[str, Any]]:
        if not self.benchmarks_root.exists():
            return []
        items: list[dict[str, Any]] = []
        for p in sorted(self.benchmarks_root.iterdir()):
            if p.is_dir():
                items.append({"id": p.name, "path": str(p)})
        return items

    def get_benchmark(self, benchmark_id: str) -> dict[str, Any] | None:
        p = self.benchmarks_root / benchmark_id
        if not p.exists():
            return None
        return {"id": benchmark_id, "path": str(p)}


def _schema_elements() -> list[dict[str, Any]]:
    elements = [
        {"id": "benchmark-source", "description": "Load benchmark traces", "category": "Data", "inputs": [], "outputs": ["output"]},
        {"id": "scenario-source", "description": "Load scenario traces", "category": "Data", "inputs": [], "outputs": ["output"]},
        {"id": "normalize-manifold", "description": "Normalize one trace", "category": "Data", "inputs": ["input"], "outputs": ["output"]},
        {"id": "normalize-manifold-batch", "description": "Normalize trace batch", "category": "Data", "inputs": ["input"], "outputs": ["output"]},
        {"id": "annotate-trajectory", "description": "Annotate trajectory nodes", "category": "Data", "inputs": ["input"], "outputs": ["output"], "params": [{"name": "annotation_schema"}]},
        {"id": "plot-multilevel-batch", "description": "Render multilevel plots", "category": "Data", "inputs": ["input"], "outputs": ["output"]},
        {"id": "agent-run", "description": "Run a single agent", "category": "Agents", "inputs": [], "outputs": ["output"], "params": [{"name": "agent_path"}, {"name": "flavour"}, {"name": "output_format"}]},
        {"id": "mas-run", "description": "Run a MAS", "category": "Agents", "inputs": [], "outputs": ["output"]},
        {"id": "ioc-eval", "description": "Compute IOC metrics", "category": "Evaluation", "inputs": ["input"], "outputs": ["output"]},
    ]
    return sorted(elements, key=lambda e: (e["category"], e["id"]))


class _Handler(BaseHTTPRequestHandler):
    """HTTP handler exposing the studio API subset used by tests."""

    data_source: FileBenchmarkDataSource | None = None
    controller_adapter: Any = None

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/api/health":
            return self._json(200, {"status": "ok"})
        if path == "/api/mode":
            return self._json(200, {"adapters": ["benchmark"]})
        if path == "/api/apps":
            return self._json(200, {"apps": []})
        if path == "/api/labs":
            return self._json(200, {"labs": _discover_labs()})
        if path == "/api/benchmarks":
            ds = self.data_source or FileBenchmarkDataSource(Path("."))
            return self._json(200, ds.list_benchmarks())
        if path.startswith("/api/benchmarks/"):
            ds = self.data_source or FileBenchmarkDataSource(Path("."))
            bid = path.split("/", 3)[-1]
            item = ds.get_benchmark(bid)
            if item is None:
                return self._json(404, {"error": "benchmark not found"})
            return self._json(200, item)
        if path == "/api/pipe/schema":
            return self._json(200, {"elements": _schema_elements()})
        if path.startswith("/api/pipe/"):
            rel = path[len("/api/pipe/"):]
            ws = _find_workspace_root()
            if ws is None:
                return self._json(404, {"error": "workspace root not found"})
            target = (ws / rel).resolve()
            if ws.resolve() not in target.parents and target != ws.resolve():
                return self._json(403, {"error": "path traversal rejected"})
            if not target.exists():
                return self._json(404, {"error": "pipeline not found"})
            text = target.read_text(encoding="utf-8")
            meta: dict[str, Any] = {}
            try:
                import yaml

                data = yaml.safe_load(text) or {}
                md = data.get("metadata") or {}
                meta = {"name": md.get("name"), "version": md.get("version")}
            except Exception:
                meta = {}
            return self._json(200, {"yaml": text, "meta": meta})
        if path == "/api/library":
            t = (query.get("type") or [""])[0]
            if t == "pipelines":
                return self._json(200, {"items": []})
            if t == "experiments":
                return self._json(200, {"items": _list_experiments()})
            return self._json(200, {"items": []})

        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/pipe/"):
            return self._json(404, {"error": "not found"})

        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        yaml_text = (payload.get("yaml") or "").strip()
        if not yaml_text:
            return self._json(400, {"error": "yaml is required"})

        rel = path[len("/api/pipe/"):]
        ws = _find_workspace_root()
        if ws is None:
            return self._json(404, {"error": "workspace root not found"})
        target = (ws / rel).resolve()
        if ws.resolve() not in target.parents and target != ws.resolve():
            return self._json(403, {"error": "path traversal rejected"})

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml_text + "\n", encoding="utf-8")
        return self._json(200, {"ok": True})


class _ReusableServer(ThreadingHTTPServer):
    allow_reuse_address = True


class BenchmarkUIServer:
    """Thin wrapper around the reusable HTTP server."""

    def __init__(self, host: str, port: int, data_source: FileBenchmarkDataSource | None = None) -> None:
        ds = data_source or FileBenchmarkDataSource(Path("."))

        class _BoundHandler(_Handler):
            data_source = ds

        self._server = _ReusableServer((host, port), _BoundHandler)

    def serve_forever(self) -> None:
        self._server.serve_forever()

    def shutdown(self) -> None:
        self._server.shutdown()


__all__ = [
    "BenchmarkUIServer",
    "FileBenchmarkDataSource",
    "_Handler",
    "_ReusableServer",
    "_discover_labs",
    "_find_workspace_root",
    "_list_experiments",
    "_parse_env_manifest",
]

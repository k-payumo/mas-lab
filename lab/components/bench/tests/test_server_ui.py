"""Unit tests for mas.lab.studio.server — HTTP API endpoints.

Covers the IOC experiment workflow:
  define app → versions/overlays → run experiments → visualize → evaluate → iterate

Each test class groups logically related endpoints.  Tests use an embedded
ThreadingHTTPServer started once per class to avoid per-test overhead.
"""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Generator

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _post(url: str, body: dict) -> tuple[int, dict]:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                  headers={"Content-Type": "application/json",
                                           "Content-Length": str(len(data))})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


# ---------------------------------------------------------------------------
# Shared server fixture (module-scope — starts once, reused by all tests)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def srv() -> Generator[dict, None, None]:
    """Start a BenchmarkUIServer on a random port; yield base URL + workspace."""
    from mas.lab.studio.server import _ReusableServer, _Handler, FileBenchmarkDataSource

    with tempfile.TemporaryDirectory() as benchmarks_dir:
        with tempfile.TemporaryDirectory() as workspace_dir:
            # Create a minimal mas-workspace.yaml so _find_workspace_root works
            Path(workspace_dir, "mas-workspace.yaml").write_text("version: 1\n")

            ds = FileBenchmarkDataSource(benchmarks_root=Path(benchmarks_dir))

            class _TestHandler(_Handler):
                data_source = ds
                controller_adapter = None

            port = _free_port()
            httpd = _ReusableServer(("", port), _TestHandler)
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()

            yield {
                "base": f"http://localhost:{port}",
                "workspace": Path(workspace_dir),
                "benchmarks": Path(benchmarks_dir),
            }

            httpd.shutdown()


# ---------------------------------------------------------------------------
# TestHealth — sanity checks
# ---------------------------------------------------------------------------

class TestHealth:
    def test_health_returns_ok(self, srv):
        status, body = _get(f"{srv['base']}/api/health")
        assert status == 200
        assert body.get("status") == "ok"

    def test_mode_returns_adapters_list(self, srv):
        status, body = _get(f"{srv['base']}/api/mode")
        assert status == 200
        assert "adapters" in body
        assert isinstance(body["adapters"], list)
        assert "benchmark" in body["adapters"]


# ---------------------------------------------------------------------------
# TestApps — GET /api/apps
# ---------------------------------------------------------------------------

class TestApps:
    def test_apps_returns_list(self, srv):
        status, body = _get(f"{srv['base']}/api/apps")
        assert status == 200
        assert "apps" in body
        assert isinstance(body["apps"], list)

    def test_apps_items_have_required_fields(self, srv):
        """Each app entry must expose the fields the UI depends on."""
        status, body = _get(f"{srv['base']}/api/apps")
        assert status == 200
        for app in body["apps"]:
            assert "slug" in app, f"missing slug: {app}"
            assert "name" in app, f"missing name: {app}"
            assert "rel_path" in app, f"missing rel_path: {app}"


# ---------------------------------------------------------------------------
# TestLabs — GET /api/labs
# ---------------------------------------------------------------------------

class TestLabs:
    def test_labs_returns_list(self, srv):
        status, body = _get(f"{srv['base']}/api/labs")
        assert status == 200
        assert "labs" in body
        assert isinstance(body["labs"], list)


# ---------------------------------------------------------------------------
# TestBenchmarks — GET /api/benchmarks
# ---------------------------------------------------------------------------

class TestBenchmarks:
    def test_benchmarks_returns_list(self, srv):
        # /api/benchmarks returns a JSON array directly (not wrapped in {"benchmarks": ...})
        status, body = _get(f"{srv['base']}/api/benchmarks")
        assert status == 200
        assert isinstance(body, list), f"Expected list, got: {type(body).__name__}"

    def test_missing_benchmark_returns_404(self, srv):
        status, body = _get(f"{srv['base']}/api/benchmarks/nonexistent-id")
        assert status == 404


# ---------------------------------------------------------------------------
# TestPipeSchema — GET /api/pipe/schema
# ---------------------------------------------------------------------------

class TestPipeSchema:
    def test_schema_returns_elements_list(self, srv):
        status, body = _get(f"{srv['base']}/api/pipe/schema")
        assert status == 200
        assert "elements" in body
        assert isinstance(body["elements"], list)
        assert len(body["elements"]) > 0

    def test_schema_elements_have_required_fields(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        for el in body["elements"]:
            assert "id" in el, f"missing id: {el}"
            assert "description" in el, f"missing description in {el['id']}"
            assert "category" in el, f"missing category in {el['id']}"
            assert "inputs" in el, f"missing inputs in {el['id']}"
            assert "outputs" in el, f"missing outputs in {el['id']}"

    def test_schema_contains_data_category(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        categories = {el["category"] for el in body["elements"]}
        assert "Data" in categories

    def test_schema_contains_agents_category(self, srv):
        """Agents steps must be present for the IOC annotation workflow."""
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        categories = {el["category"] for el in body["elements"]}
        assert "Agents" in categories, f"Agents category missing; found: {sorted(categories)}"

    def test_schema_contains_agent_run_step(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        ids = {el["id"] for el in body["elements"]}
        assert "agent-run" in ids, f"agent-run step missing; found: {sorted(ids)}"

    def test_schema_contains_annotate_trajectory_step(self, srv):
        """annotate-trajectory is the key step for IOC multilevel plot annotation."""
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        ids = {el["id"] for el in body["elements"]}
        assert "annotate-trajectory" in ids, f"annotate-trajectory step missing"

    def test_schema_contains_mas_run_step(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        ids = {el["id"] for el in body["elements"]}
        assert "mas-run" in ids

    def test_schema_contains_ioc_eval_step(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        ids = {el["id"] for el in body["elements"]}
        assert "ioc-eval" in ids

    def test_schema_contains_benchmark_source(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        ids = {el["id"] for el in body["elements"]}
        assert "benchmark-source" in ids

    def test_agent_run_has_agent_path_param(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        agent_run = next(el for el in body["elements"] if el["id"] == "agent-run")
        param_names = {p["name"] for p in agent_run.get("params", [])}
        assert "agent_path" in param_names
        assert "flavour" in param_names
        assert "output_format" in param_names

    def test_annotate_trajectory_has_annotation_schema_param(self, srv):
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        step = next(el for el in body["elements"] if el["id"] == "annotate-trajectory")
        param_names = {p["name"] for p in step.get("params", [])}
        assert "annotation_schema" in param_names

    def test_schema_sorted_by_category_then_id(self, srv):
        """Schema elements must be sorted (category, id) for deterministic UI display."""
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        keys = [(el["category"], el["id"]) for el in body["elements"]]
        assert keys == sorted(keys), "Schema elements are not sorted by (category, id)"


# ---------------------------------------------------------------------------
# TestPipeCRUD — GET+POST /api/pipe/<slug>
# ---------------------------------------------------------------------------

SAMPLE_PIPELINE_YAML = """\
apiVersion: pipe/v1
kind: Pipeline
metadata:
  name: ioc-annotation-test
  description: Test pipeline for IOC trajectory annotation
  version: "1.0"
steps:
  - id: source
    type: benchmark-source
    params:
      benchmark_id: test-bench-001
  - id: annotate
    type: annotate-trajectory
    params:
      output_format: json
    inputs:
      input: source.output
"""

class TestPipeCRUD:
    def test_get_missing_pipeline_returns_404(self, srv):
        status, body = _get(f"{srv['base']}/api/pipe/does-not-exist.yaml")
        assert status == 404
        assert "error" in body

    def test_save_and_load_pipeline(self, srv, monkeypatch):
        """POST saves YAML; subsequent GET reads it back."""
        import mas.lab.studio.server as _srv_mod

        workspace = srv["workspace"]
        monkeypatch.setattr(_srv_mod, "_find_workspace_root", lambda: workspace)

        rel = "pipelines/test-ioc.yaml"
        save_status, save_body = _post(
            f"{srv['base']}/api/pipe/{rel}",
            {"yaml": SAMPLE_PIPELINE_YAML},
        )
        assert save_status == 200, f"save failed: {save_body}"
        assert save_body.get("ok") is True

        load_status, load_body = _get(f"{srv['base']}/api/pipe/{rel}")
        assert load_status == 200, f"load failed: {load_body}"
        assert load_body["yaml"].strip() == SAMPLE_PIPELINE_YAML.strip()
        assert load_body["meta"]["name"] == "ioc-annotation-test"
        assert load_body["meta"]["version"] == "1.0"

    def test_save_empty_yaml_returns_400(self, srv):
        save_status, save_body = _post(
            f"{srv['base']}/api/pipe/pipelines/empty.yaml",
            {"yaml": ""},
        )
        assert save_status == 400
        assert "error" in save_body

    def test_path_traversal_rejected(self, srv, monkeypatch):
        """../etc/passwd-style paths must be rejected with 403."""
        import mas.lab.studio.server as _srv_mod

        workspace = srv["workspace"]
        monkeypatch.setattr(_srv_mod, "_find_workspace_root", lambda: workspace)

        status, body = _get(f"{srv['base']}/api/pipe/../../etc/passwd")
        assert status in (403, 404)


# ---------------------------------------------------------------------------
# TestLibrary — GET /api/library
# ---------------------------------------------------------------------------

class TestLibrary:
    def test_library_returns_items_list(self, srv):
        status, body = _get(f"{srv['base']}/api/library")
        assert status == 200
        assert "items" in body
        assert isinstance(body["items"], list)

    def test_library_pipelines_filter(self, srv):
        # ?type=pipelines filters items to pipelines; items have name/path/steps
        # but no explicit 'type' field (the filter is applied server-side)
        status, body = _get(f"{srv['base']}/api/library?type=pipelines")
        assert status == 200
        assert "items" in body
        for item in body["items"]:
            assert "name" in item, f"item missing 'name': {item}"
            assert "path" in item, f"item missing 'path': {item}"

    def test_library_experiments_filter(self, srv):
        status, body = _get(f"{srv['base']}/api/library?type=experiments")
        assert status == 200
        assert "items" in body


# ---------------------------------------------------------------------------
# TestIocWorkflow — integration smoke test for the full IOC pipeline
# ---------------------------------------------------------------------------

class TestIocWorkflow:
    """Smoke-test the API surface required for an end-to-end IOC experiment."""

    def test_schema_has_all_ioc_required_steps(self, srv):
        """Validates that every step needed for IOC experiments exists in the schema."""
        required = {
            "benchmark-source",
            "scenario-source",
            "normalize-manifold",
            "normalize-manifold-batch",
            "ioc-eval",
            "plot-multilevel-batch",
            "annotate-trajectory",
            "agent-run",
            "mas-run",
        }
        _status, body = _get(f"{srv['base']}/api/pipe/schema")
        found = {el["id"] for el in body["elements"]}
        missing = required - found
        assert not missing, f"Missing required IOC steps: {missing}"

    def test_health_benchmarks_apps_labs_all_reachable(self, srv):
        """All top-level navigation endpoints must return 200."""
        endpoints = [
            "/api/health",
            "/api/benchmarks",
            "/api/apps",
            "/api/labs",
        ]
        for ep in endpoints:
            status, _ = _get(f"{srv['base']}{ep}")
            assert status == 200, f"Expected 200 for {ep}, got {status}"

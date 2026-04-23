"""Regression tests for the BenchmarkUIServer helper functions and HTTP endpoints.

Two classes of regressions covered:
  1. Slug/metadata parsing  (_discover_labs, _parse_env_manifest, _list_experiments)
  2. HTTP endpoint availability  (/api/apps, /api/labs, /api/manifest/<slug>)
     — the "Failed to fetch" regression that occurred when an endpoint was missing
     or crashed mid-response.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

# Check if the UI server module is available
try:
    from mas.lab.studio.server import (
        BenchmarkUIServer,
        _discover_labs,
        _list_experiments,
        _parse_env_manifest,
    )
    HAS_UI_SERVER = True
except ImportError:
    HAS_UI_SERVER = False

# Skip all tests in this module if UI server is not available
pytestmark = pytest.mark.skipif(not HAS_UI_SERVER, reason="mas.lab.benchmark.ui.server not available")

# ---------------------------------------------------------------------------
# Fixtures — minimal lab file trees
# ---------------------------------------------------------------------------

_ENV_YAML = """\
apiVersion: lab/v1
kind: Environment
metadata:
  name: SRE Triage
  description: SRE incident triage multi-agent demo.
spec:
  ui:
    port: 8088
  scenarios:
    - id: baseline
      description: Normal operation baseline.
    - id: latency-spike
      description: P99 latency anomaly.
"""

_LAB_CONFIG_YAML = """\
lab:
  name: Legacy App
  description: A legacy lab.
  ui:
    port: 9000
  scenarios:
    - id: scenario-a
"""

_MAS_YAML = """\
metadata:
  name: sre-triage
  description: SRE MAS
spec:
  agency:
    agents:
      - id: sre
        ref: agents/sre.yaml
        role: broker
  workflow:
    type: dynamic
    entry: sre
    edges:
      - from: sre
        to: telemetry
"""

_AGENT_YAML = """\
spec:
  role:
    description: SRE lead agent.
    instructions: You are an SRE.
  models:
    - model: openai/gpt-4o
"""

_EXPERIMENT_YAML = """\
experiment:
  name: Baseline experiment
  description: Smoke test with baseline and C1 scenarios.
  scenarios:
    - id: baseline
    - id: c1-latency
  mas:
    configs_dir: ../../configs
"""


@pytest.fixture()
def lab_with_environment(tmp_path: Path) -> Path:
    """A *.lab directory that qualifies as an Application (kind:Environment)."""
    lab = tmp_path / "sre-triage.lab"
    lab.mkdir()
    (lab / "environment.yaml").write_text(_ENV_YAML, encoding="utf-8")
    return lab


@pytest.fixture()
def lab_with_mas(tmp_path: Path) -> Path:
    """A *.lab with environment.yaml + mas.yaml + one agent."""
    lab = tmp_path / "sre-triage.lab"
    lab.mkdir()
    (lab / "environment.yaml").write_text(_ENV_YAML, encoding="utf-8")
    (lab / "mas.yaml").write_text(_MAS_YAML, encoding="utf-8")
    agents_dir = lab / "agents"
    agents_dir.mkdir()
    (agents_dir / "sre.yaml").write_text(_AGENT_YAML, encoding="utf-8")
    return lab


@pytest.fixture()
def lab_with_experiments(tmp_path: Path) -> Path:
    """A *.lab with one experiment."""
    lab = tmp_path / "sre-triage.lab"
    lab.mkdir()
    (lab / "environment.yaml").write_text(_ENV_YAML, encoding="utf-8")
    exp_dir = lab / "experiments" / "01-baseline"
    exp_dir.mkdir(parents=True)
    (exp_dir / "experiment.yaml").write_text(_EXPERIMENT_YAML, encoding="utf-8")
    return lab


# ---------------------------------------------------------------------------
# _discover_labs — slug generation
# ---------------------------------------------------------------------------


def test_discover_labs_finds_lab_dir(tmp_path: Path) -> None:
    (tmp_path / "sre-triage.lab").mkdir()
    labs = _discover_labs(tmp_path)
    slugs = [l["slug"] for l in labs]
    assert "sre-triage" in slugs


def test_discover_labs_slug_has_no_lab_suffix(tmp_path: Path) -> None:
    """Regression: slug must never include the .lab suffix."""
    (tmp_path / "trip-planner.lab").mkdir()
    labs = _discover_labs(tmp_path)
    slugs = [l["slug"] for l in labs]
    assert not any(s.endswith(".lab") for s in slugs)
    assert "trip-planner" in slugs


def test_discover_labs_ignores_non_lab_dirs(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "my-module").mkdir()
    (tmp_path / "actual.lab").mkdir()
    labs = _discover_labs(tmp_path)
    assert len(labs) == 1
    assert labs[0]["slug"] == "actual"


def test_discover_labs_deduplicates_by_slug(tmp_path: Path) -> None:
    """When two *.lab dirs resolve to the same slug, only the shortest path wins."""
    (tmp_path / "a.lab").mkdir()
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a.lab").mkdir()
    labs = _discover_labs(tmp_path)
    slugs = [l["slug"] for l in labs]
    assert slugs.count("a") == 1


def test_discover_labs_rel_path(tmp_path: Path) -> None:
    (tmp_path / "sample" / "sre-triage.lab").mkdir(parents=True)
    labs = _discover_labs(tmp_path)
    lab = next(l for l in labs if l["slug"] == "sre-triage")
    assert lab["rel_path"] == "sample/sre-triage.lab"


# ---------------------------------------------------------------------------
# _parse_env_manifest — format variants
# ---------------------------------------------------------------------------


def test_parse_env_manifest_environment_yaml(lab_with_environment: Path) -> None:
    result = _parse_env_manifest(lab_with_environment)
    assert result is not None
    assert result["name"] == "SRE Triage"
    assert result["kind"] == "Environment"
    assert result["port"] == 8088
    assert result["source_file"] == "environment.yaml"
    scenario_ids = [s["id"] for s in result["scenarios"]]
    assert "baseline" in scenario_ids
    assert "latency-spike" in scenario_ids


def test_parse_env_manifest_wrong_kind_skipped(tmp_path: Path) -> None:
    """environment.yaml with kind != Environment must not be surfaced as an app."""
    lab = tmp_path / "bare.lab"
    lab.mkdir()
    (lab / "environment.yaml").write_text(
        "apiVersion: lab/v1\nkind: Lab\nmetadata:\n  name: Just a Lab\n",
        encoding="utf-8",
    )
    result = _parse_env_manifest(lab)
    assert result is None


def test_parse_env_manifest_legacy_lab_config(tmp_path: Path) -> None:
    lab = tmp_path / "legacy.lab"
    lab.mkdir()
    (lab / "lab-config.yaml").write_text(_LAB_CONFIG_YAML, encoding="utf-8")
    result = _parse_env_manifest(lab)
    assert result is not None
    assert result["name"] == "Legacy App"
    assert result["port"] == 9000
    assert any(s["id"] == "scenario-a" for s in result["scenarios"])


def test_parse_env_manifest_missing_config(tmp_path: Path) -> None:
    lab = tmp_path / "empty.lab"
    lab.mkdir()
    assert _parse_env_manifest(lab) is None


def test_parse_env_manifest_corrupted_yaml(tmp_path: Path) -> None:
    lab = tmp_path / "bad.lab"
    lab.mkdir()
    (lab / "environment.yaml").write_text(": invalid: yaml: [\n", encoding="utf-8")
    # Must not raise — returns None gracefully
    result = _parse_env_manifest(lab)
    assert result is None


# ---------------------------------------------------------------------------
# _list_experiments — scenario / baseline / dataset detection
# ---------------------------------------------------------------------------


def test_list_experiments_basic(lab_with_experiments: Path) -> None:
    exps = _list_experiments(lab_with_experiments)
    assert len(exps) == 1
    exp = exps[0]
    assert exp["name"] == "Baseline experiment"
    assert exp["n_scenarios"] == 2


def test_list_experiments_baseline_flag(lab_with_experiments: Path) -> None:
    exps = _list_experiments(lab_with_experiments)
    assert exps[0]["has_baseline"] is True
    assert exps[0]["n_extra_scenarios"] == 1  # c1-latency


def test_list_experiments_no_experiments_dir(tmp_path: Path) -> None:
    lab = tmp_path / "empty.lab"
    lab.mkdir()
    assert _list_experiments(lab) == []


def test_list_experiments_empty_experiments_dir(tmp_path: Path) -> None:
    lab = tmp_path / "empty.lab"
    lab.mkdir()
    (lab / "experiments").mkdir()
    assert _list_experiments(lab) == []


# ---------------------------------------------------------------------------
# HTTP integration — BenchmarkUIServer on an ephemeral port
# ---------------------------------------------------------------------------

def _find_free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def _start_server(port: int) -> threading.Thread:
    srv = BenchmarkUIServer(port=port)
    t = threading.Thread(target=lambda: srv.serve(open_browser=False), daemon=True)
    t.start()
    # Wait until the port is accepting connections (max 5 s)
    import socket
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return t
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Server did not start on port {port}")


def _get_json(port: int, path: str) -> dict:
    url = f"http://localhost:{port}{path}"
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


@pytest.fixture(scope="module")
def live_server():
    """A real BenchmarkUIServer running on a random port for the duration of the module."""
    port = _find_free_port()
    _start_server(port)
    return port


def test_health_endpoint(live_server: int) -> None:
    """Regression: /api/health must return {status: ok}."""
    data = _get_json(live_server, "/api/health")
    assert data.get("status") == "ok"


def test_apps_endpoint_returns_list(live_server: int) -> None:
    """Regression: /api/apps must always return a JSON object with an 'apps' list."""
    data = _get_json(live_server, "/api/apps")
    assert "apps" in data
    assert isinstance(data["apps"], list)


def test_labs_endpoint_returns_list(live_server: int) -> None:
    """Regression: /api/labs must always return a JSON object with a 'labs' list."""
    data = _get_json(live_server, "/api/labs")
    assert "labs" in data
    assert isinstance(data["labs"], list)


def test_manifest_unknown_slug_returns_404(live_server: int) -> None:
    """Regression: unknown slug must return 404, never crash the server."""
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _get_json(live_server, "/api/manifest/__nonexistent_slug__")
    assert exc_info.value.code == 404


def test_server_stays_alive_after_bad_manifest_request(live_server: int) -> None:
    """Regression: a bad manifest request must not crash the server.

    The next request (/api/health) must still succeed.
    """
    try:
        _get_json(live_server, "/api/manifest/__nonexistent__")
    except urllib.error.HTTPError:
        pass
    # Server must still be up
    data = _get_json(live_server, "/api/health")
    assert data.get("status") == "ok"


def test_manifest_slug_consistency(tmp_path: Path) -> None:
    """Regression: the slug returned by _discover_labs must be usable as a manifest key.

    The slug used in GET /api/manifest/<slug> is derived from the lab dir name.
    _discover_labs must generate the same slug so the routing lookup succeeds.
    """
    (tmp_path / "sre-triage.lab").mkdir()
    labs = _discover_labs(tmp_path)
    discovered_slug = next(l["slug"] for l in labs if "sre-triage" in l["slug"])

    # The slug must exactly match what renderAppBuilder sends to the server
    assert discovered_slug == "sre-triage"
    assert not discovered_slug.endswith(".lab")

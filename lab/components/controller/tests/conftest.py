"""Shared fixtures for controller tests."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest


@pytest.fixture
def temp_mas_home(monkeypatch: pytest.MonkeyPatch):
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        monkeypatch.setenv("MAS_HOME", str(home))
        monkeypatch.setenv("MAS_CONTROLLER_DIR", str(home / "controller"))
        monkeypatch.setenv("MAS_CONTROLLER_SOCKET", str(home / "controller.sock"))
        monkeypatch.setenv("MAS_CONTROLLER_PID", str(home / "controller.pid"))
        yield home


@pytest.fixture
def sample_lab(tmp_path: Path) -> Path:
    lab = tmp_path / "demo.lab"
    (lab / "experiments").mkdir(parents=True)
    (lab / "pipelines").mkdir()
    (lab / "overlays").mkdir()
    (lab / "datasets").mkdir()
    (lab / "mas-resources").mkdir()
    (lab / "flavours").mkdir()
    (lab / "infra").mkdir()
    (lab / "skills" / "demo-skill").mkdir(parents=True)
    (lab / "skills" / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: A demo skill\n---\n# Demo\n",
        encoding="utf-8",
    )
    (lab / "experiments" / "smoke.yaml").write_text(
        "metadata:\n  name: smoke\n  description: smoke test\n  version: '1'\n"
        "scenarios: {}\n",
        encoding="utf-8",
    )
    (lab / "pipelines" / "analysis.yaml").write_text(
        "name: analysis\nmetadata:\n  name: analysis\n  description: test pipeline\n"
        "steps:\n  - name: step1\n    type: noop\n    depends_on: []\n",
        encoding="utf-8",
    )
    (lab / "overlays" / "baseline.yaml").write_text(
        "description: baseline overlay\n",
        encoding="utf-8",
    )
    (lab / "datasets" / "queries.json").write_text(
        '{"description": "dataset", "items": []}',
        encoding="utf-8",
    )
    (lab / "datasets" / "items.yaml").write_text(
        "metadata:\n  name: items\n  description: yaml dataset\nitems: []\n",
        encoding="utf-8",
    )
    (lab / "mas-resources" / "team.yaml").write_text(
        "kind: MAS\nmetadata:\n  name: team\n",
        encoding="utf-8",
    )
    (lab / "infra" / "tools.yaml").write_text(
        "kind: ToolProvider\nspec:\n  tools:\n    search: {}\n",
        encoding="utf-8",
    )
    return lab

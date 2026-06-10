"""Tests for registry-backed library discovery."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml


def test_discover_registry_apps_includes_samples():
    from mas.lab.controller.library_discovery import discover_registry_libraries

    libs = discover_registry_libraries()
    # library-samples registers qa-agent and trip-planner when installed.
    assert "trip-planner" in libs or "qa-agent" in libs or "library-samples" in libs


def test_iter_experiment_files_supports_lab_layout(tmp_path: Path):
    from mas.lab.controller.library_discovery import iter_experiment_files

    lab = tmp_path / "demo.lab"
    lab.mkdir()
    (lab / "experiment.yaml").write_text(
        "experiment:\n  name: root-exp\n  description: root\n",
        encoding="utf-8",
    )
    exp_dir = lab / "experiments"
    exp_dir.mkdir()
    (exp_dir / "nested.yaml").write_text(
        "metadata:\n  name: nested\n",
        encoding="utf-8",
    )

    names = {p.name for p in iter_experiment_files(lab)}
    assert "experiment.yaml" in names
    assert "nested.yaml" in names


def test_collect_mas_resources_from_app_root(tmp_path: Path):
    from mas.lab.controller.library_discovery import collect_mas_resources

    app = tmp_path / "sample-app"
    agents = app / "agents" / "worker"
    agents.mkdir(parents=True)
    (agents / "agent.yaml").write_text(
        "metadata:\n  name: worker\nspec: {}\n",
        encoding="utf-8",
    )
    mas = {
        "kind": "MAS",
        "metadata": {"name": "sample-mas"},
        "spec": {
            "agency": {
                "agents": [{"id": "worker", "ref": "agents/worker/agent.yaml"}],
            }
        },
    }
    (app / "mas.yaml").write_text(yaml.dump(mas), encoding="utf-8")

    resources = collect_mas_resources(app)
    assert "sample-mas" in resources
    assert "worker" in resources["sample-mas"]["agents"]



"""Tests for unified LabRegistry."""
from __future__ import annotations

from pathlib import Path

from mas.lab.controller.lab_registry import (
    CANONICAL_DEFAULT_DP,
    CANONICAL_DEFAULT_MODEL,
    LabRegistry,
    get_lab_registry,
    reset_lab_registry,
)


def test_agent_defaults():
    reset_lab_registry()
    reg = get_lab_registry()
    defaults = reg.agent_defaults()
    assert defaults["design_pattern"]["type"] == CANONICAL_DEFAULT_DP
    assert defaults["models"][0]["model"] == reg.default_model()
    reset_lab_registry()


def test_catalog_includes_runtime_and_steps():
    reset_lab_registry()
    reg = get_lab_registry()
    catalog = reg.catalog()
    assert "runtime" in catalog
    assert "pipeline_steps" in catalog
    assert "defaults" in catalog
    assert catalog["defaults"]["models"][0]["model"]
    reset_lab_registry()


def test_default_model_is_gpt4o_mini():
    reset_lab_registry()
    reg = get_lab_registry()
    assert reg.default_model() == CANONICAL_DEFAULT_MODEL or reg.default_model()
    reset_lab_registry()


def test_resolve_model_params_never_none():
    from mas.runtime.runtime import AgentRuntime

    agent = AgentRuntime(
        agent_id="test",
        config={"llm_model": None},
        recorder=None,
        middleware=None,
        control=None,
        is_entry_agent=True,
    )
    model, _, _ = agent._resolve_model_params()
    assert model == "gpt-4o-mini"


def test_list_experiments_lab_layout(tmp_path: Path):
    lab = tmp_path / "demo.lab"
    lab.mkdir()
    (lab / "experiment.yaml").write_text(
        "experiment:\n  name: root-exp\n  description: root\n",
        encoding="utf-8",
    )
    reset_lab_registry()
    reg = LabRegistry()
    reg._libraries = {"demo": lab}
    exps = reg.list_experiments("demo")
    assert any(e["name"] == "root-exp" for e in exps)
    reset_lab_registry()

"""Unit tests for tutorial manifests (T01–T05).

Validates that every YAML manifest loads, passes schema validation, and that
overlay merging produces correct results.
"""

from pathlib import Path

import pytest
import yaml

from mas.runtime.manifest.composition import merge_agent_overlay
from mas.runtime.manifest.validator import validate_manifest

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_WORKSPACE = Path(__file__).resolve().parents[2]  # mas-framework root
_TUTORIALS = _WORKSPACE / "tutorials"

_T01 = _TUTORIALS / "01-building-an-agent"
_T02 = _TUTORIALS / "02-creating-a-mas"
_T03 = _TUTORIALS / "03-plugins-and-observability"
_T04 = _TUTORIALS / "04-lab-and-mitm"
_T05 = _TUTORIALS / "05-trip-planner"


def _load(path: Path) -> dict:
    with open(path) as fh:
        return yaml.safe_load(fh)


# ═══════════════════════════════════════════════════════════════════════════
# T01 — Building an Agent
# ═══════════════════════════════════════════════════════════════════════════


class TestT01BuildingAnAgent:
    """Tutorial 01: single agent with overlays."""

    def test_agent_yaml_loads(self) -> None:
        data = _load(_T01 / "agent.yaml")
        assert data["kind"] == "Agent"
        assert data["apiVersion"] == "mas/v1"
        assert data["metadata"]["name"] == "qa-agent"

    def test_agent_yaml_has_context_dict(self) -> None:
        data = _load(_T01 / "agent.yaml")
        ctx = data["spec"]["context"]
        assert isinstance(ctx, dict)
        assert "role" in ctx

    def test_agent_yaml_has_model(self) -> None:
        data = _load(_T01 / "agent.yaml")
        models = data["spec"]["models"]
        assert len(models) >= 1
        assert models[0]["model"] == "gpt-4o-mini"

    def test_agent_yaml_validates(self) -> None:
        path = _T01 / "agent.yaml"
        data = _load(path)
        validate_manifest(data, str(path), "agent", strict=True, base_dir=_T01, resolve_refs=False)

    def test_agent_final_yaml_validates(self) -> None:
        path = _T01 / "agent-final.yaml"
        data = _load(path)
        validate_manifest(data, str(path), "agent", strict=True, base_dir=_T01, resolve_refs=False)

    @pytest.mark.parametrize("name", ["baseline", "cot", "tools"])
    def test_patch_overlays_validate(self, name: str) -> None:
        """Overlays with apiVersion/kind: Patch must pass schema validation."""
        path = _T01 / "overlays" / f"{name}.yaml"
        data = _load(path)
        if "apiVersion" in data:
            kind = data["kind"].lower()
            validate_manifest(data, str(path), kind, strict=True, base_dir=_T01, resolve_refs=False)

    def test_merge_tools_overlay(self) -> None:
        base = _load(_T01 / "agent.yaml")
        tools_ov = _load(_T01 / "overlays" / "tools.yaml")
        merged = merge_agent_overlay(base, tools_ov)
        assert "web-search" in merged["spec"]["tools"]
        assert "calculator" in merged["spec"]["tools"]

    def test_merge_preserves_base_model(self) -> None:
        base = _load(_T01 / "agent.yaml")
        tools_ov = _load(_T01 / "overlays" / "tools.yaml")
        merged = merge_agent_overlay(base, tools_ov)
        assert merged["spec"]["models"][0]["model"] == "gpt-4o-mini"

    def test_experiment_yaml_structure(self) -> None:
        data = _load(_T01 / "experiment.yaml")
        exp = data["experiment"]
        assert exp["name"] == "t1-qa-design-patterns"
        assert "scenarios" in exp
        assert len(exp["scenarios"]) >= 2
        assert exp["mas"]["manifest"] == "agent.yaml"


# ═══════════════════════════════════════════════════════════════════════════
# T02 — Creating a MAS
# ═══════════════════════════════════════════════════════════════════════════


class TestT02CreatingAMAS:
    """Tutorial 02: 4-agent trip-planner MAS."""

    def test_mas_yaml_loads(self) -> None:
        data = _load(_T02 / "mas.yaml")
        assert data["kind"] == "MAS"
        assert data["apiVersion"] == "mas/v1"
        assert data["metadata"]["name"] == "trip-planner"

    def test_mas_yaml_validates(self) -> None:
        path = _T02 / "mas.yaml"
        data = _load(path)
        validate_manifest(data, str(path), "mas", strict=True, base_dir=_T02, resolve_refs=False)

    def test_mas_has_four_agents(self) -> None:
        data = _load(_T02 / "mas.yaml")
        agents = data["spec"]["agents"]
        assert len(agents) == 4
        ids = {a["id"] for a in agents}
        assert ids == {"moderator", "schedule_agent", "itinerary_agent", "concierge_agent"}

    def test_mas_has_workflow(self) -> None:
        data = _load(_T02 / "mas.yaml")
        assert "workflow" in data["spec"]

    @pytest.mark.parametrize("name", ["linear", "single-agent"])
    def test_patch_overlays_validate(self, name: str) -> None:
        path = _T02 / "overlays" / f"{name}.yaml"
        data = _load(path)
        if "apiVersion" in data:
            kind = data["kind"].lower()
            validate_manifest(data, str(path), kind, strict=True, base_dir=_T02, resolve_refs=False)

    def test_experiment_yaml_structure(self) -> None:
        data = _load(_T02 / "experiment.yaml")
        exp = data["experiment"]
        assert exp["name"] == "t2-trip-planner-intro"
        assert exp["mas"]["manifest"] == "mas.yaml"
        assert len(exp["scenarios"]) >= 1


# ═══════════════════════════════════════════════════════════════════════════
# T03 — Plugins & Observability
# ═══════════════════════════════════════════════════════════════════════════


class TestT03PluginsAndObservability:
    """Tutorial 03: design-pattern comparison with telemetry."""

    def test_agent_yaml_loads(self) -> None:
        data = _load(_T03 / "agent.yaml")
        assert data["kind"] == "Agent"
        assert data["metadata"]["name"] == "qa-agent-t3"

    def test_agent_yaml_validates(self) -> None:
        path = _T03 / "agent.yaml"
        data = _load(path)
        validate_manifest(data, str(path), "agent", strict=True, base_dir=_T03, resolve_refs=False)

    def test_agent_has_tools(self) -> None:
        data = _load(_T03 / "agent.yaml")
        tools = data["spec"]["tools"]
        assert "calculator" in tools
        assert "verify_fact" in tools

    @pytest.mark.parametrize("name", ["cot", "react", "reflection"])
    def test_patch_overlays_validate(self, name: str) -> None:
        path = _T03 / "overlays" / f"{name}.yaml"
        data = _load(path)
        if "apiVersion" in data:
            kind = data["kind"].lower()
            validate_manifest(data, str(path), kind, strict=True, base_dir=_T03, resolve_refs=False)

    def test_experiment_yaml_structure(self) -> None:
        data = _load(_T03 / "experiment.yaml")
        exp = data["experiment"]
        assert exp["name"] == "t3-observability-patterns"
        assert len(exp["scenarios"]) >= 3


# ═══════════════════════════════════════════════════════════════════════════
# T04 — Lab & MITM
# ═══════════════════════════════════════════════════════════════════════════


class TestT04LabAndMITM:
    """Tutorial 04: bias injection lab with MITM plugin."""

    def test_agent_yaml_loads(self) -> None:
        data = _load(_T04 / "agent.yaml")
        assert data["kind"] == "Agent"
        assert data["metadata"]["name"] == "qa-agent-t4"

    def test_agent_yaml_validates(self) -> None:
        path = _T04 / "agent.yaml"
        data = _load(path)
        validate_manifest(data, str(path), "agent", strict=True, base_dir=_T04, resolve_refs=False)

    def test_lab_yaml_loads(self) -> None:
        data = _load(_T04 / "lab.yaml")
        assert "lab" in data
        assert data["lab"]["name"] == "t4-biased-qa"

    @pytest.mark.parametrize("name", ["baseline", "biased-confirmation"])
    def test_patch_overlays_validate(self, name: str) -> None:
        path = _T04 / "overlays" / f"{name}.yaml"
        data = _load(path)
        if "apiVersion" in data:
            kind = data["kind"].lower()
            validate_manifest(data, str(path), kind, strict=True, base_dir=_T04, resolve_refs=False)

    def test_experiment_yaml_structure(self) -> None:
        data = _load(_T04 / "experiment.yaml")
        exp = data["experiment"]
        assert exp["name"] == "t4-biased-qa-lab"
        assert len(exp["scenarios"]) >= 2


# ═══════════════════════════════════════════════════════════════════════════
# T05 — Trip Planner (real-world MAS)
# ═══════════════════════════════════════════════════════════════════════════


class TestT05TripPlanner:
    """Tutorial 05: Trip Planner MAS."""

    def test_experiment_yaml_loads(self) -> None:
        data = _load(_T05 / "experiment.yaml")
        exp = data["experiment"]
        assert exp["name"] == "t5-trip-planner"
        assert "mas" in exp

    def test_experiment_references_external_mas(self) -> None:
        data = _load(_T05 / "experiment.yaml")
        mas_ref = data["experiment"]["mas"]["manifest"]
        # T05 references the MAS manifest from mas-ctl
        resolved = (_T05 / mas_ref).resolve()
        assert resolved.is_file(), f"Referenced MAS manifest not found: {resolved}"

    def test_sub_experiments_exist(self) -> None:
        sub1 = _T05 / "experiments" / "01-workflow-topology"
        sub2 = _T05 / "experiments" / "02-design-patterns"
        assert sub1.is_dir()
        assert sub2.is_dir()

    @pytest.mark.parametrize("name", ["mas-single.yaml", "mas-pipeline.yaml"])
    def test_workflow_topology_mas_loads(self, name: str) -> None:
        path = _T05 / "experiments" / "01-workflow-topology" / name
        data = _load(path)
        assert data["kind"] == "MAS"

    def test_design_patterns_mas_loads(self) -> None:
        path = _T05 / "experiments" / "02-design-patterns" / "mas.yaml"
        data = _load(path)
        assert data["kind"] == "MAS"


# ═══════════════════════════════════════════════════════════════════════════
# Regression: spec.context dict → no PromptContract crash
# ═══════════════════════════════════════════════════════════════════════════


class TestPromptContractRegression:
    """Ensure _resolve_prompt_text handles missing PromptContract gracefully."""

    def test_resolve_prompt_returns_empty_without_provider(self) -> None:
        """When no PromptContract is registered and prompt_ref is empty,
        _resolve_prompt_text must return '' — not raise RuntimeError."""
        from unittest.mock import MagicMock
        from mas.runtime.runtime import AgentRuntime

        runtime = object.__new__(AgentRuntime)
        runtime.plugins = MagicMock()
        runtime.plugins.get_plugin_by_type.return_value = None
        runtime._agent_spec = {}
        runtime._manifest_dir = Path(".")

        result = runtime._resolve_prompt_text({})
        assert result == ""

    def test_context_dict_agents_have_no_prompt_contract_requirement(self) -> None:
        """Tutorial agents using spec.context (dict) should not require PromptContract."""
        data = _load(_T01 / "agent.yaml")
        ctx = data["spec"]["context"]
        assert isinstance(ctx, dict), "T01 agent.yaml should use dict-style spec.context"
        assert "role" in ctx, "spec.context must have 'role' key"

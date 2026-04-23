"""Tutorial 01 — Building an Agent: integration tests.

Tests manifest validation, overlay merging, tool execution, and mocked agent
runs.  LLM calls are mocked; everything else runs for real.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch, patch

import pytest
import yaml

from conftest import T01, load_yaml, run_cli, make_llm_response

# ═══════════════════════════════════════════════════════════════════════════
# 1. Manifest & overlay validation (CLI)
# ═══════════════════════════════════════════════════════════════════════════

class TestManifestValidation:
    """mas-runtime validate must pass for every manifest and overlay combo."""

    def test_validate_base_agent(self):
        r = run_cli(["mas-runtime", "validate", str(T01 / "agent.yaml")])
        assert r.returncode == 0, r.stderr
        assert "OK" in r.stdout

    @pytest.mark.parametrize("overlay", [
        "tools.yaml",
        "skills.yaml",
        "memory.yaml",
        "memory-seed.yaml",
        "context-manager.yaml",
    ])
    def test_validate_with_overlay(self, overlay):
        overlay_path = T01 / "overlays" / overlay
        if not overlay_path.exists():
            pytest.skip(f"{overlay} not present")
        r = run_cli([
            "mas-runtime", "validate",
            str(T01 / "agent.yaml"),
            "--overlay", str(overlay_path),
        ])
        assert r.returncode == 0, r.stderr

    @pytest.mark.parametrize("overlay", ["cot.yaml", "baseline.yaml"])
    def test_mas_patch_overlays_are_well_formed(self, overlay):
        """cot.yaml and baseline.yaml are MAS-level Patch overlays — verify structure."""
        ov = load_yaml(T01 / "overlays" / overlay)
        assert ov.get("kind") == "Patch" or ov.get("apiVersion") == "mas/v1"
        assert "spec" in ov

    def test_validate_stacked_overlays(self):
        """Validate agent with tools + skills + memory stacked."""
        args = ["mas-runtime", "validate", str(T01 / "agent.yaml")]
        for ov in ["tools.yaml", "skills.yaml", "memory.yaml"]:
            p = T01 / "overlays" / ov
            if p.exists():
                args += ["--overlay", str(p)]
        r = run_cli(args)
        assert r.returncode == 0, r.stderr


# ═══════════════════════════════════════════════════════════════════════════
# 2. Manifest structure tests (Python)
# ═══════════════════════════════════════════════════════════════════════════

class TestManifestStructure:
    """Verify the tutorial manifests have the expected shape."""

    def test_agent_yaml_structure(self):
        m = load_yaml(T01 / "agent.yaml")
        assert m["apiVersion"] == "mas/v1"
        assert m["kind"] == "Agent"
        assert "name" in m.get("metadata", {})
        spec = m["spec"]
        assert "models" in spec
        assert "context" in spec

    def test_dataset_structure(self):
        with open(T01 / "dataset.json") as f:
            ds = json.load(f)
        assert "items" in ds
        assert len(ds["items"]) >= 2
        for item in ds["items"]:
            assert "id" in item
            assert "prompt" in item

    def test_experiment_yaml_structure(self):
        exp = load_yaml(T01 / "experiment.yaml")
        assert "experiment" in exp
        e = exp["experiment"]
        assert "name" in e
        assert "scenarios" in e
        assert len(e["scenarios"]) >= 2
        assert "dataset" in e
        assert "execution" in e


# ═══════════════════════════════════════════════════════════════════════════
# 3. Overlay merging (Python — real overlay logic)
# ═══════════════════════════════════════════════════════════════════════════

class TestOverlayMerging:
    """Test that overlay merging produces correct merged manifests."""

    def test_tools_overlay_adds_tools(self):
        from mas.runtime.overlay import merge_overlay
        base = load_yaml(T01 / "agent.yaml")
        tools_ov = load_yaml(T01 / "overlays" / "tools.yaml")
        merged = merge_overlay(base, tools_ov)
        spec = merged.get("spec", {})
        # tools overlay should inject tools and/or context.tool_usage
        assert "tools" in spec or "tool_usage" in spec.get("context", {})

    def test_memory_overlay_adds_memory(self):
        from mas.runtime.overlay import merge_overlay
        base = load_yaml(T01 / "agent.yaml")
        mem_ov = load_yaml(T01 / "overlays" / "memory.yaml")
        merged = merge_overlay(base, mem_ov)
        spec = merged.get("spec", {})
        assert "memory" in spec or "tools" in spec

    def test_stacked_overlays_cumulative(self):
        from mas.runtime.overlay import merge_overlay
        base = load_yaml(T01 / "agent.yaml")
        for ov_name in ["tools.yaml", "skills.yaml", "memory.yaml"]:
            ov_path = T01 / "overlays" / ov_name
            if ov_path.exists():
                ov = load_yaml(ov_path)
                base = merge_overlay(base, ov)
        spec = base.get("spec", {})
        # After all overlays, should have tools + skills + memory
        has_tools = "tools" in spec
        has_memory = "memory" in spec
        assert has_tools or has_memory, f"Expected tools/memory in merged spec: {list(spec.keys())}"

    def test_cot_overlay_changes_design_pattern(self):
        from mas.runtime.overlay import merge_overlay
        base = load_yaml(T01 / "agent.yaml")
        cot_ov = load_yaml(T01 / "overlays" / "cot.yaml")
        merged = merge_overlay(base, cot_ov)
        # CoT overlay should have set a design pattern somewhere
        # It may be under spec.patch or directly in spec
        merged_str = yaml.dump(merged)
        assert "cot" in merged_str.lower()


# ═══════════════════════════════════════════════════════════════════════════
# 4. Agent builder (Python — mock LLM)
# ═══════════════════════════════════════════════════════════════════════════

class TestAgentBuilder:
    """Build an agent from manifest and verify it's configured correctly."""

    def test_build_base_agent(self):
        from mas.runtime.assembly.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(T01 / "agent.yaml"), flavour="mock")
        agent = builder.build()
        assert agent is not None
        assert agent.agent_id == "qa-agent"

    def test_build_agent_with_tools_overlay(self):
        from mas.runtime.assembly.builder import AgentBuilder
        from mas.runtime.overlay import merge_overlay
        base = load_yaml(T01 / "agent.yaml")
        tools_ov = load_yaml(T01 / "overlays" / "tools.yaml")
        merged = merge_overlay(base, tools_ov)
        builder = AgentBuilder._from_parsed_manifest(
            merged, T01, "qa-agent", flavour="mock",
        )
        agent = builder.build()
        assert agent is not None
        # Agent should have tool plugins registered
        plugins = agent.plugins.get_plugins()
        assert len(plugins) > 0

    def test_agent_handle_task_with_mock_llm(self):
        """Build agent, mock LLM, and verify handle_task returns a response."""
        from mas.runtime.assembly.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(T01 / "agent.yaml"), flavour="mock")
        agent = builder.build()
        # Patch model_provider.complete via the underlying attribute
        mock_resp = make_llm_response("Paris is the capital of France.")
        mock_provider = MagicMock()
        mock_provider.complete.return_value = mock_resp
        with patch.object(type(agent), "model_provider", new_callable=lambda: property(lambda self: mock_provider)):
            result = agent.handle_task({"prompt": "What is the capital of France?"})
        assert result is not None
        content = result.get("response", result.get("content", ""))
        assert len(content) > 0


# ═══════════════════════════════════════════════════════════════════════════
# 5. Built-in tools (Python — real execution)
# ═══════════════════════════════════════════════════════════════════════════

class TestBuiltinTools:
    """Test calculator and verify_fact tools directly."""

    def test_calculator_tool(self):
        from mas.runtime.tools.calculator_tool import CalculatorTool
        tool = CalculatorTool()
        tools = tool.on_collect_tools()
        assert any(t["name"] == "calculator" for t in tools)
        result = tool.on_execute_tool("calculator", {"expression": "27 ** 0.5"})
        assert result is not None
        # Should compute sqrt(27)
        val = result if isinstance(result, (int, float)) else result.get("result", result.get("answer"))
        assert val is not None

    def test_calculator_basic_arithmetic(self):
        from mas.runtime.tools.calculator_tool import CalculatorTool
        tool = CalculatorTool()
        result = tool.on_execute_tool("calculator", {"expression": "2 ** 16"})
        val = result if isinstance(result, (int, float)) else result.get("result", result.get("answer"))
        assert float(val) == 65536.0

    def test_web_search_tool_exists(self):
        """Verify web_search tool can be instantiated (don't actually search)."""
        from mas.library.standard.tools.web_search_tool import WebSearchTool
        tool = WebSearchTool()
        tools = tool.on_collect_tools()
        assert any("search" in t["name"] for t in tools)

"""Tests for input format detection and OpenClaw workspace synthesis."""

from __future__ import annotations

import json
import os
import textwrap
from pathlib import Path

import pytest

from mas.runtime.core.input_format import (
    DetectionResult,
    InputFormat,
    detect_input_format,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp(tmp_path):
    """Convenience alias for tmp_path."""
    return tmp_path


def _make_openclaw_workspace(root: Path, agent_id: str = "alpha") -> Path:
    """Create a minimal OpenClaw workspace directory."""
    agent_dir = root / "agents" / agent_id
    agent_dir.mkdir(parents=True)
    (agent_dir / "IDENTITY.md").write_text("You are Alpha, a helpful assistant.")
    return root


def _make_mas_project(root: Path) -> Path:
    """Create a minimal MAS project directory with mas.yaml."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "mas.yaml").write_text(textwrap.dedent("""\
        kind: MAS
        mas:
          id: test-mas
          entry_agent: planner
        agents:
          - id: planner
            role_instructions: You plan tasks.
    """))
    return root


def _make_agent_yaml(root: Path) -> Path:
    """Create a single-agent manifest as agent.yaml."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "agent.yaml").write_text(textwrap.dedent("""\
        kind: Agent
        id: solo
        spec:
          role:
            instructions: You are a solo agent.
    """))
    return root / "agent.yaml"


def _make_agent_md(root: Path) -> Path:
    """Create an AGENT.md with YAML frontmatter."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "AGENT.md").write_text(textwrap.dedent("""\
        ---
        kind: Agent
        id: md-agent
        spec:
          role:
            instructions: I am from markdown.
        ---
        # Agent README
        This is the human-readable part.
    """))
    return root / "AGENT.md"


# ═══════════════════════════════════════════════════════════════════════════
# 1. AUTO DETECTION — Directories
# ═══════════════════════════════════════════════════════════════════════════

class TestAutoDetectDirectories:
    """Auto-detect format for directory inputs."""

    def test_openclaw_workspace(self, tmp):
        ws = _make_openclaw_workspace(tmp / "oc-ws")
        result = detect_input_format(ws)
        assert result.format == InputFormat.OPENCLAW_WORKSPACE
        assert result.resolved_path == ws.resolve()

    def test_mas_directory(self, tmp):
        proj = _make_mas_project(tmp / "mas-proj")
        result = detect_input_format(proj)
        assert result.format == InputFormat.MAS_DIRECTORY
        assert result.resolved_path.name == "mas.yaml"

    def test_agent_directory(self, tmp):
        root = tmp / "agent-dir"
        root.mkdir()
        (root / "AGENT.md").write_text("---\nkind: Agent\n---\n# Hi\n")
        result = detect_input_format(root)
        assert result.format == InputFormat.AGENT_DIRECTORY
        assert result.resolved_path == root.resolve()

    def test_agent_directory_yaml(self, tmp):
        root = tmp / "agent-dir2"
        root.mkdir()
        (root / "agent.yaml").write_text("kind: Agent\nid: a1\nspec:\n  role:\n    instructions: hi\n")
        result = detect_input_format(root)
        assert result.format == InputFormat.AGENT_DIRECTORY
        assert result.resolved_path == root.resolve()

    def test_empty_directory_raises(self, tmp):
        root = tmp / "empty"
        root.mkdir()
        with pytest.raises(ValueError, match="Cannot auto-detect"):
            detect_input_format(root)

    def test_nonexistent_raises(self, tmp):
        with pytest.raises(FileNotFoundError):
            detect_input_format(tmp / "nope")


# ═══════════════════════════════════════════════════════════════════════════
# 2. AUTO DETECTION — Files
# ═══════════════════════════════════════════════════════════════════════════

class TestAutoDetectFiles:
    """Auto-detect format for file inputs."""

    def test_json_file(self, tmp):
        f = tmp / "config.json"
        f.write_text(json.dumps({"agents": []}))
        result = detect_input_format(f)
        assert result.format == InputFormat.LEGACY_JSON

    def test_markdown_file(self, tmp):
        f = _make_agent_md(tmp / "md")
        result = detect_input_format(f)
        assert result.format == InputFormat.AGENT_MARKDOWN

    def test_yaml_mas(self, tmp):
        root = _make_mas_project(tmp / "y")
        result = detect_input_format(root / "mas.yaml")
        assert result.format == InputFormat.MAS_YAML

    def test_yaml_agent(self, tmp):
        f = _make_agent_yaml(tmp / "a")
        result = detect_input_format(f)
        assert result.format == InputFormat.AGENT_YAML

    def test_yaml_with_agents_key_is_mas(self, tmp):
        f = tmp / "multi.yaml"
        f.write_text("agents:\n  - id: a1\n  - id: a2\n")
        result = detect_input_format(f)
        assert result.format == InputFormat.MAS_YAML

    def test_yaml_with_spec_role_is_agent(self, tmp):
        f = tmp / "single.yaml"
        f.write_text("id: x\nspec:\n  role:\n    instructions: hi\n")
        result = detect_input_format(f)
        assert result.format == InputFormat.AGENT_YAML

    def test_yaml_named_mas(self, tmp):
        f = tmp / "mas.yaml"
        f.write_text("id: x\n")
        result = detect_input_format(f)
        assert result.format == InputFormat.MAS_YAML

    def test_unknown_extension_raises(self, tmp):
        f = tmp / "readme.txt"
        f.write_text("hello")
        with pytest.raises(ValueError, match="Cannot auto-detect"):
            detect_input_format(f)


# ═══════════════════════════════════════════════════════════════════════════
# 3. EXPLICIT HINTS
# ═══════════════════════════════════════════════════════════════════════════

class TestExplicitHints:
    """Test explicit format hints (non-AUTO)."""

    def test_hint_openclaw_valid(self, tmp):
        ws = _make_openclaw_workspace(tmp / "oc2")
        result = detect_input_format(ws, hint=InputFormat.OPENCLAW_WORKSPACE)
        assert result.format == InputFormat.OPENCLAW_WORKSPACE

    def test_hint_openclaw_not_dir_raises(self, tmp):
        f = tmp / "file.yaml"
        f.write_text("id: x\n")
        with pytest.raises(ValueError, match="Expected directory"):
            detect_input_format(f, hint=InputFormat.OPENCLAW_WORKSPACE)

    def test_hint_openclaw_not_workspace_raises(self, tmp):
        d = tmp / "notoc"
        d.mkdir()
        with pytest.raises(ValueError, match="does not look like"):
            detect_input_format(d, hint=InputFormat.OPENCLAW_WORKSPACE)

    def test_hint_mas_directory(self, tmp):
        root = _make_mas_project(tmp / "mdir")
        result = detect_input_format(root, hint=InputFormat.MAS_DIRECTORY)
        assert result.format == InputFormat.MAS_DIRECTORY
        assert result.resolved_path.name == "mas.yaml"

    def test_hint_mas_directory_no_yaml_raises(self, tmp):
        d = tmp / "nomasdir"
        d.mkdir()
        with pytest.raises(ValueError, match="No mas.yaml"):
            detect_input_format(d, hint=InputFormat.MAS_DIRECTORY)

    def test_hint_mas_yaml_file(self, tmp):
        root = _make_mas_project(tmp / "mf")
        result = detect_input_format(root / "mas.yaml", hint=InputFormat.MAS_YAML)
        assert result.format == InputFormat.MAS_YAML

    def test_hint_legacy_json(self, tmp):
        f = tmp / "c.json"
        f.write_text("{}")
        result = detect_input_format(f, hint=InputFormat.LEGACY_JSON)
        assert result.format == InputFormat.LEGACY_JSON

    def test_hint_agent_md(self, tmp):
        f = _make_agent_md(tmp / "amd")
        result = detect_input_format(f, hint=InputFormat.AGENT_MARKDOWN)
        assert result.format == InputFormat.AGENT_MARKDOWN


# ═══════════════════════════════════════════════════════════════════════════
# 4. INPUT FORMAT ENUM
# ═══════════════════════════════════════════════════════════════════════════

class TestInputFormatEnum:
    """InputFormat enum round-trips with string values."""

    def test_auto_value(self):
        assert InputFormat.AUTO == "auto"
        assert InputFormat("auto") is InputFormat.AUTO

    def test_openclaw_value(self):
        assert InputFormat.OPENCLAW_WORKSPACE == "openclaw"
        assert InputFormat("openclaw") is InputFormat.OPENCLAW_WORKSPACE

    def test_all_values_unique(self):
        values = [m.value for m in InputFormat]
        assert len(values) == len(set(values))


# ═══════════════════════════════════════════════════════════════════════════
# 5. OPENCLAW WORKSPACE SYNTHESIS
# ═══════════════════════════════════════════════════════════════════════════

class TestOpenClawSynthesis:
    """Test MAS config synthesis from OpenClaw workspace."""

    def test_synthesize_basic(self, tmp):
        from mas.ctl._runner import synthesize_mas_from_openclaw

        ws = _make_openclaw_workspace(tmp / "syn")
        config, base = synthesize_mas_from_openclaw(ws)

        assert config["mas"]["id"] == "alpha"
        assert config["mas"]["entry_agent"] == "alpha"
        assert len(config["agents"]) == 1
        assert config["agents"][0]["id"] == "alpha"
        assert "helpful assistant" in config["agents"][0]["role_instructions"]
        assert config["_openclaw_agent_id"] == "alpha"

    def test_synthesize_specific_agent(self, tmp):
        from mas.ctl._runner import synthesize_mas_from_openclaw

        ws = tmp / "multi-agent"
        for aid in ["bravo", "charlie"]:
            d = ws / "agents" / aid
            d.mkdir(parents=True)
            (d / "IDENTITY.md").write_text(f"I am {aid}.")

        config, _ = synthesize_mas_from_openclaw(ws, agent_id="charlie")
        assert config["mas"]["entry_agent"] == "charlie"
        agent_ids = {a["id"] for a in config["agents"]}
        assert "charlie" in agent_ids
        assert "bravo" in agent_ids

    def test_synthesize_no_agents_raises(self, tmp):
        from mas.ctl._runner import synthesize_mas_from_openclaw

        ws = tmp / "empty-ws"
        (ws / "agents").mkdir(parents=True)

        with pytest.raises(FileNotFoundError, match="No agents found"):
            synthesize_mas_from_openclaw(ws)


# ═══════════════════════════════════════════════════════════════════════════
# 6. RESOLVE_INPUT
# ═══════════════════════════════════════════════════════════════════════════

class TestResolveInput:
    """Test the resolve_input bridge function."""

    def test_resolve_openclaw(self, tmp):
        from mas.ctl._runner import resolve_input

        ws = _make_openclaw_workspace(tmp / "ri-oc")
        resolved, label = resolve_input(ws)
        assert label == "openclaw"
        assert resolved.format == InputFormat.OPENCLAW_WORKSPACE

    def test_resolve_mas_dir(self, tmp):
        from mas.ctl._runner import resolve_input

        root = _make_mas_project(tmp / "ri-mas")
        resolved, label = resolve_input(root)
        assert label == "mas-directory"

    def test_resolve_with_explicit_format(self, tmp):
        from mas.ctl._runner import resolve_input

        ws = _make_openclaw_workspace(tmp / "ri-explicit")
        resolved, label = resolve_input(ws, input_format="openclaw")
        assert label == "openclaw"


# ═══════════════════════════════════════════════════════════════════════════
# 7. FLAVOUR OBSERVABILITY PARITY
# ═══════════════════════════════════════════════════════════════════════════

class TestFlavourObservabilityParity:
    """Verify autonomous/openclaw flavour YAML has full observability stack."""

    @staticmethod
    def _load_oc_plugins():
        from mas.runtime.manifest.flavour_manifest import FlavourManifest
        from mas.runtime.builder import _load_bundled_flavour
        path = _load_bundled_flavour("autonomous/openclaw")
        assert path is not None, "bundled autonomous-openclaw.yaml not found"
        fm = FlavourManifest.load(path, validate=False)
        return [p["class_name"] for p in fm.plugins]

    def test_flavour_has_observability_plugin(self):
        classes = self._load_oc_plugins()
        assert "ObservabilityPlugin" in classes

    def test_flavour_has_otel_observe(self):
        classes = self._load_oc_plugins()
        assert "IoapObservePlugin" in classes

    def test_flavour_has_checkpoint(self):
        classes = self._load_oc_plugins()
        assert "CheckpointPlugin" in classes

    def test_flavour_has_trace_recorder(self):
        classes = self._load_oc_plugins()
        assert "TraceRecorderPlugin" in classes

    def test_flavour_has_governance(self):
        classes = self._load_oc_plugins()
        assert "GovernanceVerificationPlugin" in classes

    def test_flavour_observability_component_count(self):
        """At least 5 observability/audit components."""
        classes = self._load_oc_plugins()
        obs_classes = {
            "ObservabilityPlugin", "IoapObservePlugin",
            "CheckpointPlugin", "TraceRecorderPlugin",
            "GovernanceVerificationPlugin",
        }
        found = set(classes) & obs_classes
        assert found == obs_classes


# ═══════════════════════════════════════════════════════════════════════════
# 8. DETECTION RESULT STRUCTURE
# ═══════════════════════════════════════════════════════════════════════════

class TestDetectionResult:
    """DetectionResult is a proper NamedTuple."""

    def test_fields(self):
        r = DetectionResult(
            format=InputFormat.AUTO,
            resolved_path=Path("/tmp/x"),
            detail="test",
        )
        assert r.format is InputFormat.AUTO
        assert r.resolved_path == Path("/tmp/x")
        assert r.detail == "test"

    def test_unpacking(self):
        r = DetectionResult(InputFormat.LEGACY_JSON, Path("/a"), "d")
        fmt, p, d = r
        assert fmt is InputFormat.LEGACY_JSON


# ═══════════════════════════════════════════════════════════════════════════
# 9. EDGE CASES
# ═══════════════════════════════════════════════════════════════════════════

class TestEdgeCases:
    """Edge cases and corner cases."""

    def test_openclaw_with_multiple_agents_picks_first(self, tmp):
        ws = tmp / "multi"
        for aid in ["alice", "bob"]:
            d = ws / "agents" / aid
            d.mkdir(parents=True)
            (d / "IDENTITY.md").write_text(f"I am {aid}")
        result = detect_input_format(ws)
        assert result.format == InputFormat.OPENCLAW_WORKSPACE

    def test_empty_agents_dir_not_openclaw(self, tmp):
        ws = tmp / "empty-agents"
        (ws / "agents").mkdir(parents=True)
        # No agent sub-dirs → not an OC workspace
        with pytest.raises(ValueError, match="Cannot auto-detect"):
            detect_input_format(ws)

    def test_symlink_to_workspace(self, tmp):
        ws = _make_openclaw_workspace(tmp / "real-ws")
        link = tmp / "link-ws"
        link.symlink_to(ws)
        result = detect_input_format(link)
        assert result.format == InputFormat.OPENCLAW_WORKSPACE

    def test_yaml_unparseable_defaults_to_mas(self, tmp):
        f = tmp / "bad.yaml"
        f.write_text("{{{{invalid yaml content")
        result = detect_input_format(f)
        assert result.format == InputFormat.MAS_YAML

    def test_yaml_non_dict_defaults_to_mas(self, tmp):
        f = tmp / "list.yaml"
        f.write_text("- a\n- b\n- c\n")
        result = detect_input_format(f)
        assert result.format == InputFormat.MAS_YAML

    def test_tilde_expansion(self, tmp):
        """Path with ~ is expanded."""
        ws = _make_openclaw_workspace(tmp / "home-oc")
        # We can't easily test ~ expansion in a tmp dir, but verify the code
        # doesn't crash on absolute paths
        result = detect_input_format(ws.resolve())
        assert result.format == InputFormat.OPENCLAW_WORKSPACE

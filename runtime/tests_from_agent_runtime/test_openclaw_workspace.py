"""Tests for OpenClaw workspace loading and MAS manifest equivalence.

Verifies that loading an OC workspace directory produces the same runtime
memory structures as loading an equivalent MAS YAML manifest with
``flavour: autonomous/openclaw``.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest


# =====================================================================
# Helpers — create OC workspace / MAS manifest on disk in tmpdir
# =====================================================================

IDENTITY_TEXT = "You are a senior SRE agent specializing in incident triage."
AGENTS_TEXT = "## Sub-agents\n- analyzer: root cause analysis\n- reporter: incident reporting"
MEMORY_TEXT = "# Persistent Notes\n- User prefers JSON output\n- Last incident: DB-2024-001"

EXTRA_MEMORY_TEXT = "# Extra notes\nRemember to check alertmanager."


def _create_oc_workspace(
    root: Path,
    agent_id: str = "sre-triage",
    *,
    identity: str = IDENTITY_TEXT,
    agents: str = AGENTS_TEXT,
    memory: str = MEMORY_TEXT,
    extra_memory: bool = False,
    sessions: bool = False,
) -> Path:
    """Create a minimal OpenClaw workspace under *root*."""
    agent_dir = root / "agents" / agent_id
    agent_dir.mkdir(parents=True)

    if identity:
        (agent_dir / "IDENTITY.md").write_text(identity)
    if agents:
        (agent_dir / "AGENTS.md").write_text(agents)
    if memory:
        (agent_dir / "MEMORY.md").write_text(memory)
    if extra_memory:
        mem_dir = agent_dir / "memory"
        mem_dir.mkdir()
        (mem_dir / "extra.md").write_text(EXTRA_MEMORY_TEXT)
    if sessions:
        sess_dir = agent_dir / "sessions"
        sess_dir.mkdir()
        (sess_dir / "sessions.json").write_text("{}")

    return root


def _create_mas_manifest(
    root: Path,
    agent_id: str = "sre-triage",
    *,
    identity: str = IDENTITY_TEXT,
) -> Path:
    """Create a minimal MAS YAML manifest equivalent to the OC workspace."""
    manifest_path = root / "agent.yaml"
    import yaml
    manifest = {
        "id": agent_id,
        "name": agent_id,
        "kind": "Agent",
        "flavour": "autonomous/openclaw",
        "spec": {
            "role": {
                "instructions": identity,
            },
        },
    }
    manifest_path.write_text(yaml.dump(manifest, default_flow_style=False))
    return manifest_path


# =====================================================================
# Detection
# =====================================================================


class TestOpenClawDetection:

    def test_detects_oc_workspace(self):
        from mas.runtime.plugins.openclaw_workspace_loader import is_openclaw_workspace
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            assert is_openclaw_workspace(root) is True

    def test_rejects_empty_dir(self):
        from mas.runtime.plugins.openclaw_workspace_loader import is_openclaw_workspace
        with tempfile.TemporaryDirectory() as tmpdir:
            assert is_openclaw_workspace(Path(tmpdir)) is False

    def test_rejects_agents_dir_without_signature_files(self):
        from mas.runtime.plugins.openclaw_workspace_loader import is_openclaw_workspace
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "agents" / "empty-agent").mkdir(parents=True)
            assert is_openclaw_workspace(root) is False

    def test_detects_with_only_memory_md(self):
        from mas.runtime.plugins.openclaw_workspace_loader import is_openclaw_workspace
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            agent_dir = root / "agents" / "minimal"
            agent_dir.mkdir(parents=True)
            (agent_dir / "MEMORY.md").write_text("notes")
            assert is_openclaw_workspace(root) is True


class TestAgentDiscovery:

    def test_discover_single_agent(self):
        from mas.runtime.plugins.openclaw_workspace_loader import discover_agents
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, agent_id="my-agent")
            assert discover_agents(root) == ["my-agent"]

    def test_discover_multiple_agents(self):
        from mas.runtime.plugins.openclaw_workspace_loader import discover_agents
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, agent_id="agent-a")
            (root / "agents" / "agent-b").mkdir()
            (root / "agents" / "agent-b" / "IDENTITY.md").write_text("B")
            agents = discover_agents(root)
            assert agents == ["agent-a", "agent-b"]

    def test_discover_empty(self):
        from mas.runtime.plugins.openclaw_workspace_loader import discover_agents
        with tempfile.TemporaryDirectory() as tmpdir:
            assert discover_agents(Path(tmpdir)) == []


# =====================================================================
# Manifest synthesis
# =====================================================================


class TestManifestSynthesis:

    def test_synthesizes_manifest_from_identity(self):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            manifest, agent_id, workspace = load_workspace_manifest(root)

            assert agent_id == "sre-triage"
            assert manifest["flavour"] == "autonomous/openclaw"
            assert manifest["spec"]["role"]["instructions"] == IDENTITY_TEXT
            assert manifest["_source"] == "openclaw_workspace"

    def test_synthesizes_manifest_specific_agent(self):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, agent_id="agent-a")
            (root / "agents" / "agent-b").mkdir()
            (root / "agents" / "agent-b" / "IDENTITY.md").write_text("Agent B identity")

            manifest, agent_id, workspace = load_workspace_manifest(root, agent_id="agent-b")
            assert agent_id == "agent-b"
            assert manifest["spec"]["role"]["instructions"] == "Agent B identity"

    def test_raises_for_missing_agent(self):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            with pytest.raises(FileNotFoundError, match="not found"):
                load_workspace_manifest(root, agent_id="nonexistent")

    def test_workspace_is_file_workspace(self):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        from mas.runtime.workspace import FileWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            _, _, workspace = load_workspace_manifest(root)
            assert isinstance(workspace, FileWorkspace)

    def test_no_instructions_when_identity_missing(self):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            agent_dir = root / "agents" / "minimal"
            agent_dir.mkdir(parents=True)
            (agent_dir / "MEMORY.md").write_text("notes only")

            manifest, agent_id, _ = load_workspace_manifest(root)
            assert "instructions" not in manifest["spec"]["role"]


# =====================================================================
# Builder integration
# =====================================================================


class TestBuilderOpenClawWorkspace:

    def test_from_manifest_detects_oc_workspace(self):
        """from_manifest on an OC workspace dir should not raise."""
        from mas.runtime.builder import AgentBuilder
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            builder = AgentBuilder.from_manifest(str(root))
            assert builder.agent_id == "sre-triage"

    def test_builder_forces_openclaw_flavour(self):
        """Builder should use autonomous/openclaw when loading OC workspace."""
        from mas.runtime.builder import AgentBuilder
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            builder = AgentBuilder.from_manifest(str(root))
            # The builder should have the OC workspace metadata
            assert hasattr(builder, "_oc_manifest")
            assert builder._oc_manifest["flavour"] == "autonomous/openclaw"

    def test_builder_has_context_facet_provider(self):
        """Builder should register ContextFacetProvider from OC workspace facets."""
        from mas.runtime.builder import AgentBuilder
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            builder = AgentBuilder.from_manifest(str(root))

            facet_providers = [
                p for p in builder._plugins
                if isinstance(p, ContextFacetProvider)
            ]
            assert len(facet_providers) == 1

    def test_builder_has_openclaw_facets(self):
        """Builder should register ContextFacetProvider with OC workspace facets."""
        from mas.runtime.builder import AgentBuilder
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            builder = AgentBuilder.from_manifest(str(root))

            facet_providers = [
                p for p in builder._plugins
                if isinstance(p, ContextFacetProvider)
            ]
            assert len(facet_providers) == 1
            # Should have 6 OC facets (identity, soul, user_profile, agents, tools, memory)
            assert len(facet_providers[0].facets) == 6

    def test_builder_replaces_session_store_workspace(self):
        """FileSessionStore should point to the OC workspace directory."""
        from mas.runtime.builder import AgentBuilder

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            builder = AgentBuilder.from_manifest(str(root))

            session_stores = [
                p for p in builder._plugins
                if type(p).__name__ == "FileSessionStore"
            ]
            assert len(session_stores) >= 1
            # The session store should use the OC workspace directory
            store = session_stores[0]
            assert store._state_dir == str(root)

    def test_builder_with_explicit_agent_id(self):
        """from_manifest should respect agent_id parameter."""
        from mas.runtime.builder import AgentBuilder
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, agent_id="agent-a")
            (root / "agents" / "agent-b").mkdir()
            (root / "agents" / "agent-b" / "IDENTITY.md").write_text("B identity")

            builder = AgentBuilder.from_manifest(str(root), agent_id="agent-b")
            assert builder.agent_id == "agent-b"

    def test_builder_with_flavour_override(self):
        """Explicit flavour should override autonomous/openclaw default."""
        from mas.runtime.builder import AgentBuilder
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            builder = AgentBuilder.from_manifest(str(root), flavour="local")
            # Builder was created — flavour override accepted
            assert builder.agent_id == "sre-triage"


# =====================================================================
# Equivalence: OC workspace vs MAS manifest produce same context parts
# =====================================================================


class TestEquivalence:

    def test_identity_produces_same_system_header(self):
        """IDENTITY.md in OC workspace → same ContextPart as spec.role.instructions."""
        from mas.runtime.builder import ManifestPromptProvider
        from mas.runtime.plugins.role_instructions_provider import RoleInstructionsProvider
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, identity=IDENTITY_TEXT)

            # --- OC workspace path ---
            oc_manifest, _, _ = load_workspace_manifest(root)
            oc_prompt = ManifestPromptProvider(oc_manifest, root)
            oc_role = RoleInstructionsProvider(prompt_provider=oc_prompt)
            oc_parts = oc_role.collect_context()

            # --- MAS manifest path ---
            mas_manifest = {
                "spec": {"role": {"instructions": IDENTITY_TEXT}}
            }
            mas_prompt = ManifestPromptProvider(mas_manifest)
            mas_role = RoleInstructionsProvider(prompt_provider=mas_prompt)
            mas_parts = mas_role.collect_context()

            # Both should produce identical context parts
            assert len(oc_parts) == 1
            assert len(mas_parts) == 1
            assert oc_parts[0].content == mas_parts[0].content
            assert oc_parts[0].placement == mas_parts[0].placement == ContextPlacement.SYSTEM_HEADER
            assert oc_parts[0].priority == mas_parts[0].priority == 0
            assert oc_parts[0].pinned == mas_parts[0].pinned is True

    def test_workspace_files_produce_context_parts(self):
        """OC workspace AGENTS.md and MEMORY.md → correct context parts."""
        from mas.runtime.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.runtime.workspace import FileWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)

            workspace = FileWorkspace(str(root))
            provider = WorkspaceContextProvider(workspace=workspace, agent_id="sre-triage")
            parts = provider.collect_context()

            # Should have IDENTITY.md (SYSTEM_HEADER), AGENTS.md (SYSTEM_AGENTS), MEMORY.md (SYSTEM_MEMORY)
            placements = {p.metadata["workspace_file"]: p.placement for p in parts}
            assert placements["IDENTITY.md"] == ContextPlacement.SYSTEM_HEADER
            assert placements["AGENTS.md"] == ContextPlacement.SYSTEM_AGENTS
            assert placements["MEMORY.md"] == ContextPlacement.SYSTEM_MEMORY

    def test_session_round_trip_through_workspace(self):
        """Sessions written via FileWorkspace are readable with the OC layout."""
        from mas.runtime.workspace import FileWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, sessions=True)
            workspace = FileWorkspace(str(root))

            # Write a session
            session_data = json.dumps({"messages": [{"role": "user", "content": "hello"}]})
            workspace.write_session("sre-triage", "sess-1", session_data)

            # Verify file at expected OC layout path
            expected = root / "agents" / "sre-triage" / "sessions" / "sess-1" / "messages.json"
            assert expected.exists()
            assert json.loads(expected.read_text())["messages"][0]["content"] == "hello"

            # Read back through workspace
            raw = workspace.read_session("sre-triage", "sess-1")
            assert json.loads(raw)["messages"][0]["role"] == "user"

    def test_memory_file_round_trip(self):
        """MEMORY.md round-trip via FileWorkspace matches OC layout."""
        from mas.runtime.workspace import FileWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            workspace = FileWorkspace(str(root))

            mf = workspace.read_memory_file("sre-triage", "MEMORY.md")
            assert "DB-2024-001" in mf.content

            workspace.write_memory_file("sre-triage", "Updated memory", "MEMORY.md")
            mf2 = workspace.read_memory_file("sre-triage", "MEMORY.md")
            assert mf2.content == "Updated memory"

    def test_full_builder_produces_same_plugin_types(self):
        """OC workspace builder and YAML manifest builder register same plugin types."""
        from mas.runtime.builder import AgentBuilder

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root)
            oc_builder = AgentBuilder.from_manifest(str(root))

        with tempfile.TemporaryDirectory() as tmpdir:
            mas_manifest_path = _create_mas_manifest(Path(tmpdir))
            mas_builder = AgentBuilder.from_manifest(str(mas_manifest_path))

        oc_types = {type(p).__name__ for p in oc_builder._plugins}
        mas_types = {type(p).__name__ for p in mas_builder._plugins}

        # OC builder uses ContextFacetProvider (facet-based, generic)
        assert "ContextFacetProvider" in oc_types
        assert "ManifestPromptProvider" in oc_types

        # MAS builder uses legacy RoleInstructionsProvider (backward compat)
        assert "ManifestPromptProvider" in mas_types
        assert "RoleInstructionsProvider" in mas_types

        # Common memory plugins from autonomous/openclaw flavour
        for plugin_type in [
            "FileSessionStore",
            "SemanticMemoryPlugin",
            "ChunkedCompactionStrategy",
            "MemoryEnginePlugin",
            "MemoryContextPlugin",
            "ContextAssemblerPlugin",
        ]:
            assert plugin_type in oc_types, f"Missing {plugin_type} in OC builder"
            assert plugin_type in mas_types, f"Missing {plugin_type} in MAS builder"


# =====================================================================
# Edge cases
# =====================================================================


class TestEdgeCases:

    def test_workspace_with_no_identity(self):
        """OC workspace without IDENTITY.md still loads (no system prompt)."""
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            agent_dir = root / "agents" / "minimal"
            agent_dir.mkdir(parents=True)
            (agent_dir / "MEMORY.md").write_text("notes")

            manifest, _, _ = load_workspace_manifest(root)
            assert "instructions" not in manifest["spec"]["role"]

    def test_workspace_with_empty_files(self):
        """Empty workspace files are treated as absent."""
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            agent_dir = root / "agents" / "empty-files"
            agent_dir.mkdir(parents=True)
            (agent_dir / "IDENTITY.md").write_text("")
            (agent_dir / "AGENTS.md").write_text("   ")  # whitespace only

            manifest, _, _ = load_workspace_manifest(root)
            assert "instructions" not in manifest["spec"]["role"]

    def test_yaml_manifest_in_oc_workspace_takes_precedence(self):
        """If OC workspace also has agent.yaml, the YAML manifest wins."""
        from mas.runtime.builder import AgentBuilder

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, identity="OC identity")

            # Also add agent.yaml — should take precedence
            import yaml
            manifest = {
                "id": "yaml-agent",
                "spec": {
                    "role": {"instructions": "YAML identity"},
                },
            }
            (root / "agent.yaml").write_text(yaml.dump(manifest))

            builder = AgentBuilder.from_manifest(str(root))
            # agent.yaml found first → uses manifest path, NOT OC workspace
            assert builder.agent_id == "yaml-agent"

    def test_non_oc_dir_without_manifest_raises(self):
        """Directory that is neither OC workspace nor has manifest → error."""
        from mas.runtime.builder import AgentBuilder

        with tempfile.TemporaryDirectory() as tmpdir:
            with pytest.raises(FileNotFoundError, match="No manifest"):
                AgentBuilder.from_manifest(tmpdir)


# =====================================================================
# Flat layout (agents directly under workspace root, no agents/ subdir)
# =====================================================================


def _create_flat_oc_workspace(
    root: Path,
    agent_ids: list[str] | None = None,
) -> Path:
    """Create an OC workspace with flat layout (no agents/ subdirectory)."""
    agent_ids = agent_ids or ["trip-planner-moderator", "trip-schedule-agent"]
    for aid in agent_ids:
        agent_dir = root / aid
        agent_dir.mkdir(parents=True, exist_ok=True)
        (agent_dir / "IDENTITY.md").write_text(f"You are {aid}.")
        (agent_dir / "AGENTS.md").write_text(f"# Agents for {aid}")
    return root


class TestFlatLayoutDetection:

    def test_detects_flat_oc_workspace(self):
        from mas.runtime.plugins.openclaw_workspace_loader import is_openclaw_workspace
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_flat_oc_workspace(root)
            assert is_openclaw_workspace(root) is True

    def test_discovers_agents_flat(self):
        from mas.runtime.plugins.openclaw_workspace_loader import discover_agents
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_flat_oc_workspace(root, ["agent-a", "agent-b", "agent-c"])
            agents = discover_agents(root)
            assert agents == ["agent-a", "agent-b", "agent-c"]

    def test_load_manifest_flat(self):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_flat_oc_workspace(root, ["my-agent"])
            manifest, resolved_id, workspace = load_workspace_manifest(root)
            assert resolved_id == "my-agent"
            assert manifest["spec"]["role"]["instructions"] == "You are my-agent."

    def test_canonical_layout_still_works(self):
        """Canonical layout (agents/ subdir) is not broken."""
        from mas.runtime.plugins.openclaw_workspace_loader import (
            is_openclaw_workspace,
            discover_agents,
            load_workspace_manifest,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _create_oc_workspace(root, "test-agent")
            assert is_openclaw_workspace(root) is True
            agents = discover_agents(root)
            assert "test-agent" in agents
            manifest, resolved_id, _ = load_workspace_manifest(root)
            assert resolved_id == "test-agent"

    def test_canonical_takes_precedence_over_flat(self):
        """If both agents/ subdir and flat layout exist, agents/ wins."""
        from mas.runtime.plugins.openclaw_workspace_loader import discover_agents
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            # Canonical: agents/canonical-agent
            (root / "agents" / "canonical-agent").mkdir(parents=True)
            (root / "agents" / "canonical-agent" / "IDENTITY.md").write_text("canonical")
            # Flat: flat-agent
            (root / "flat-agent").mkdir()
            (root / "flat-agent" / "IDENTITY.md").write_text("flat")
            agents = discover_agents(root)
            # Only canonical should be found (agents/ takes precedence)
            assert "canonical-agent" in agents
            assert "flat-agent" not in agents


# =====================================================================
# Multi-agent workspace + delegation parsing
# =====================================================================

class TestMultiAgentWorkspace:
    """Tests for load_all_agents and parse_delegations_from_agents_md."""

    def test_load_all_agents_discovers_all(self, tmp_path: Path):
        root = tmp_path / "ws"
        # Create 3 agents
        for name in ["moderator", "schedule-agent", "concierge-agent"]:
            d = root / "agents" / name
            d.mkdir(parents=True)
            (d / "IDENTITY.md").write_text(f"I am {name}")
        # moderator has AGENTS.md listing the others
        (root / "agents" / "moderator" / "AGENTS.md").write_text(
            "# Active Subagents\n"
            "- schedule-agent: planning\n"
            "- concierge-agent: recommendations\n"
        )
        from mas.runtime.plugins.openclaw_workspace_loader import load_all_agents
        manifests = load_all_agents(root)
        assert len(manifests) == 3
        ids = {m["id"] for m in manifests}
        assert ids == {"moderator", "schedule-agent", "concierge-agent"}

    def test_delegation_parsed_from_agents_md(self, tmp_path: Path):
        root = tmp_path / "ws"
        for name in ["broker", "worker-a", "worker-b"]:
            d = root / "agents" / name
            d.mkdir(parents=True)
            (d / "IDENTITY.md").write_text(f"I am {name}")
        (root / "agents" / "broker" / "AGENTS.md").write_text(
            "## Subagents\n- worker-a: does A\n- worker-b: does B\n"
        )
        from mas.runtime.plugins.openclaw_workspace_loader import load_all_agents
        manifests = load_all_agents(root)
        broker = next(m for m in manifests if m["id"] == "broker")
        assert set(broker["_delegates_to"]) == {"worker-a", "worker-b"}
        worker = next(m for m in manifests if m["id"] == "worker-a")
        assert worker["_delegates_to"] == []

    def test_parse_delegations_ignores_non_agents(self):
        from mas.runtime.plugins.openclaw_workspace_loader import parse_delegations_from_agents_md
        text = "## Subagents\n- real-agent: desc\n- fake-name: desc\n"
        result = parse_delegations_from_agents_md(text, ["real-agent", "other"])
        assert result == ["real-agent"]

    def test_load_all_agents_flat_layout(self, tmp_path: Path):
        root = tmp_path / "ws"
        for name in ["alpha", "beta"]:
            d = root / name
            d.mkdir(parents=True)
            (d / "IDENTITY.md").write_text(f"I am {name}")
        from mas.runtime.plugins.openclaw_workspace_loader import load_all_agents
        manifests = load_all_agents(root)
        assert len(manifests) == 2

    def test_load_all_agents_empty_workspace(self, tmp_path: Path):
        root = tmp_path / "ws"
        root.mkdir()
        from mas.runtime.plugins.openclaw_workspace_loader import load_all_agents
        assert load_all_agents(root) == []

    def test_real_trip_planner_workspace(self):
        ws = Path(__file__).resolve().parent.parent.parent / "labs" / "openclaw.lab" / "workspaces" / "trip-planner"
        if not ws.exists():
            pytest.skip("Trip planner workspace not available")
        from mas.runtime.plugins.openclaw_workspace_loader import load_all_agents
        manifests = load_all_agents(ws)
        assert len(manifests) == 4
        ids = {m["id"] for m in manifests}
        assert ids == {"trip-concierge-agent", "trip-itinerary-agent", "trip-planner-moderator", "trip-schedule-agent"}
        mod = next(m for m in manifests if m["id"] == "trip-planner-moderator")
        assert set(mod["_delegates_to"]) == {"trip-schedule-agent", "trip-itinerary-agent", "trip-concierge-agent"}

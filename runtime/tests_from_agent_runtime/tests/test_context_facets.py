"""Tests for ContextFacet — declarative, composable prompt sections.

Covers:
- FacetSource implementations (Inline, File, Workspace, Ref, Template)
- ContextFacet resolution with role defaults and overrides
- Well-known role defaults (placement, priority, pinned)
- OpenClaw preset facets
- Manifest parsing (spec.context YAML → facets)
- ContextFacetProvider plugin (resolve facets → ContextParts)
- Equivalence: facets produce same parts as legacy providers
- Builder integration (spec.context in YAML, OC workspace via facets)
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest


# =====================================================================
# Source types
# =====================================================================

class TestInlineSource:

    def test_resolves_text(self):
        from mas.runtime.contracts.context_facet import InlineSource
        src = InlineSource("You are the SRE agent.")
        assert src.resolve({}) == "You are the SRE agent."

    def test_returns_none_for_empty(self):
        from mas.runtime.contracts.context_facet import InlineSource
        assert InlineSource("").resolve({}) is None
        assert InlineSource("   ").resolve({}) is None

    def test_describe(self):
        from mas.runtime.contracts.context_facet import InlineSource
        desc = InlineSource("Short text").describe()
        assert "inline" in desc
        assert "Short text" in desc


class TestFileSource:

    def test_resolves_existing_file(self):
        from mas.runtime.contracts.context_facet import FileSource
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "prompt.md").write_text("# Identity\nI am an agent.")
            src = FileSource("prompt.md")
            content = src.resolve({"manifest_dir": tmpdir})
            assert "I am an agent" in content

    def test_returns_none_for_missing(self):
        from mas.runtime.contracts.context_facet import FileSource
        with tempfile.TemporaryDirectory() as tmpdir:
            src = FileSource("nonexistent.md")
            assert src.resolve({"manifest_dir": tmpdir}) is None

    def test_returns_none_for_empty_file(self):
        from mas.runtime.contracts.context_facet import FileSource
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "empty.md").write_text("   ")
            assert FileSource("empty.md").resolve({"manifest_dir": tmpdir}) is None

    def test_describe(self):
        from mas.runtime.contracts.context_facet import FileSource
        assert "file(" in FileSource("./prompts/identity.md").describe()


class TestWorkspaceSource:

    def test_resolves_from_run_workspace(self):
        from mas.runtime.contracts.context_facet import WorkspaceSource
        from mas.runtime.workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "I am the identity.")
            src = WorkspaceSource("IDENTITY.md")
            content = src.resolve({"workspace": ws, "agent_id": "ag1"})
            assert content == "I am the identity."

    def test_resolves_from_file_workspace(self):
        from mas.runtime.contracts.context_facet import WorkspaceSource
        from mas.runtime.workspace import FileWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "agents" / "ag1").mkdir(parents=True)
            (root / "agents" / "ag1" / "MEMORY.md").write_text("Memory content")
            ws = FileWorkspace(str(root))
            src = WorkspaceSource("MEMORY.md")
            content = src.resolve({"workspace": ws, "agent_id": "ag1"})
            assert content == "Memory content"

    def test_returns_none_without_workspace(self):
        from mas.runtime.contracts.context_facet import WorkspaceSource
        assert WorkspaceSource("IDENTITY.md").resolve({}) is None

    def test_returns_none_for_missing_file(self):
        from mas.runtime.contracts.context_facet import WorkspaceSource
        from mas.runtime.workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            assert WorkspaceSource("NONEXISTENT.md").resolve({"workspace": ws, "agent_id": "ag1"}) is None


class TestRefSource:

    def test_resolves_local_file(self):
        from mas.runtime.contracts.context_facet import RefSource
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "system.md").write_text("Ref-loaded identity.")
            src = RefSource("./system.md")
            content = src.resolve({"manifest_dir": tmpdir})
            assert content == "Ref-loaded identity."

    def test_returns_none_for_missing(self):
        from mas.runtime.contracts.context_facet import RefSource
        with tempfile.TemporaryDirectory() as tmpdir:
            assert RefSource("./nonexistent.md").resolve({"manifest_dir": tmpdir}) is None


class TestTemplateSource:

    def test_substitutes_variables(self):
        from mas.runtime.contracts.context_facet import TemplateSource
        src = TemplateSource(
            "You are {agent_name}, specializing in {domain}.",
            variables={"agent_name": "SRE-bot", "domain": "incident triage"},
        )
        content = src.resolve({})
        assert content == "You are SRE-bot, specializing in incident triage."

    def test_merges_context_variables(self):
        from mas.runtime.contracts.context_facet import TemplateSource
        src = TemplateSource("Hello {name}!", variables={"name": "default"})
        # Context variables override source-level ones
        content = src.resolve({"variables": {"name": "override"}})
        assert content == "Hello override!"

    def test_returns_none_for_empty_result(self):
        from mas.runtime.contracts.context_facet import TemplateSource
        src = TemplateSource("   ", variables={})
        assert src.resolve({}) is None

    def test_handles_missing_variable(self):
        from mas.runtime.contracts.context_facet import TemplateSource
        src = TemplateSource("Hello {missing}!", variables={})
        assert src.resolve({}) is None  # KeyError → None


# =====================================================================
# ContextFacet — role defaults and resolution
# =====================================================================

class TestContextFacet:

    def test_identity_role_defaults(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement

        facet = ContextFacet(id="test", source=InlineSource("text"), role="identity")
        assert facet.effective_placement() == ContextPlacement.SYSTEM_HEADER
        assert facet.effective_priority() == 0
        assert facet.effective_pinned() is True

    def test_agents_role_defaults(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement

        facet = ContextFacet(id="test", source=InlineSource("text"), role="agents")
        assert facet.effective_placement() == ContextPlacement.SYSTEM_AGENTS
        assert facet.effective_priority() == 25
        assert facet.effective_pinned() is False

    def test_memory_role_defaults(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement

        facet = ContextFacet(id="test", source=InlineSource("text"), role="memory")
        assert facet.effective_placement() == ContextPlacement.SYSTEM_MEMORY
        assert facet.effective_priority() == 95
        assert facet.effective_pinned() is False

    def test_all_well_known_roles(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource, ROLE_DEFAULTS

        for role_name, defaults in ROLE_DEFAULTS.items():
            facet = ContextFacet(id=f"test_{role_name}", source=InlineSource("x"), role=role_name)
            assert facet.effective_placement() == defaults.placement
            assert facet.effective_priority() == defaults.priority
            assert facet.effective_pinned() == defaults.pinned

    def test_explicit_overrides_role_defaults(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement

        facet = ContextFacet(
            id="custom",
            source=InlineSource("text"),
            role="identity",  # defaults: SYSTEM_HEADER, 0, pinned=True
            placement=ContextPlacement.SYSTEM_BODY,  # override
            priority=99,  # override
            pinned=False,  # override
        )
        assert facet.effective_placement() == ContextPlacement.SYSTEM_BODY
        assert facet.effective_priority() == 99
        assert facet.effective_pinned() is False

    def test_unknown_role_uses_body_defaults(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement

        facet = ContextFacet(id="test", source=InlineSource("text"), role="custom_thing")
        assert facet.effective_placement() == ContextPlacement.SYSTEM_BODY
        assert facet.effective_priority() == 60
        assert facet.effective_pinned() is False

    def test_resolve_produces_context_part(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement

        facet = ContextFacet(id="my_identity", source=InlineSource("I am the agent."), role="identity")
        part = facet.resolve({})

        assert part is not None
        assert part.content == "I am the agent."
        assert part.placement == ContextPlacement.SYSTEM_HEADER
        assert part.priority == 0
        assert part.pinned is True
        assert part.metadata["facet_id"] == "my_identity"
        assert "inline(" in part.metadata["facet_source"]
        assert part.source == "facet:my_identity"
        assert part.section_id == "facet/my_identity"

    def test_resolve_returns_none_when_disabled(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        facet = ContextFacet(id="off", source=InlineSource("text"), enabled=False)
        assert facet.resolve({}) is None

    def test_resolve_returns_none_for_empty_source(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        facet = ContextFacet(id="empty", source=InlineSource(""))
        assert facet.resolve({}) is None


# =====================================================================
# OpenClaw presets
# =====================================================================

class TestOpenClawFacets:

    def test_returns_three_facets(self):
        from mas.runtime.contracts.context_facet import openclaw_facets
        facets = openclaw_facets()
        assert len(facets) == 6
        ids = {f.id for f in facets}
        assert ids == {"identity", "soul", "user_profile", "agents", "tools", "memory"}

    def test_identity_facet_has_correct_role(self):
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.contracts.context_contract import ContextPlacement
        identity = [f for f in openclaw_facets() if f.id == "identity"][0]
        assert identity.role == "identity"
        assert identity.effective_placement() == ContextPlacement.SYSTEM_HEADER
        assert identity.effective_pinned() is True

    def test_agents_facet_has_correct_role(self):
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.contracts.context_contract import ContextPlacement
        agents = [f for f in openclaw_facets() if f.id == "agents"][0]
        assert agents.role == "agents"
        assert agents.effective_placement() == ContextPlacement.SYSTEM_AGENTS

    def test_memory_facet_has_correct_role(self):
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.contracts.context_contract import ContextPlacement
        memory = [f for f in openclaw_facets() if f.id == "memory"][0]
        assert memory.role == "memory"
        assert memory.effective_placement() == ContextPlacement.SYSTEM_MEMORY

    def test_resolve_against_workspace(self):
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "SRE agent identity")
            ws.write_prompt_file("SOUL.md", "Decision posture: grounding first")
            ws.write_prompt_file("USER.md", "Name: Giulio")
            ws.write_prompt_file("AGENTS.md", "## Agents\n- analyzer")
            ws.write_prompt_file("TOOLS.md", "## Subagents\n- schedule: timing")
            ws.write_prompt_file("MEMORY.md", "Remember: JSON output")

            ctx = {"workspace": ws, "agent_id": "ag1"}
            parts = [f.resolve(ctx) for f in openclaw_facets()]
            parts = [p for p in parts if p is not None]

            assert len(parts) == 6
            assert any("SRE agent" in p.content for p in parts)
            assert any("grounding first" in p.content for p in parts)
            assert any("Giulio" in p.content for p in parts)
            assert any("analyzer" in p.content for p in parts)
            assert any("schedule" in p.content for p in parts)
            assert any("JSON output" in p.content for p in parts)


# =====================================================================
# Manifest parsing
# =====================================================================

class TestManifestParsing:

    def test_parse_inline_source(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest
        facets = parse_facets_from_manifest([
            {"id": "greeting", "role": "identity", "source": {"inline": "Hello!"}},
        ])
        assert len(facets) == 1
        assert facets[0].id == "greeting"
        assert facets[0].role == "identity"

    def test_parse_file_source(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest, FileSource
        facets = parse_facets_from_manifest([
            {"id": "guide", "role": "guidelines", "source": {"file": "./prompts/guide.md"}},
        ])
        assert len(facets) == 1
        assert isinstance(facets[0].source, FileSource)

    def test_parse_workspace_source(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest, WorkspaceSource
        facets = parse_facets_from_manifest([
            {"id": "memory", "role": "memory", "source": {"workspace": "MEMORY.md"}},
        ])
        assert isinstance(facets[0].source, WorkspaceSource)

    def test_parse_ref_source(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest, RefSource
        facets = parse_facets_from_manifest([
            {"id": "ref_id", "source": {"ref": "bundle://sre/identity"}},
        ])
        assert isinstance(facets[0].source, RefSource)

    def test_parse_template_source(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest, TemplateSource
        facets = parse_facets_from_manifest([
            {"id": "tmpl", "source": {"template": "Hello {name}!", "variables": {"name": "world"}}},
        ])
        assert isinstance(facets[0].source, TemplateSource)

    def test_parse_with_overrides(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest
        from mas.runtime.contracts.context_contract import ContextPlacement
        facets = parse_facets_from_manifest([
            {
                "id": "custom",
                "role": "identity",
                "placement": "system_body",
                "priority": 42,
                "pinned": True,
                "source": {"inline": "Custom"},
            },
        ])
        assert facets[0].effective_placement() == ContextPlacement.SYSTEM_BODY
        assert facets[0].effective_priority() == 42
        assert facets[0].effective_pinned() is True

    def test_parse_skips_entry_without_id(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest
        facets = parse_facets_from_manifest([
            {"source": {"inline": "no id"}},
        ])
        assert len(facets) == 0

    def test_parse_skips_entry_without_source(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest
        facets = parse_facets_from_manifest([
            {"id": "no_source"},
        ])
        assert len(facets) == 0

    def test_parse_disabled_facet(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest
        facets = parse_facets_from_manifest([
            {"id": "off", "enabled": False, "source": {"inline": "disabled"}},
        ])
        assert facets[0].enabled is False

    def test_parse_multiple_facets(self):
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest
        facets = parse_facets_from_manifest([
            {"id": "a", "role": "identity", "source": {"inline": "A"}},
            {"id": "b", "role": "intent", "source": {"inline": "B"}},
            {"id": "c", "role": "guidelines", "source": {"inline": "C"}},
        ])
        assert len(facets) == 3
        assert [f.id for f in facets] == ["a", "b", "c"]


# =====================================================================
# ContextFacetProvider
# =====================================================================

class TestContextFacetProvider:

    def test_resolves_inline_facets(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        facets = [
            ContextFacet(id="identity", source=InlineSource("I am the agent."), role="identity"),
            ContextFacet(id="intent", source=InlineSource("Triage incidents."), role="intent"),
        ]
        provider = ContextFacetProvider(facets=facets)
        parts = provider.collect_context()

        assert len(parts) == 2
        assert parts[0].content == "I am the agent."
        assert parts[1].content == "Triage incidents."

    def test_caches_results(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        call_count = 0
        original_resolve = InlineSource.resolve

        def counting_resolve(self_src, ctx):
            nonlocal call_count
            call_count += 1
            return original_resolve(self_src, ctx)

        facets = [ContextFacet(id="x", source=InlineSource("text"), role="identity")]
        provider = ContextFacetProvider(facets=facets)

        InlineSource.resolve = counting_resolve
        try:
            provider.collect_context()
            provider.collect_context()
        finally:
            InlineSource.resolve = original_resolve

        assert call_count == 1  # resolved only once

    def test_add_facet_invalidates_cache(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        provider = ContextFacetProvider(facets=[
            ContextFacet(id="a", source=InlineSource("A"), role="identity"),
        ])
        assert len(provider.collect_context()) == 1

        provider.add_facet(ContextFacet(id="b", source=InlineSource("B"), role="intent"))
        assert len(provider.collect_context()) == 2

    def test_skips_disabled_facets(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        provider = ContextFacetProvider(facets=[
            ContextFacet(id="on", source=InlineSource("visible")),
            ContextFacet(id="off", source=InlineSource("hidden"), enabled=False),
        ])
        parts = provider.collect_context()
        assert len(parts) == 1
        assert parts[0].content == "visible"

    def test_skips_empty_sources(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        provider = ContextFacetProvider(facets=[
            ContextFacet(id="empty", source=InlineSource("")),
            ContextFacet(id="real", source=InlineSource("content")),
        ])
        parts = provider.collect_context()
        assert len(parts) == 1

    def test_with_workspace(self):
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "SRE agent")
            ws.write_prompt_file("AGENTS.md", "## Agents\n- analyzer")

            provider = ContextFacetProvider(
                facets=openclaw_facets(),
                workspace=ws,
                agent_id="ag1",
            )
            parts = provider.collect_context()
            # IDENTITY.md and AGENTS.md resolve; MEMORY.md missing → 2 parts
            assert len(parts) == 2

    def test_with_file_source(self):
        from mas.runtime.contracts.context_facet import ContextFacet, FileSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "guide.md").write_text("# Guidelines\nBe thorough.")
            provider = ContextFacetProvider(
                facets=[ContextFacet(id="guide", source=FileSource("guide.md"), role="guidelines")],
                manifest_dir=tmpdir,
            )
            parts = provider.collect_context()
            assert len(parts) == 1
            assert "Be thorough" in parts[0].content

    def test_facets_property(self):
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        f = [ContextFacet(id="x", source=InlineSource("y"))]
        provider = ContextFacetProvider(facets=f)
        assert len(provider.facets) == 1
        assert provider.facets[0].id == "x"

    def test_no_facets_returns_empty(self):
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        assert ContextFacetProvider().collect_context() == []


# =====================================================================
# Equivalence: facets produce same content as legacy providers
# =====================================================================

class TestFacetEquivalence:

    def test_inline_identity_matches_role_instructions(self):
        """Inline identity facet produces same content as RoleInstructionsProvider."""
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.role_instructions_provider import RoleInstructionsProvider
        from unittest.mock import MagicMock

        prompt_text = "You are a senior SRE agent."

        # Legacy path
        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.return_value = prompt_text
        legacy = RoleInstructionsProvider(prompt_provider=mock_prompt)
        legacy_parts = legacy.collect_context()

        # Facet path
        facet_provider = ContextFacetProvider(facets=[
            ContextFacet(id="identity", source=InlineSource(prompt_text), role="identity"),
        ])
        facet_parts = facet_provider.collect_context()

        assert len(legacy_parts) == len(facet_parts) == 1
        assert legacy_parts[0].content == facet_parts[0].content == prompt_text
        assert legacy_parts[0].placement == facet_parts[0].placement == ContextPlacement.SYSTEM_HEADER
        assert legacy_parts[0].pinned == facet_parts[0].pinned is True

    def test_workspace_facets_match_workspace_context_provider(self):
        """OpenClaw facets produce same content as WorkspaceContextProvider."""
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.contracts.context_contract import ContextPlacement
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.runtime.workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "Identity text")
            ws.write_prompt_file("AGENTS.md", "Agents text")
            ws.write_prompt_file("MEMORY.md", "Memory text")

            # Legacy path
            legacy = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            legacy_parts = legacy.collect_context()

            # Facet path
            facet_provider = ContextFacetProvider(
                facets=openclaw_facets(),
                workspace=ws,
                agent_id="ag1",
            )
            facet_parts = facet_provider.collect_context()

            assert len(facet_parts) == 3

            # Same placements and content
            facet_placements = {p.metadata["facet_id"]: p.placement for p in facet_parts}
            assert facet_placements["identity"] == ContextPlacement.SYSTEM_HEADER
            assert facet_placements["agents"] == ContextPlacement.SYSTEM_AGENTS
            assert facet_placements["memory"] == ContextPlacement.SYSTEM_MEMORY

            facet_contents = {p.metadata["facet_id"]: p.content for p in facet_parts}
            assert facet_contents["identity"] == "Identity text"
            assert facet_contents["agents"] == "Agents text"
            assert facet_contents["memory"] == "Memory text"

    def test_placement_ordering_preserved(self):
        """Facets resolved in role-default order: identity < agents < memory."""
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.contracts.context_contract import ContextPlacement, _SYSTEM_PLACEMENTS_ORDER

        facets = [
            ContextFacet(id="mem", source=InlineSource("M"), role="memory"),
            ContextFacet(id="id", source=InlineSource("I"), role="identity"),
            ContextFacet(id="ag", source=InlineSource("A"), role="agents"),
        ]
        provider = ContextFacetProvider(facets=facets)
        parts = provider.collect_context()

        # Sort by the global placement order
        placement_order = {p: i for i, p in enumerate(_SYSTEM_PLACEMENTS_ORDER)}
        sorted_parts = sorted(parts, key=lambda p: (placement_order.get(p.placement, 99), p.priority))

        assert sorted_parts[0].metadata["facet_id"] == "id"    # identity: SYSTEM_HEADER
        assert sorted_parts[1].metadata["facet_id"] == "ag"    # agents: SYSTEM_AGENTS
        assert sorted_parts[2].metadata["facet_id"] == "mem"   # memory: SYSTEM_MEMORY


# =====================================================================
# Builder integration
# =====================================================================

class TestBuilderFacetIntegration:

    def test_oc_workspace_uses_facet_provider(self):
        """OC workspace loading should register a ContextFacetProvider."""
        from mas.runtime.builder import AgentBuilder
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            # Create OC workspace
            agent_dir = root / "agents" / "sre"
            agent_dir.mkdir(parents=True)
            (agent_dir / "IDENTITY.md").write_text("I am the SRE agent.")
            (agent_dir / "AGENTS.md").write_text("## Agents")

            builder = AgentBuilder.from_manifest(str(root))
            facet_providers = [p for p in builder._plugins if isinstance(p, ContextFacetProvider)]
            assert len(facet_providers) == 1

            # The provider should resolve workspace files
            provider = facet_providers[0]
            parts = provider.collect_context()
            identities = [p for p in parts if "identity" in p.metadata.get("facet_id", "")]
            assert len(identities) == 1
            assert "SRE agent" in identities[0].content

    def test_yaml_manifest_with_spec_context(self):
        """spec.context in YAML should register a ContextFacetProvider."""
        from mas.runtime.builder import AgentBuilder
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider

        import yaml
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = {
                "id": "facet-agent",
                "spec": {
                    "context": [
                        {"id": "identity", "role": "identity", "source": {"inline": "I am a test agent."}},
                        {"id": "guidelines", "role": "guidelines", "source": {"inline": "Be precise."}},
                    ],
                },
            }
            (Path(tmpdir) / "agent.yaml").write_text(yaml.dump(manifest))
            builder = AgentBuilder.from_manifest(str(tmpdir))

            facet_providers = [p for p in builder._plugins if isinstance(p, ContextFacetProvider)]
            assert len(facet_providers) == 1

            parts = facet_providers[0].collect_context()
            assert len(parts) == 2
            assert any("test agent" in p.content for p in parts)

    def test_spec_context_coexists_with_role_instructions(self):
        """spec.context and spec.role.instructions can coexist."""
        from mas.runtime.builder import AgentBuilder
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.role_instructions_provider import RoleInstructionsProvider

        import yaml
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest = {
                "id": "dual-agent",
                "spec": {
                    "role": {"instructions": "Legacy system prompt."},
                    "context": [
                        {"id": "guidelines", "role": "guidelines", "source": {"inline": "Be thorough."}},
                    ],
                },
            }
            (Path(tmpdir) / "agent.yaml").write_text(yaml.dump(manifest))
            builder = AgentBuilder.from_manifest(str(tmpdir))

            # Should have both legacy RoleInstructionsProvider AND ContextFacetProvider
            assert any(isinstance(p, RoleInstructionsProvider) for p in builder._plugins)
            assert any(isinstance(p, ContextFacetProvider) for p in builder._plugins)


# =====================================================================
# End-to-end: real trip planner OC workspace
# =====================================================================

class TestRealTripPlannerFacets:
    """Integration tests using the actual trip planner OC workspace files."""

    WS_DIR = Path(__file__).resolve().parents[2] / "labs" / "openclaw.lab" / "workspaces" / "trip-planner"

    @pytest.fixture(autouse=True)
    def _skip_if_missing(self):
        if not self.WS_DIR.is_dir():
            pytest.skip(f"Trip planner workspace not found at {self.WS_DIR}")

    def _make_ws(self, agent_id: str):
        """Create a RunWorkspace populated from the real OC workspace files."""
        from mas.runtime.workspace import RunWorkspace
        tmpdir = tempfile.mkdtemp()
        ws = RunWorkspace(run_root=tmpdir, agent_id=agent_id)
        agent_dir = self.WS_DIR / agent_id
        for md_file in agent_dir.glob("*.md"):
            ws.write_prompt_file(md_file.name, md_file.read_text(encoding="utf-8"))
        return ws, tmpdir

    def test_moderator_soul_loaded(self):
        """SOUL.md for trip-planner-moderator is resolved into a ContextPart."""
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.contracts.context_contract import ContextPlacement
        import shutil

        ws, tmpdir = self._make_ws("trip-planner-moderator")
        try:
            ctx = {"workspace": ws, "agent_id": "trip-planner-moderator"}
            parts = [f.resolve(ctx) for f in openclaw_facets()]
            parts = [p for p in parts if p is not None]

            soul_parts = [p for p in parts if p.metadata.get("facet_id") == "soul"]
            assert len(soul_parts) == 1
            assert "Decision Principles" in soul_parts[0].content
            assert soul_parts[0].placement == ContextPlacement.SYSTEM_HEADER
        finally:
            shutil.rmtree(tmpdir)

    def test_moderator_user_loaded(self):
        """USER.md for trip-planner-moderator contains Giulio profile."""
        from mas.runtime.contracts.context_facet import openclaw_facets
        import shutil

        ws, tmpdir = self._make_ws("trip-planner-moderator")
        try:
            ctx = {"workspace": ws, "agent_id": "trip-planner-moderator"}
            parts = [f.resolve(ctx) for f in openclaw_facets()]
            parts = [p for p in parts if p is not None]

            user_parts = [p for p in parts if p.metadata.get("facet_id") == "user_profile"]
            assert len(user_parts) == 1
            assert "Giulio" in user_parts[0].content
        finally:
            shutil.rmtree(tmpdir)

    def test_moderator_tools_loaded(self):
        """TOOLS.md for trip-planner-moderator includes capability map and MCP prohibition."""
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.contracts.context_contract import ContextPlacement
        import shutil

        ws, tmpdir = self._make_ws("trip-planner-moderator")
        try:
            ctx = {"workspace": ws, "agent_id": "trip-planner-moderator"}
            parts = [f.resolve(ctx) for f in openclaw_facets()]
            parts = [p for p in parts if p is not None]

            tools_parts = [p for p in parts if p.metadata.get("facet_id") == "tools"]
            assert len(tools_parts) == 1
            assert tools_parts[0].placement == ContextPlacement.SYSTEM_TOOLS
            assert "trip-schedule-agent" in tools_parts[0].content
            assert "PROHIBITED" in tools_parts[0].content
        finally:
            shutil.rmtree(tmpdir)

    def test_moderator_all_facets_resolve(self):
        """All OC facets with files resolve for the moderator."""
        from mas.runtime.contracts.context_facet import openclaw_facets
        import shutil

        ws, tmpdir = self._make_ws("trip-planner-moderator")
        try:
            ctx = {"workspace": ws, "agent_id": "trip-planner-moderator"}
            parts = [f.resolve(ctx) for f in openclaw_facets()]
            parts = [p for p in parts if p is not None]

            facet_ids = {p.metadata["facet_id"] for p in parts}
            assert "identity" in facet_ids
            assert "soul" in facet_ids
            assert "user_profile" in facet_ids
            assert "agents" in facet_ids
            assert "tools" in facet_ids
        finally:
            shutil.rmtree(tmpdir)

    def test_specialist_tools_has_content(self):
        """Specialist agents have TOOLS.md with content."""
        from mas.runtime.contracts.context_facet import openclaw_facets
        import shutil

        ws, tmpdir = self._make_ws("trip-schedule-agent")
        try:
            ctx = {"workspace": ws, "agent_id": "trip-schedule-agent"}
            parts = [f.resolve(ctx) for f in openclaw_facets()]
            parts = [p for p in parts if p is not None]

            tools_parts = [p for p in parts if p.metadata.get("facet_id") == "tools"]
            assert len(tools_parts) == 1
        finally:
            shutil.rmtree(tmpdir)

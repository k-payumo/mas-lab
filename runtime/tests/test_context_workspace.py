"""Tests for workspace auto-creation, context management, and prompt loading.

Covers:
- RunWorkspace: auto-creation, path resolution, prompt file helpers
- RoleInstructionsProvider: bridges ManifestPromptProvider → ContextPart
- WorkspaceContextProvider: loads IDENTITY.md, AGENTS.md, MEMORY.md into context
- Integration: full prompt loading pipeline
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest


# =====================================================================
# RunWorkspace
# =====================================================================


class TestRunWorkspace:

    def test_auto_creates_agent_dir(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="test-agent")
            assert (Path(tmpdir) / "test-agent").is_dir()

    def test_agent_dir_property(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="my-agent")
            assert ws.agent_dir == Path(tmpdir) / "my-agent"

    def test_init_agent_creates_new_dir(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="a1")
            ws.init_agent("a2")
            assert (Path(tmpdir) / "a2").is_dir()

    def test_session_key_flat_layout(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            # RunWorkspace uses flat layout (no extra 'agents/' prefix)
            assert ws.session_key("ag1", "s1") == "ag1/sessions/s1/messages.json"
            assert ws.index_key("ag1") == "ag1/sessions/sessions.json"
            assert ws.memory_file_key("ag1", "MEMORY.md") == "ag1/MEMORY.md"

    def test_session_round_trip(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_session("ag1", "s1", '{"messages": []}')
            raw = ws.read_session("ag1", "s1")
            assert raw == '{"messages": []}'

    def test_memory_file_round_trip(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            mf = ws.read_memory_file("ag1", "MEMORY.md")
            assert mf.content == ""  # File doesn't exist yet

            ws.write_memory_file("ag1", "# Agent Memory\nHello", "MEMORY.md")
            mf = ws.read_memory_file("ag1", "MEMORY.md")
            assert "Hello" in mf.content

    def test_write_prompt_file(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "You are a helpful agent.")
            content = ws.read_prompt_file("IDENTITY.md")
            assert content == "You are a helpful agent."

    def test_read_prompt_file_missing(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            assert ws.read_prompt_file("NONEXISTENT.md") is None

    def test_list_prompt_files_empty(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            assert ws.list_prompt_files() == []

    def test_list_prompt_files_populated(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "identity")
            ws.write_prompt_file("MEMORY.md", "memory")
            files = ws.list_prompt_files()
            assert "IDENTITY.md" in files
            assert "MEMORY.md" in files

    def test_list_prompt_files_includes_memory_subdir(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            # Create memory subdirectory file manually
            mem_dir = Path(tmpdir) / "ag1" / "memory"
            mem_dir.mkdir(parents=True, exist_ok=True)
            (mem_dir / "notes.md").write_text("some notes")
            files = ws.list_prompt_files()
            assert "memory/notes.md" in files

    def test_write_and_read_with_agent_override(self):
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="default")
            ws.init_agent("override-agent")
            ws.write_prompt_file("IDENTITY.md", "Override", agent_id="override-agent")
            content = ws.read_prompt_file("IDENTITY.md", agent_id="override-agent")
            assert content == "Override"


# =====================================================================
# RoleInstructionsProvider
# =====================================================================


class TestRoleInstructionsProvider:

    def test_collects_system_header_part(self):
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider
        from mas.runtime.contracts.context_contract import ContextPlacement

        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.return_value = "You are a helpful assistant."

        provider = RoleInstructionsProvider(prompt_provider=mock_prompt)
        parts = provider.collect_context()

        assert len(parts) == 1
        assert parts[0].placement == ContextPlacement.SYSTEM_HEADER
        assert parts[0].priority == 0
        assert parts[0].content == "You are a helpful assistant."
        assert parts[0].pinned is True
        assert parts[0].section_id == "role/instructions"

    def test_caches_prompt(self):
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.return_value = "prompt text"

        provider = RoleInstructionsProvider(prompt_provider=mock_prompt)
        provider.collect_context()
        provider.collect_context()  # Second call should use cache

        mock_prompt.fetch_prompt.assert_called_once()  # Only called once

    def test_returns_empty_without_provider(self):
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        provider = RoleInstructionsProvider(prompt_provider=None)
        assert provider.collect_context() == []

    def test_handles_fetch_failure(self):
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.side_effect = ValueError("no prompt")

        provider = RoleInstructionsProvider(prompt_provider=mock_prompt)
        assert provider.collect_context() == []

    def test_returns_empty_for_empty_prompt(self):
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.return_value = ""

        provider = RoleInstructionsProvider(prompt_provider=mock_prompt)
        assert provider.collect_context() == []

    def test_unpinned_mode(self):
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.return_value = "prompt"

        provider = RoleInstructionsProvider(prompt_provider=mock_prompt, pinned=False)
        parts = provider.collect_context()
        assert parts[0].pinned is False


# =====================================================================
# RoleInstructionsProvider + ManifestPromptProvider integration
# =====================================================================


class TestRoleInstructionsIntegration:

    def test_with_manifest_inline_instructions(self):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        manifest = {
            "spec": {
                "role": {
                    "instructions": "You are a SRE triage agent."
                }
            }
        }
        prompt_provider = ManifestPromptProvider(manifest)
        role_provider = RoleInstructionsProvider(prompt_provider=prompt_provider)
        parts = role_provider.collect_context()

        assert len(parts) == 1
        assert parts[0].content == "You are a SRE triage agent."

    def test_with_manifest_legacy_system_prompt(self):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        manifest = {
            "spec": {
                "system_prompt": "Legacy prompt text"
            }
        }
        prompt_provider = ManifestPromptProvider(manifest)
        role_provider = RoleInstructionsProvider(prompt_provider=prompt_provider)
        parts = role_provider.collect_context()

        assert len(parts) == 1
        assert parts[0].content == "Legacy prompt text"

    def test_with_manifest_instructions_ref_file(self):
        from mas.runtime.assembly.builder import ManifestPromptProvider
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider

        with tempfile.TemporaryDirectory() as tmpdir:
            prompt_file = Path(tmpdir) / "system.md"
            prompt_file.write_text("# System\nYou are a broker agent.")

            manifest = {
                "spec": {
                    "role": {
                        "instructions_ref": "./system.md"
                    }
                }
            }
            prompt_provider = ManifestPromptProvider(manifest, manifest_dir=tmpdir)
            role_provider = RoleInstructionsProvider(prompt_provider=prompt_provider)
            parts = role_provider.collect_context()

            assert len(parts) == 1
            assert "broker agent" in parts[0].content


# =====================================================================
# WorkspaceContextProvider
# =====================================================================


class TestWorkspaceContextProvider:

    def test_returns_empty_without_workspace(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider

        provider = WorkspaceContextProvider(workspace=None)
        assert provider.collect_context() == []

    def test_loads_identity_file(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "You are the SRE agent.")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            identity_parts = [p for p in parts if p.placement == ContextPlacement.SYSTEM_HEADER]
            assert len(identity_parts) == 1
            assert "SRE agent" in identity_parts[0].content
            assert identity_parts[0].pinned is True
            assert identity_parts[0].priority == 5

    def test_loads_agents_file(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("AGENTS.md", "## Sub-agents\n- analyzer\n- reporter")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            agent_parts = [p for p in parts if p.placement == ContextPlacement.SYSTEM_AGENTS]
            assert len(agent_parts) == 1
            assert "analyzer" in agent_parts[0].content

    def test_loads_memory_file(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("MEMORY.md", "Remember: user prefers JSON output.")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            mem_parts = [p for p in parts if p.placement == ContextPlacement.SYSTEM_MEMORY]
            assert len(mem_parts) >= 1
            assert "JSON output" in mem_parts[0].content

    def test_loads_all_three(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "Identity")
            ws.write_prompt_file("AGENTS.md", "Agents")
            ws.write_prompt_file("MEMORY.md", "Memory")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()
            assert len(parts) == 3

    def test_loads_all_six(self):
        """All 6 well-known OC workspace files load into correct placements."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "Identity")
            ws.write_prompt_file("SOUL.md", "Soul personality")
            ws.write_prompt_file("USER.md", "User profile")
            ws.write_prompt_file("AGENTS.md", "Agents")
            ws.write_prompt_file("TOOLS.md", "Tools capability")
            ws.write_prompt_file("MEMORY.md", "Memory")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()
            assert len(parts) == 6
            sources = {p.source for p in parts}
            assert "workspace:SOUL.md" in sources
            assert "workspace:USER.md" in sources
            assert "workspace:TOOLS.md" in sources

    def test_loads_soul_file(self):
        """SOUL.md goes into SYSTEM_HEADER at priority 7."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("SOUL.md", "Decision posture: grounding first.")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            assert len(parts) == 1
            assert parts[0].placement == ContextPlacement.SYSTEM_HEADER
            assert parts[0].priority == 7
            assert "grounding first" in parts[0].content
            assert parts[0].pinned is False

    def test_loads_user_file(self):
        """USER.md goes into SYSTEM_HEADER at priority 8."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("USER.md", "Name: Giulio\nTimezone: CET")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            assert len(parts) == 1
            assert parts[0].placement == ContextPlacement.SYSTEM_HEADER
            assert parts[0].priority == 8
            assert "Giulio" in parts[0].content

    def test_loads_tools_file(self):
        """TOOLS.md goes into SYSTEM_TOOLS at priority 35."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("TOOLS.md", "## Subagents\n- analyzer: root cause")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            assert len(parts) == 1
            assert parts[0].placement == ContextPlacement.SYSTEM_TOOLS
            assert parts[0].priority == 35
            assert "analyzer" in parts[0].content

    def test_respects_soul_load_flag(self):
        """load_soul=False suppresses SOUL.md loading."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("SOUL.md", "Personality")
            ws.write_prompt_file("IDENTITY.md", "Identity")

            provider = WorkspaceContextProvider(
                workspace=ws, agent_id="ag1", load_soul=False,
            )
            parts = provider.collect_context()
            assert len(parts) == 1
            assert parts[0].source == "workspace:IDENTITY.md"

    def test_respects_tools_load_flag(self):
        """load_tools=False suppresses TOOLS.md loading."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("TOOLS.md", "Capability map")

            provider = WorkspaceContextProvider(
                workspace=ws, agent_id="ag1", load_tools=False,
            )
            parts = provider.collect_context()
            assert len(parts) == 0

    def test_context_ordering_soul_before_agents(self):
        """SOUL.md (SYSTEM_HEADER, priority 7) should come before AGENTS.md (SYSTEM_AGENTS, priority 25)."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("SOUL.md", "Soul content")
            ws.write_prompt_file("AGENTS.md", "Agents content")
            ws.write_prompt_file("TOOLS.md", "Tools content")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()
            # Sort by enum definition order then priority (same as ContextAssembler)
            enum_order = list(ContextPlacement)
            sorted_parts = sorted(
                parts,
                key=lambda p: (enum_order.index(p.placement), p.priority),
            )
            sources = [p.source for p in sorted_parts]
            assert sources.index("workspace:SOUL.md") < sources.index("workspace:AGENTS.md")
            assert sources.index("workspace:AGENTS.md") < sources.index("workspace:TOOLS.md")

    def test_skip_missing_files(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            # Only write IDENTITY.md, skip AGENTS.md and MEMORY.md
            ws.write_prompt_file("IDENTITY.md", "Identity only")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()
            assert len(parts) == 1

    def test_respects_load_flags(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "Identity")
            ws.write_prompt_file("AGENTS.md", "Agents")
            ws.write_prompt_file("MEMORY.md", "Memory")

            provider = WorkspaceContextProvider(
                workspace=ws, agent_id="ag1",
                load_identity=False, load_agents=False, load_memory=True,
            )
            parts = provider.collect_context()
            assert len(parts) == 1
            assert "Memory" in parts[0].content

    def test_loads_memory_subdir_files(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            # Create memory/ subdir file
            mem_dir = Path(tmpdir) / "ag1" / "memory"
            mem_dir.mkdir(parents=True, exist_ok=True)
            (mem_dir / "notes.md").write_text("Additional notes here")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            mem_parts = [p for p in parts if p.placement == ContextPlacement.SYSTEM_MEMORY]
            assert any("Additional notes" in p.content for p in mem_parts)

    def test_skips_empty_files(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "   ")  # whitespace only

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()
            assert len(parts) == 0

    def test_workspace_property(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            provider = WorkspaceContextProvider(workspace=ws)
            assert provider.workspace is ws


# =====================================================================
# Integration: ContextAssembler with RoleInstructions + WorkspaceContext
# =====================================================================


class TestContextAssemblyIntegration:

    def test_role_instructions_appear_in_system_header(self):
        """Verify that RoleInstructionsProvider contributes a SYSTEM_HEADER part."""
        from mas.runtime.contracts.context_contract import ContextPlacement

        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.return_value = "You are a helpful assistant."

        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider
        provider = RoleInstructionsProvider(prompt_provider=mock_prompt)
        parts = provider.collect_context()

        assert len(parts) == 1
        assert parts[0].placement == ContextPlacement.SYSTEM_HEADER
        assert parts[0].content == "You are a helpful assistant."

    def test_workspace_parts_have_correct_placements(self):
        """Verify workspace files get correct placement bands."""
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "Identity text")
            ws.write_prompt_file("AGENTS.md", "Agents text")
            ws.write_prompt_file("MEMORY.md", "Memory text")

            provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")
            parts = provider.collect_context()

            placements = {p.metadata["workspace_file"]: p.placement for p in parts}
            assert placements["IDENTITY.md"] == ContextPlacement.SYSTEM_HEADER
            assert placements["AGENTS.md"] == ContextPlacement.SYSTEM_AGENTS
            assert placements["MEMORY.md"] == ContextPlacement.SYSTEM_MEMORY

    def test_ordering_role_before_workspace_identity(self):
        """Role instructions (priority 0) should come before workspace identity (priority 5)."""
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        from mas.library.standard.plugins.memory._workspace import RunWorkspace
        from mas.runtime.contracts.context_contract import ContextPlacement

        mock_prompt = MagicMock()
        mock_prompt.fetch_prompt.return_value = "System prompt from manifest."

        with tempfile.TemporaryDirectory() as tmpdir:
            ws = RunWorkspace(run_root=tmpdir, agent_id="ag1")
            ws.write_prompt_file("IDENTITY.md", "Workspace identity.")

            role_provider = RoleInstructionsProvider(prompt_provider=mock_prompt)
            ws_provider = WorkspaceContextProvider(workspace=ws, agent_id="ag1")

            all_parts = role_provider.collect_context() + ws_provider.collect_context()
            header_parts = sorted(
                [p for p in all_parts if p.placement == ContextPlacement.SYSTEM_HEADER],
                key=lambda p: p.priority,
            )

            # Role instructions (priority 0) first, then workspace identity (priority 5)
            assert header_parts[0].source == "role_instructions"
            assert header_parts[1].source == "workspace:IDENTITY.md"


# =====================================================================
# Package exports
# =====================================================================


class TestWorkspaceExports:

    def test_run_workspace_importable(self):
        from mas.library.standard.plugins.memory import RunWorkspace, WORKSPACE_PROMPT_FILES
        assert RunWorkspace is not None
        assert "IDENTITY.md" in WORKSPACE_PROMPT_FILES

    def test_role_instructions_importable(self):
        from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider
        assert RoleInstructionsProvider is not None

    def test_workspace_context_importable(self):
        from mas.library.standard.plugins.workspace_context_provider import WorkspaceContextProvider
        assert WorkspaceContextProvider is not None

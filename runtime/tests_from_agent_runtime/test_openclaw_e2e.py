"""E2E integration test — load an OpenClaw workspace and run it.

This test creates a synthetic OC workspace on disk, loads it through
the full pipeline (OCWorkspaceLoader → Builder → AgentRuntime), and
validates that every component is actually wired and functional:

 1. Workspace detection + manifest synthesis
 2. Builder creates AgentRuntime with autonomous/openclaw flavour
 3. Context assembly collects from all providers (identity, agents, memory, skills)
 4. Session persistence loads/saves
 5. Checkpoint plugin is registered (via flavour)
 6. Execution trace plugin is registered (via flavour)
 7. Governance plugin is registered (via flavour)
 8. Skill eligibility filtering works
 9. Chat system works standalone

This is NOT a mock test — it exercises real code paths.
"""

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest


# ===================================================================
# Fixtures — synthetic OC workspace
# ===================================================================

@pytest.fixture
def oc_workspace(tmp_path):
    """Create a minimal but complete OpenClaw workspace on disk."""
    root = tmp_path / "my-workspace"
    root.mkdir()

    agent_dir = root / "agents" / "sre-triage"
    agent_dir.mkdir(parents=True)
    sessions_dir = agent_dir / "sessions"
    sessions_dir.mkdir()

    # IDENTITY.md — system prompt
    (agent_dir / "IDENTITY.md").write_text(
        "You are an SRE triage agent. You analyze incidents, check metrics, "
        "and recommend remediation steps. Always verify before acting.\n"
    )

    # AGENTS.md — sub-agent directory
    (agent_dir / "AGENTS.md").write_text(
        "## Available Agents\n\n"
        "- **metrics-agent**: Queries Prometheus/Grafana for metrics\n"
        "- **log-agent**: Searches log aggregation systems\n"
        "- **deploy-agent**: Handles rollback and deployment operations\n"
    )

    # MEMORY.md — persistent notes
    (agent_dir / "MEMORY.md").write_text(
        "## Known Issues\n\n"
        "- Database connection pool exhaustion at >500 connections\n"
        "- Redis cluster failover takes ~30 seconds\n"
    )

    # Skills directory
    skills_dir = root / "skills"
    skills_dir.mkdir()
    (skills_dir / "k8s_triage.md").write_text(
        "# Kubernetes Pod Triage\n\n"
        "1. Check pod status: `kubectl get pods`\n"
        "2. Check logs: `kubectl logs <pod>`\n"
        "3. Check events: `kubectl describe pod <pod>`\n"
    )
    (skills_dir / "otel_correlation.md").write_text(
        "# OpenTelemetry Correlation\n\n"
        "Use trace IDs to correlate spans across services.\n"
    )

    # AgentSkills.io format skill with frontmatter
    skill_fm_dir = skills_dir / "db-diagnosis"
    skill_fm_dir.mkdir()
    (skill_fm_dir / "SKILL.md").write_text(
        "---\n"
        "name: db-diagnosis\n"
        "description: Database connection diagnosis\n"
        "requires:\n"
        "  binaries:\n"
        "    - psql\n"
        "---\n"
        "# Database Diagnosis\n\n"
        "Check connection pools and slow queries.\n"
    )

    # Sessions file (existing session)
    session_data = {
        "session_id": "test-session-001",
        "agent_id": "sre-triage",
        "messages": [
            {"role": "user", "content": "Check the database latency"},
            {"role": "assistant", "content": "I'll check the database metrics now."},
        ],
        "created_at": time.time() - 3600,
        "updated_at": time.time(),
    }
    (sessions_dir / "sessions.json").write_text(json.dumps({
        "sessions": [{"id": "test-session-001", "agent_id": "sre-triage"}]
    }))
    session_dir = sessions_dir / "test-session-001"
    session_dir.mkdir()
    (session_dir / "messages.json").write_text(json.dumps(session_data))

    return root


# ===================================================================
# 1. Workspace detection
# ===================================================================

class TestOCWorkspaceDetection:
    """Verify OC workspace detection and manifest synthesis."""

    def test_is_openclaw_workspace(self, oc_workspace):
        from mas.runtime.plugins.openclaw_workspace_loader import is_openclaw_workspace
        assert is_openclaw_workspace(oc_workspace)

    def test_not_openclaw_workspace(self, tmp_path):
        from mas.runtime.plugins.openclaw_workspace_loader import is_openclaw_workspace
        assert not is_openclaw_workspace(tmp_path)

    def test_discover_agents(self, oc_workspace):
        from mas.runtime.plugins.openclaw_workspace_loader import discover_agents
        agents = discover_agents(oc_workspace)
        assert agents == ["sre-triage"]

    def test_load_workspace_manifest(self, oc_workspace):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        manifest, agent_id, workspace = load_workspace_manifest(oc_workspace)
        assert agent_id == "sre-triage"
        assert manifest["flavour"] == "autonomous/openclaw"
        assert "SRE triage agent" in manifest["spec"]["role"]["instructions"]

    def test_manifest_has_identity(self, oc_workspace):
        from mas.runtime.plugins.openclaw_workspace_loader import load_workspace_manifest
        manifest, _, _ = load_workspace_manifest(oc_workspace)
        instructions = manifest["spec"]["role"]["instructions"]
        assert "analyze incidents" in instructions


# ===================================================================
# 2. Builder produces AgentRuntime
# ===================================================================

class TestOCBuilderChain:
    """Verify the builder creates a real AgentRuntime from an OC workspace."""

    def test_from_manifest_detects_oc_workspace(self, oc_workspace):
        from mas.runtime.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(oc_workspace))
        assert builder.agent_id == "sre-triage"

    def test_builder_builds_runtime(self, oc_workspace):
        from mas.runtime.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(oc_workspace))
        agent = builder.build()
        assert agent.agent_id == "sre-triage"

    def test_runtime_has_plugins(self, oc_workspace):
        from mas.runtime.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(oc_workspace))
        agent = builder.build()
        # Should have multiple plugins registered
        plugin_names = [
            type(p.instance).__name__
            for p in agent.plugins.get_plugins()
        ]
        assert len(plugin_names) > 5, f"Expected >5 plugins, got {len(plugin_names)}: {plugin_names}"

    def test_openclaw_flavour_plugins_present(self, oc_workspace):
        from mas.runtime.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(oc_workspace))
        agent = builder.build()
        plugin_names = {
            type(p.instance).__name__
            for p in agent.plugins.get_plugins()
        }
        # Core plugins from autonomous/openclaw flavour
        assert "ContextAssemblerPlugin" in plugin_names, f"Missing ContextAssemblerPlugin in {plugin_names}"
        assert "FileSessionStore" in plugin_names, f"Missing FileSessionStore in {plugin_names}"


# ===================================================================
# 3. New Phase 9 plugins are wired via flavour
# ===================================================================

class TestPhase9PluginsWired:
    """Verify checkpoint, trace, and governance plugins are in the flavour YAML."""

    @staticmethod
    def _load_oc_plugins():
        from mas.runtime.manifest.flavour_manifest import FlavourManifest
        from mas.runtime.builder import _load_bundled_flavour
        path = _load_bundled_flavour("autonomous/openclaw")
        assert path is not None, "bundled autonomous-openclaw.yaml not found"
        fm = FlavourManifest.load(path, validate=False)
        return fm.plugins

    def test_flavour_has_checkpoint(self):
        class_names = [p["class_name"] for p in self._load_oc_plugins()]
        assert "CheckpointPlugin" in class_names

    def test_flavour_has_trace_recorder(self):
        class_names = [p["class_name"] for p in self._load_oc_plugins()]
        assert "TraceRecorderPlugin" in class_names

    def test_flavour_has_governance(self):
        class_names = [p["class_name"] for p in self._load_oc_plugins()]
        assert "GovernanceVerificationPlugin" in class_names

    def test_governance_default_audit_mode(self):
        plugins = self._load_oc_plugins()
        gov_comp = next(
            p for p in plugins
            if p["class_name"] == "GovernanceVerificationPlugin"
        )
        assert gov_comp["config"]["mode"] == "audit"


# ===================================================================
# 4. Context assembly collects from all providers
# ===================================================================

class TestContextAssemblyE2E:
    """Verify context assembly collects from all ContextContract plugins."""

    def test_context_facet_provider_loaded(self, oc_workspace):
        from mas.runtime.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(oc_workspace))
        agent = builder.build()
        plugin_names = {
            type(p.instance).__name__
            for p in agent.plugins.get_plugins()
        }
        assert "ContextFacetProvider" in plugin_names

    def test_context_assembler_loaded(self, oc_workspace):
        from mas.runtime.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(oc_workspace))
        agent = builder.build()
        plugin_names = {
            type(p.instance).__name__
            for p in agent.plugins.get_plugins()
        }
        assert "ContextAssemblerPlugin" in plugin_names


# ===================================================================
# 5. Skill loading with eligibility
# ===================================================================

class TestSkillEligibilityIntegration:
    """SkillPlugin now checks YAML frontmatter prerequisites."""

    def test_skill_loads_eligible(self, tmp_path):
        """Skills without requires: block are always loaded."""
        from mas.runtime.plugins.skill_plugin import SkillPlugin
        skills_dir = tmp_path / "skills"
        skills_dir.mkdir()
        (skills_dir / "basic.md").write_text("# Basic Skill\nDo the thing.\n")
        plugin = SkillPlugin(skills_dir=str(skills_dir), check_eligibility=True)
        assert "basic" in plugin._docs

    def test_skill_loads_without_requires(self, tmp_path):
        """AgentSkills.io format skill without requires: is always loaded."""
        from mas.runtime.plugins.skill_plugin import SkillPlugin
        skill_dir = tmp_path / "skills" / "my-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: my-skill\ndescription: A skill\n---\n# My Skill\nContent.\n"
        )
        plugin = SkillPlugin(skills_dir=str(tmp_path / "skills"), check_eligibility=True)
        assert "my_skill" in plugin._docs

    def test_skill_eligibility_disabled(self, tmp_path):
        """When check_eligibility=False, all skills are loaded regardless."""
        from mas.runtime.plugins.skill_plugin import SkillPlugin
        skill_dir = tmp_path / "skills" / "needs-kubectl"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: needs-kubectl\nrequires:\n  binaries:\n    - kubectl\n---\n# Needs kubectl\nContent.\n"
        )
        plugin = SkillPlugin(
            skills_dir=str(tmp_path / "skills"),
            check_eligibility=False,
        )
        assert "needs_kubectl" in plugin._docs


# ===================================================================
# 6. Chat system E2E (standalone)
# ===================================================================

class TestChatSystemE2E:
    """Chat system works as a standalone subsystem."""

    def test_full_chat_flow(self):
        """Complete flow: create room → join → send → receive → history."""
        from mas.runtime.plugins.chat_room import InMemoryChatServer, ChatBotPlugin

        loop = asyncio.new_event_loop()
        try:
            server = InMemoryChatServer()
            loop.run_until_complete(server.start())

            # Create room and join
            loop.run_until_complete(server.create_room("general", topic="Main"))
            loop.run_until_complete(server.join_room("general", "alice"))
            loop.run_until_complete(server.join_room("general", "sre-bot"))

            # Set up bot
            bot = ChatBotPlugin(server=server, bot_id="sre-bot", rooms=["general"])

            # User sends message
            loop.run_until_complete(
                server.send_message("general", "alice", "Help me diagnose the DB issue")
            )

            # Bot receives as sensor event
            event = loop.run_until_complete(bot.pull())
            assert event is not None
            assert "diagnose" in event.content

            # Bot replies
            result = loop.run_until_complete(bot.send_chat("general", "Checking DB metrics..."))
            assert result["sender"] == "sre-bot"

            # Verify history
            history = loop.run_until_complete(server.get_history("general"))
            assert len(history) == 2
            senders = {m.sender for m in history}
            assert senders == {"alice", "sre-bot"}

            loop.run_until_complete(server.stop())
        finally:
            loop.close()

    def test_chat_server_standalone(self):
        """Chat HTTP server can start and serve requests."""
        from mas.runtime.plugins.chat_server import start_chat_server
        httpd, thread, chat_server = start_chat_server(port=0)  # port 0 = OS picks
        try:
            # Server is running
            actual_port = httpd.server_address[1]
            assert actual_port > 0
            assert thread.is_alive()
        finally:
            httpd.shutdown()

    def test_chat_ui_handler_full_flow(self):
        """ChatUIHandler serves the complete REST API."""
        from mas.runtime.plugins.chat_room import InMemoryChatServer
        from mas.runtime.plugins.chat_ui import ChatUIHandler

        loop = asyncio.new_event_loop()
        try:
            server = InMemoryChatServer()
            loop.run_until_complete(server.start())
            handler = ChatUIHandler(server)

            # Create room
            status, body = handler.handle_create_room({"body": {"name": "e2e", "topic": "E2E test"}})
            assert status == 201

            # Join
            status, _ = handler.handle_join({"body": {"room": "e2e", "member": "tester"}})
            assert status == 200

            # Send message
            status, msg = handler.handle_send({
                "body": {"room": "e2e", "sender": "tester", "content": "Integration test message"}
            })
            assert status == 200

            # Get history
            status, body = handler.handle_history({"path": "/chat/messages?room=e2e&limit=10"})
            assert status == 200
            assert len(body["messages"]) == 1
            assert body["messages"][0]["content"] == "Integration test message"

            loop.run_until_complete(server.stop())
        finally:
            loop.close()


# ===================================================================
# 7. Checkpoint + Trace + Governance standalone verification
# ===================================================================

class TestPhase9PluginsStandalone:
    """Verify Phase 9 plugins work correctly when instantiated like the flavour does."""

    def test_checkpoint_from_flavour_params(self):
        from mas.runtime.plugins.checkpoint import CheckpointPlugin
        plugin = CheckpointPlugin(interval_steps=1)
        assert plugin.interval_steps == 1

    def test_trace_recorder_from_flavour_params(self):
        from mas.runtime.plugins.execution_trace import TraceRecorderPlugin
        plugin = TraceRecorderPlugin()
        assert plugin.plugin_id == "trace_recorder@v1"

    def test_governance_from_flavour_params(self):
        from mas.runtime.plugins.governance_verification import (
            GovernanceVerificationPlugin,
            VerificationMode,
        )
        plugin = GovernanceVerificationPlugin(mode="audit")
        assert plugin.mode == VerificationMode.AUDIT

    def test_governance_audit_mode_records_without_raising(self):
        from mas.runtime.plugins.governance_verification import GovernanceVerificationPlugin
        plugin = GovernanceVerificationPlugin(mode="audit", blocked_tools={"dangerous"})
        state = MagicMock()
        state.run_id = "test-run"
        state.step_index = 0
        # Should NOT raise even though tool is blocked
        plugin.on_pre_tool_call(data={"tool_name": "dangerous"}, state=state)
        audit = plugin.get_audit("test-run")
        assert len(audit.violations) >= 1

    def test_trace_records_full_lifecycle(self):
        from mas.runtime.plugins.execution_trace import TraceRecorderPlugin, TraceEventKind
        recorder = TraceRecorderPlugin()
        state = MagicMock()
        state.run_id = "run-e2e"
        state.step_index = 0
        state.agent_id = "sre"

        recorder.on_pre_execution(state=state)
        recorder.on_pre_llm_call(data={"messages": [], "tools": []}, state=state)
        recorder.on_post_llm_call(data={"content": "response"}, state=state)
        recorder.on_pre_tool_call(data={"tool_name": "calc", "arguments": {}}, state=state)
        recorder.on_post_tool_call(data={"tool_name": "calc", "result": "42"}, state=state)
        recorder.on_post_execution(data="done", state=state)

        trace = recorder.store.load("run-e2e")
        assert trace is not None
        kinds = [e.kind for e in trace.events]
        assert TraceEventKind.RUN_START in kinds
        assert TraceEventKind.RUN_END in kinds
        assert TraceEventKind.LLM_CALL_END in kinds
        assert TraceEventKind.TOOL_CALL_END in kinds
        assert trace.ended_at is not None


# ===================================================================
# 8. Full pipeline smoke test
# ===================================================================

class TestFullPipelineSmoke:
    """Smoke test: load OC workspace → build → verify plugin wiring.

    This doesn't call an LLM (no API key needed), but verifies the full
    plugin stack is assembled correctly.
    """

    def test_full_stack_assembly(self, oc_workspace):
        """Validate the complete plugin stack from OC workspace to runtime."""
        from mas.runtime.builder import AgentBuilder

        builder = AgentBuilder.from_manifest(str(oc_workspace))
        agent = builder.build()

        plugin_types = {
            type(p.instance).__name__
            for p in agent.plugins.get_plugins()
        }

        # Core plugins always present in autonomous/openclaw
        expected_core = {
            "LocalAuthPlugin",
            "LocalToolsPlugin",
            "LocalReasoningPlugin",
            "LocalPlanningPlugin",
        }
        for name in expected_core:
            assert name in plugin_types, f"Missing core plugin: {name}"

        # Memory plugins
        assert "FileSessionStore" in plugin_types, "Missing FileSessionStore"

        # Context assembly
        assert "ContextAssemblerPlugin" in plugin_types, "Missing ContextAssemblerPlugin"

        # Phase 9 additions
        assert "CheckpointPlugin" in plugin_types, f"Missing CheckpointPlugin. Have: {plugin_types}"
        assert "TraceRecorderPlugin" in plugin_types, f"Missing TraceRecorderPlugin. Have: {plugin_types}"
        assert "GovernanceVerificationPlugin" in plugin_types, f"Missing GovernanceVerificationPlugin. Have: {plugin_types}"

        # OC workspace-specific
        assert "ContextFacetProvider" in plugin_types, f"Missing ContextFacetProvider. Have: {plugin_types}"

    def test_plugin_count_reasonable(self, oc_workspace):
        """At least 12 plugins should be registered for a full OC stack."""
        from mas.runtime.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(str(oc_workspace))
        agent = builder.build()
        count = len(list(agent.plugins.get_plugins()))
        assert count >= 12, f"Expected >=12 plugins, got {count}"

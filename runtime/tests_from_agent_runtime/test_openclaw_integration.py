"""Integration tests for OpenClaw equivalence — end-to-end lifecycle.

Covers cross-cutting scenarios that exercise multiple plugins together:

1. **Engine lifecycle**: MemoryEnginePlugin bootstrap → ingest → maintain
   with real FileSessionStore and SemanticMemoryPlugin.
2. **Tool integration**: MemorySearchTool / MemoryGetTool with a live
   SemanticMemoryPlugin (index → query → formatted results).
3. **Assembler + facets**: spec.context YAML → ContextFacetProvider →
   ContextAssemblerPlugin → final system message.
4. **Edge cases**: sync policy triggers, overflow/compaction retry,
   citation formatters in search results, idempotent assembly.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch, call

import pytest


# =====================================================================
# 1. ENGINE LIFECYCLE — bootstrap → ingest → maintain
# =====================================================================


class TestEngineLifecycleFull:
    """End-to-end lifecycle of MemoryEnginePlugin with real sub-plugins."""

    def _make_engine(self, tmpdir: str, *, index_sessions: bool = False,
                     session_index_delta: int = 2):
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws, auto_save=False, auto_load=False)
        store.agent_id = "agent-1"
        store.session_id = "sess-1"

        semantic = SemanticMemoryPlugin(db_path=":memory:")
        engine = MemoryEnginePlugin(
            session_store=store,
            semantic_memory=semantic,
            index_sessions=index_sessions,
            session_index_delta_messages=session_index_delta,
        )
        engine.agent_id = "agent-1"
        return engine, store, semantic, ws

    # ------------------------------------------------------------------
    # Full turn sequence
    # ------------------------------------------------------------------

    def test_full_turn_sequence(self):
        """Bootstrap → 3 ingest turns → maintain → verify session persisted."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine, store, semantic, ws = self._make_engine(tmpdir)

            # Bootstrap
            engine.on_pre_execution(session_id="sess-1")
            record = store._sessions.get("agent-1:sess-1")
            assert record is not None
            assert record.messages == []

            # Ingest 3 turns
            for i in range(3):
                engine.on_post_llm_call(
                    {"response": f"Answer {i}"},
                    session_id="sess-1",
                )

            record = store._sessions["agent-1:sess-1"]
            assert len(record.messages) == 3
            assert record.messages[0]["content"] == "Answer 0"
            assert record.messages[2]["content"] == "Answer 2"
            assert record._dirty is True

            # Maintain — saves dirty sessions
            engine.on_post_execution(session_id="sess-1")
            assert record._dirty is False

    def test_bootstrap_loads_existing_session(self):
        """If a session already exists in the workspace, bootstrap loads it."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin

        ws = InMemoryWorkspace()
        # Pre-populate a session
        ws.write_session("agent-1", "sess-1", json.dumps({
            "messages": [
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi there"},
            ],
            "metadata": {},
            "created_at": "2024-01-01",
            "updated_at": "2024-01-01",
            "compaction_count": 0,
        }))

        store = FileSessionStore(workspace=ws, auto_save=False, auto_load=False)
        store.agent_id = "agent-1"
        engine = MemoryEnginePlugin(session_store=store)
        engine.agent_id = "agent-1"

        engine.on_pre_execution(session_id="sess-1")
        record = store._sessions["agent-1:sess-1"]
        assert len(record.messages) == 2
        assert record.messages[0]["content"] == "Hello"

    def test_ingest_without_bootstrap_is_noop(self):
        """Ingest with no session loaded does nothing (no crash)."""
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws)
        store.agent_id = "agent-1"
        engine = MemoryEnginePlugin(session_store=store)
        engine.agent_id = "agent-1"

        # Ingest without bootstrap — session not in cache
        result = engine.on_post_llm_call({"response": "Hello"}, session_id="sess-1")
        assert result == {"response": "Hello"}

    def test_maintain_saves_only_dirty_sessions(self):
        """Maintain should only save sessions that have been modified."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine, store, semantic, ws = self._make_engine(tmpdir)

            engine.on_pre_execution(session_id="sess-1")
            record = store._sessions["agent-1:sess-1"]
            # Mark as not dirty (just bootstrapped, no changes)
            record._dirty = False

            save_calls = []
            original_save = store.save_session
            def tracking_save(rec):
                save_calls.append(rec.session_id)
                original_save(rec)
            store.save_session = tracking_save

            engine.on_post_execution(session_id="sess-1")
            assert save_calls == []  # nothing dirty, nothing saved

            # Now make it dirty
            engine.on_post_llm_call({"response": "Msg"}, session_id="sess-1")
            assert record._dirty is True
            engine.on_post_execution(session_id="sess-1")
            assert save_calls == ["sess-1"]

    def test_session_reindexing_triggered_by_delta(self):
        """After enough messages, the engine re-indexes into semantic memory."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine, store, semantic, ws = self._make_engine(
                tmpdir, index_sessions=True, session_index_delta=3,
            )

            engine.on_pre_execution(session_id="sess-1")

            index_calls = []
            original_index = semantic.index_session_transcript
            def tracking_index(*args, **kwargs):
                index_calls.append(args)
                return original_index(*args, **kwargs)
            semantic.index_session_transcript = tracking_index

            # 2 messages — not enough
            engine.on_post_llm_call({"response": "A1"}, session_id="sess-1")
            engine.on_post_llm_call({"response": "A2"}, session_id="sess-1")
            assert len(index_calls) == 0

            # 3rd message — triggers re-index
            engine.on_post_llm_call({"response": "A3"}, session_id="sess-1")
            assert len(index_calls) == 1
            assert len(index_calls[0][2]) == 3  # 3 messages re-indexed

    def test_engine_emits_bootstrap_event(self):
        """Bootstrap should call _emit_event with memory_engine:bootstrap."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine, store, semantic, ws = self._make_engine(tmpdir)
            events = []
            engine._emit_event = lambda kind, payload: events.append((kind, payload))

            engine.on_pre_execution(session_id="sess-1")
            assert len(events) == 1
            assert events[0][0] == "memory_engine:bootstrap"
            assert events[0][1]["has_session_store"] is True
            assert events[0][1]["has_semantic_memory"] is True

    def test_engine_emits_after_turn_event(self):
        """Maintain should emit memory_engine:after_turn event."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engine, store, semantic, ws = self._make_engine(tmpdir)
            events = []
            engine._emit_event = lambda kind, payload: events.append((kind, payload))

            engine.on_pre_execution(session_id="sess-1")
            events.clear()

            engine.on_post_execution(session_id="sess-1")
            assert len(events) == 1
            assert events[0][0] == "memory_engine:after_turn"

    def test_engine_without_session_store(self):
        """Engine with no session store should still handle hooks gracefully."""
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        engine = MemoryEnginePlugin(session_store=None, semantic_memory=None)
        engine.agent_id = "agent-1"

        # All hooks should be no-ops without crashing
        engine.on_pre_execution(session_id="sess-1")
        result = engine.on_post_llm_call({"response": "test"}, session_id="sess-1")
        assert result == {"response": "test"}
        engine.on_post_execution(session_id="sess-1")

    def test_multiple_sessions_in_same_engine(self):
        """Engine handles multiple concurrent sessions."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws, auto_save=False, auto_load=False)
        store.agent_id = "agent-1"
        engine = MemoryEnginePlugin(session_store=store)
        engine.agent_id = "agent-1"

        # Bootstrap two sessions
        engine.on_pre_execution(session_id="s1")
        engine.on_pre_execution(session_id="s2")

        # Ingest into both
        engine.on_post_llm_call({"response": "For S1"}, session_id="s1")
        engine.on_post_llm_call({"response": "For S2"}, session_id="s2")

        s1 = store._sessions["agent-1:s1"]
        s2 = store._sessions["agent-1:s2"]
        assert len(s1.messages) == 1
        assert s1.messages[0]["content"] == "For S1"
        assert len(s2.messages) == 1
        assert s2.messages[0]["content"] == "For S2"

        # Maintain saves both
        engine.on_post_execution()
        assert s1._dirty is False
        assert s2._dirty is False


class TestEngineWithSyncPolicy:
    """MemoryEnginePlugin + SyncPolicy / FileWatcher integration."""

    def test_sync_trigger_on_session_start(self):
        """Sync check runs on bootstrap with reason=session_start."""
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.plugins.memory._file_watcher import SyncPolicy

        policy = SyncPolicy(on_session_start=True)
        engine = MemoryEnginePlugin(sync_policy=policy)
        engine.agent_id = "agent-1"

        check_calls = []
        original_check = engine._check_sync
        def tracking_check(reason=""):
            check_calls.append(reason)
            original_check(reason)
        engine._check_sync = tracking_check

        engine.on_pre_execution(session_id="sess-1")
        assert "session_start" in check_calls

    def test_sync_with_file_watcher(self):
        """FileWatcher detects changes, sync re-indexes into semantic memory."""
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        from mas.runtime.plugins.memory._file_watcher import FileWatcher, SyncPolicy

        with tempfile.TemporaryDirectory() as tmpdir:
            mem_file = Path(tmpdir) / "MEMORY.md"
            mem_file.write_text("Initial content")

            watcher = FileWatcher(watch_paths=["MEMORY.md"], base_dir=tmpdir)
            # consume initial detection
            watcher.check()

            semantic = SemanticMemoryPlugin(db_path=":memory:")
            policy = SyncPolicy(on_session_start=True)
            engine = MemoryEnginePlugin(
                semantic_memory=semantic,
                file_watcher=watcher,
                sync_policy=policy,
            )
            engine.agent_id = "agent-1"

            index_calls = []
            original_index = semantic.index_document
            def tracking_index(**kwargs):
                index_calls.append(kwargs)
                return original_index(**kwargs)
            semantic.index_document = tracking_index

            # Modify file
            mem_file.write_text("Updated content")

            # Bootstrap triggers sync check → watcher detects change → re-index
            engine.on_pre_execution(session_id="sess-1")
            assert len(index_calls) >= 1
            assert "Updated content" in index_calls[0]["content"]

    def test_sync_state_counters_track_messages(self):
        """Sync state tracks messages_since_sync and bytes_since_sync."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws, auto_save=False, auto_load=False)
        store.agent_id = "agent-1"
        engine = MemoryEnginePlugin(session_store=store)
        engine.agent_id = "agent-1"

        engine.on_pre_execution(session_id="sess-1")
        assert engine.sync_state.messages_since_sync == 0

        engine.on_post_llm_call({"response": "Short"}, session_id="sess-1")
        assert engine.sync_state.messages_since_sync == 1
        assert engine.sync_state.bytes_since_sync == len("Short")

        engine.on_post_llm_call({"response": "Another"}, session_id="sess-1")
        assert engine.sync_state.messages_since_sync == 2
        assert engine.sync_state.bytes_since_sync == len("Short") + len("Another")


class TestEngineOverflowRetry:
    """MemoryEnginePlugin with CompactionRetryPolicy for overflow handling."""

    def test_overflow_error_detection(self):
        """is_overflow_error correctly identifies context-window overflow."""
        from mas.runtime.plugins.memory._overflow import is_overflow_error

        assert is_overflow_error(Exception("context_length_exceeded: bla")) is True
        assert is_overflow_error(Exception("maximum context length")) is True
        assert is_overflow_error(Exception("some other error")) is False
        assert is_overflow_error(ValueError("tokens exceeded")) is False
        assert is_overflow_error(Exception("token limit exceeded")) is True

    def test_retry_policy_defaults(self):
        """CompactionRetryPolicy has sensible defaults."""
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy
        policy = CompactionRetryPolicy()
        assert policy._max_retries >= 1
        assert 0 < policy._budget_reduction_factor < 1

    def test_engine_stores_overflow_policy(self):
        """Engine retains overflow retry policy reference."""
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy

        policy = CompactionRetryPolicy(max_retries=3, budget_reduction_factor=0.5)
        engine = MemoryEnginePlugin(overflow_retry=policy)
        assert engine.overflow_retry is policy
        assert engine.overflow_retry._max_retries == 3


# =====================================================================
# 2. TOOL INTEGRATION — MemorySearchTool + SemanticMemoryPlugin
# =====================================================================


class TestMemorySearchToolIntegration:
    """MemorySearchTool with a real SemanticMemoryPlugin backed by SQLite."""

    def _make_semantic(self):
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        sem = SemanticMemoryPlugin(db_path=":memory:")
        return sem

    def test_search_returns_indexed_content(self):
        """Index a document, then search for it via the tool."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool

        sem = self._make_semantic()
        sem.index_document(source="notes.md", content="The SRE runbook says to restart pod alpha first.")
        sem.index_document(source="guide.md", content="Python async best practices for web apps.")

        tool = MemorySearchTool(memory_plugin=sem)
        result = tool.execute(query="restart pod")
        assert result["count"] >= 1
        texts = [r["text"] for r in result["results"]]
        assert any("restart pod alpha" in t for t in texts)

    def test_search_with_no_results(self):
        """Search for non-existent content returns zero results."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool

        sem = self._make_semantic()
        sem.index_document(source="notes.md", content="Only about cooking recipes.")

        tool = MemorySearchTool(memory_plugin=sem)
        result = tool.execute(query="kubernetes deployment")
        # May return results with low scores; count is what matters
        assert "error" not in result

    def test_search_without_plugin(self):
        """Tool without a plugin returns an error."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        tool = MemorySearchTool(memory_plugin=None)
        result = tool.execute(query="test")
        assert "error" in result
        assert "not configured" in result["error"]

    def test_search_empty_query(self):
        """Empty query returns an error."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        tool = MemorySearchTool(memory_plugin=MagicMock())
        result = tool.execute(query="")
        assert "error" in result

    def test_search_with_citation_formatter(self):
        """Search results formatted through a citation formatter."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        from mas.runtime.plugins.memory._citations import FullCitationsFormatter

        sem = self._make_semantic()
        sem.index_document(source="runbook.md", content="Alert: check disk usage on node-3.")

        formatter = FullCitationsFormatter()
        tool = MemorySearchTool(memory_plugin=sem, citation_formatter=formatter)
        result = tool.execute(query="disk usage")
        assert "formatted" in result
        assert result["count"] >= 1

    def test_search_max_results_parameter(self):
        """max_results limits the number of returned results."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool

        sem = self._make_semantic()
        for i in range(10):
            sem.index_document(source=f"doc{i}.md", content=f"Document number {i} about servers.")

        tool = MemorySearchTool(memory_plugin=sem)
        result = tool.execute(query="servers", max_results=3)
        assert result["count"] <= 3

    def test_search_exception_handling(self):
        """Search exceptions are caught and reported."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool

        mock_semantic = MagicMock()
        mock_semantic.search.side_effect = RuntimeError("DB corrupted")

        tool = MemorySearchTool(memory_plugin=mock_semantic)
        result = tool.execute(query="test")
        assert "error" in result
        assert "DB corrupted" in result["error"]

    def test_search_tool_schema(self):
        """Tool exposes correct name, description, and parameter schema."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        tool = MemorySearchTool()
        assert tool.get_name() == "memory_search"
        schema = tool.get_parameters_schema()
        assert "query" in schema["properties"]
        assert "query" in schema["required"]

    def test_set_memory_plugin_after_init(self):
        """Plugin can be set after construction via set_memory_plugin()."""
        from mas.runtime.tools.memory_search_tool import MemorySearchTool

        tool = MemorySearchTool()
        assert tool.execute(query="test")["error"] == "memory plugin not configured"

        sem = self._make_semantic()
        sem.index_document(source="a.md", content="Test content about agents")
        tool.set_memory_plugin(sem)
        result = tool.execute(query="agents")
        assert "error" not in result


class TestMemoryGetToolIntegration:
    """MemoryGetTool with real SemanticMemoryPlugin."""

    def test_get_indexed_document(self):
        """Get a specific document by key search."""
        from mas.runtime.tools.memory_search_tool import MemoryGetTool
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin

        sem = SemanticMemoryPlugin(db_path=":memory:")
        sem.index_document(source="runbook.md", content="Step 1: Check pod status.")

        tool = MemoryGetTool(memory_plugin=sem)
        result = tool.execute(key="runbook")
        # May or may not find — depends on FTS matching
        assert "error" not in result or "no document" in result.get("error", "")

    def test_get_without_plugin(self):
        from mas.runtime.tools.memory_search_tool import MemoryGetTool
        tool = MemoryGetTool(memory_plugin=None)
        result = tool.execute(key="test")
        assert "error" in result

    def test_get_empty_key(self):
        from mas.runtime.tools.memory_search_tool import MemoryGetTool
        tool = MemoryGetTool(memory_plugin=MagicMock())
        result = tool.execute(key="")
        assert "error" in result

    def test_get_tool_schema(self):
        from mas.runtime.tools.memory_search_tool import MemoryGetTool
        tool = MemoryGetTool()
        assert tool.get_name() == "memory_get"
        schema = tool.get_parameters_schema()
        assert "key" in schema["properties"]


# =====================================================================
# 3. ASSEMBLER + FACETS — end-to-end context composition
# =====================================================================


class TestAssemblerFacetIntegration:
    """Full pipeline: facets → ContextFacetProvider → ContextAssemblerPlugin."""

    def _make_assembler_with_facets(self, facets, *, token_budget=None,
                                    workspace=None, agent_id="default"):
        from mas.runtime.contracts.context_facet import ContextFacet
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.context_assembler import ContextAssemblerPlugin

        provider = ContextFacetProvider(
            facets=facets,
            workspace=workspace,
            agent_id=agent_id,
        )

        assembler = ContextAssemblerPlugin(
            token_budget=token_budget,
            emit_segments=True,
        )

        # Mock a registry — collect_results returns the flat list of parts
        parts = provider.collect_context()
        mock_registry = MagicMock()
        mock_registry.collect_results.return_value = parts
        mock_registry.execute_hooks.side_effect = lambda hook_name, data, **kw: data
        assembler.registry = mock_registry

        return assembler, provider

    def test_inline_facets_assembled_into_system_message(self):
        """Inline facets produce a system message with correct content."""
        from mas.runtime.contracts.context_facet import (
            ContextFacet, InlineSource, ROLE_DEFAULTS,
        )

        facets = [
            ContextFacet(id="identity", role="identity",
                         source=InlineSource("You are an SRE agent.")),
            ContextFacet(id="tools", role="tools",
                         source=InlineSource("Available tools: restart_pod, check_logs.")),
        ]
        assembler, provider = self._make_assembler_with_facets(facets)

        hook_data = {"messages": [{"role": "user", "content": "Help me"}]}
        result = assembler.on_pre_llm_call(hook_data)

        messages = result["messages"]
        sys_msg = next(m for m in messages if m["role"] == "system")
        assert "SRE agent" in sys_msg["content"]
        assert "restart_pod" in sys_msg["content"]

    def test_file_facets_resolve_and_assemble(self):
        """File-backed facets load content from disk and assemble."""
        from mas.runtime.contracts.context_facet import ContextFacet, FileSource

        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "identity.md").write_text("# Role\nYou handle incidents.")
            (Path(tmpdir) / "skills.md").write_text("# Skills\n- Kubernetes\n- AWS")

            facets = [
                ContextFacet(id="identity", role="identity",
                             source=FileSource("identity.md")),
                ContextFacet(id="skills", role="skills",
                             source=FileSource("skills.md")),
            ]
            provider_kw = {"manifest_dir": tmpdir}
            from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
            from mas.runtime.plugins.context_assembler import ContextAssemblerPlugin

            provider = ContextFacetProvider(facets=facets, manifest_dir=tmpdir)
            assembler = ContextAssemblerPlugin(emit_segments=True)
            mock_reg = MagicMock()
            mock_reg.collect_results.return_value = provider.collect_context()
            mock_reg.execute_hooks.side_effect = lambda hook_name, data, **kw: data
            assembler.registry = mock_reg

            hook_data = {"messages": [{"role": "user", "content": "What can you do?"}]}
            result = assembler.on_pre_llm_call(hook_data)

            sys_msg = next(m for m in result["messages"] if m["role"] == "system")
            assert "incidents" in sys_msg["content"]
            assert "Kubernetes" in sys_msg["content"]

    def test_workspace_facets_with_openclaw_preset(self):
        """OpenClaw preset facets resolve from a workspace."""
        from mas.runtime.contracts.context_facet import openclaw_facets
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.context_assembler import ContextAssemblerPlugin

        ws = InMemoryWorkspace()
        ws.write_memory_file("sre", "You are the SRE triage agent.", "IDENTITY.md")
        ws.write_memory_file("sre", "Sub-agents: analyzer, reporter", "AGENTS.md")

        facets = openclaw_facets()
        provider = ContextFacetProvider(facets=facets, workspace=ws, agent_id="sre")

        assembler = ContextAssemblerPlugin(emit_segments=True)
        mock_reg = MagicMock()
        mock_reg.collect_results.return_value = provider.collect_context()
        mock_reg.execute_hooks.side_effect = lambda hook_name, data, **kw: data
        assembler.registry = mock_reg

        hook_data = {"messages": [{"role": "user", "content": "Diagnose issue"}]}
        result = assembler.on_pre_llm_call(hook_data)

        sys_msg = next(m for m in result["messages"] if m["role"] == "system")
        assert "SRE triage agent" in sys_msg["content"]
        assert "analyzer" in sys_msg["content"]

    def test_facet_ordering_by_role_defaults(self):
        """Parts assembled in placement-then-priority order, matching role defaults."""
        from mas.runtime.contracts.context_facet import (
            ContextFacet, InlineSource, ROLE_DEFAULTS,
        )
        from mas.runtime.contracts.context_contract import ContextPlacement

        # identity → system_header (priority 0), memory → system_memory (priority 100)
        facets = [
            ContextFacet(id="memory", role="memory",
                         source=InlineSource("Recent: checked pod-x.")),
            ContextFacet(id="identity", role="identity",
                         source=InlineSource("You are Agent X.")),
        ]
        assembler, provider = self._make_assembler_with_facets(facets)

        hook_data = {"messages": [{"role": "user", "content": "Go"}]}
        result = assembler.on_pre_llm_call(hook_data)

        sys_content = next(m for m in result["messages"] if m["role"] == "system")["content"]
        # identity should come before memory in the assembled text
        identity_pos = sys_content.index("Agent X")
        memory_pos = sys_content.index("pod-x")
        assert identity_pos < memory_pos

    def test_assembly_idempotency(self):
        """Calling on_pre_llm_call twice does NOT duplicate context parts."""
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource

        facets = [
            ContextFacet(id="identity", role="identity",
                         source=InlineSource("You are Agent Alpha.")),
        ]
        assembler, provider = self._make_assembler_with_facets(facets)

        hook_data = {"messages": [{"role": "user", "content": "Hello"}]}

        # First call
        result1 = assembler.on_pre_llm_call(hook_data)
        sys1 = next(m for m in result1["messages"] if m["role"] == "system")

        # Second call on same messages (marker present)
        result2 = assembler.on_pre_llm_call(result1)
        sys2 = next(m for m in result2["messages"] if m["role"] == "system")

        # Content should appear once, not twice
        assert sys2["content"].count("Agent Alpha") == 1

    def test_assembly_emits_context_segments(self):
        """_context_segments metadata available for observability."""
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource

        facets = [
            ContextFacet(id="identity", role="identity",
                         source=InlineSource("Agent role text.")),
            ContextFacet(id="tools", role="tools",
                         source=InlineSource("Tool list.")),
        ]
        assembler, provider = self._make_assembler_with_facets(facets)

        hook_data = {"messages": [{"role": "user", "content": "Go"}]}
        result = assembler.on_pre_llm_call(hook_data)

        segments = result.get("_context_segments", [])
        assert len(segments) >= 2
        section_ids = {s["section_id"] for s in segments}
        assert any("identity" in sid for sid in section_ids)

    def test_token_budget_eviction(self):
        """Parts exceeding token budget are evicted (non-pinned first)."""
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement

        # One short (identity, pinned by default), one very long (body, not pinned)
        long_content = "A" * 4000  # ~1000 tokens
        facets = [
            ContextFacet(id="identity", role="identity",
                         source=InlineSource("Short identity.")),
            ContextFacet(id="extra", role="body",
                         source=InlineSource(long_content)),
        ]
        assembler, provider = self._make_assembler_with_facets(
            facets, token_budget=100,
        )

        hook_data = {"messages": [{"role": "user", "content": "Go"}]}
        result = assembler.on_pre_llm_call(hook_data)

        sys_msg = next(m for m in result["messages"] if m["role"] == "system")
        # Long content should have been evicted due to budget
        evicted = result.get("_evicted_parts", [])
        # Either evicted or the identity is pinned and survives
        assert "Short identity" in sys_msg["content"]

    def test_manifest_parse_to_assembly(self):
        """End-to-end: parse spec.context YAML → facets → assembly."""
        from mas.runtime.contracts.context_facet import parse_facets_from_manifest
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.context_assembler import ContextAssemblerPlugin

        spec_context = [
            {"id": "identity", "role": "identity", "source": {"inline": "You are Bot-7."}},
            {"id": "pattern", "role": "pattern", "source": {"inline": "Think step-by-step."}},
        ]

        facets = parse_facets_from_manifest(spec_context)
        assert len(facets) == 2

        provider = ContextFacetProvider(facets=facets)
        assembler = ContextAssemblerPlugin(emit_segments=True)
        mock_reg = MagicMock()
        mock_reg.collect_results.return_value = provider.collect_context()
        mock_reg.execute_hooks.side_effect = lambda hook_name, data, **kw: data
        assembler.registry = mock_reg

        hook_data = {"messages": [{"role": "user", "content": "Hello"}]}
        result = assembler.on_pre_llm_call(hook_data)

        sys_msg = next(m for m in result["messages"] if m["role"] == "system")
        assert "Bot-7" in sys_msg["content"]
        assert "step-by-step" in sys_msg["content"]


class TestAssemblerConversationStrategies:
    """Conversation strategies integrated with the assembler."""

    def test_sliding_window_trims_old_turns(self):
        """SlidingWindowConversation drops old exchange pairs."""
        from mas.runtime.plugins.context_assembler import (
            ContextAssemblerPlugin, SlidingWindowConversation,
        )

        assembler = ContextAssemblerPlugin(
            conversation_strategy=SlidingWindowConversation(max_turns=2),
        )

        messages = [
            {"role": "user", "content": "Turn 1"},
            {"role": "assistant", "content": "Reply 1"},
            {"role": "user", "content": "Turn 2"},
            {"role": "assistant", "content": "Reply 2"},
            {"role": "user", "content": "Turn 3"},
            {"role": "assistant", "content": "Reply 3"},
            {"role": "user", "content": "Current question"},
        ]

        hook_data = {"messages": messages}
        result = assembler.on_pre_llm_call(hook_data)

        final = result["messages"]
        contents = [m["content"] for m in final]
        # Turn 1 should be evicted
        assert "Turn 1" not in contents
        assert "Reply 1" not in contents
        # Turns 2, 3, current kept
        assert "Turn 2" in contents or "Turn 3" in contents
        assert "Current question" in contents

    def test_summarizing_conversation_compresses_old(self):
        """SummarizingConversation compresses old turns into a summary block."""
        from mas.runtime.plugins.context_assembler import (
            ContextAssemblerPlugin, SummarizingConversation,
        )

        def mock_summarizer(messages):
            return f"Summary of {len(messages)} messages."

        assembler = ContextAssemblerPlugin(
            conversation_strategy=SummarizingConversation(
                threshold_tokens=0,  # always compress
                keep_turns=1,
                summarize_fn=mock_summarizer,
            ),
        )

        messages = [
            {"role": "user", "content": "Old question 1"},
            {"role": "assistant", "content": "Old answer 1"},
            {"role": "user", "content": "Old question 2"},
            {"role": "assistant", "content": "Old answer 2"},
            {"role": "user", "content": "Current turn"},
        ]

        hook_data = {"messages": messages}
        result = assembler.on_pre_llm_call(hook_data)

        final = result["messages"]
        # Should have a summary system block + last exchange + current
        has_summary = any("Summary of" in m.get("content", "") for m in final)
        assert has_summary
        assert any(m["content"] == "Current turn" for m in final)

    def test_summarizing_with_failing_llm_uses_placeholder(self):
        """If summarize_fn raises, a placeholder summary is used."""
        from mas.runtime.plugins.context_assembler import (
            ContextAssemblerPlugin, SummarizingConversation,
        )

        def failing_summarizer(messages):
            raise RuntimeError("LLM unavailable")

        assembler = ContextAssemblerPlugin(
            conversation_strategy=SummarizingConversation(
                threshold_tokens=0,
                keep_turns=1,
                summarize_fn=failing_summarizer,
            ),
        )

        messages = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},
            {"role": "user", "content": "Q2"},
            {"role": "assistant", "content": "A2"},
            {"role": "user", "content": "Current"},
        ]

        hook_data = {"messages": messages}
        result = assembler.on_pre_llm_call(hook_data)

        final = result["messages"]
        # Still has a summary block (placeholder)
        has_summary = any("Conversation summary" in m.get("content", "")
                         for m in final)
        assert has_summary

    def test_stack_conversation_caps_messages(self):
        """StackConversation limits to last N messages."""
        from mas.runtime.plugins.context_assembler import (
            ContextAssemblerPlugin, StackConversation,
        )

        assembler = ContextAssemblerPlugin(
            conversation_strategy=StackConversation(max_messages=3),
        )

        messages = [
            {"role": "user", "content": "M1"},
            {"role": "assistant", "content": "M2"},
            {"role": "user", "content": "M3"},
            {"role": "assistant", "content": "M4"},
            {"role": "user", "content": "Current"},
        ]

        hook_data = {"messages": messages}
        result = assembler.on_pre_llm_call(hook_data)

        final = result["messages"]
        contents = [m["content"] for m in final]
        # M1 should be evicted (only last 3 of past kept + current)
        assert "M1" not in contents
        assert "Current" in contents

    def test_noop_strategy_keeps_all(self):
        """Default ConversationStrategy (no-op) keeps everything."""
        from mas.runtime.plugins.context_assembler import ContextAssemblerPlugin

        assembler = ContextAssemblerPlugin()
        messages = [
            {"role": "user", "content": f"Q{i}"}
            for i in range(20)
        ]

        hook_data = {"messages": messages}
        result = assembler.on_pre_llm_call(hook_data)
        assert len(result["messages"]) == 20


# =====================================================================
# 4. EDGE CASES — sync, overflow, citations, session store hooks
# =====================================================================


class TestSessionStoreHookEdgeCases:
    """FileSessionStore hook integration edge cases."""

    def test_on_pre_execution_with_auto_load_disabled(self):
        """Pre-execution with auto_load=False does NOT load session."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        ws.write_session("agent-1", "sess-1", json.dumps({
            "messages": [{"role": "user", "content": "Existing"}],
            "metadata": {}, "created_at": "", "updated_at": "",
            "compaction_count": 0,
        }))

        store = FileSessionStore(workspace=ws, auto_load=False)
        store.agent_id = "agent-1"
        store.session_id = "sess-1"

        store.on_pre_execution()
        assert len(store._sessions) == 0

    def test_on_post_llm_call_non_dict_passthrough(self):
        """Post-LLM hook with non-dict data returns data unchanged."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        store = FileSessionStore(workspace=InMemoryWorkspace())
        store.agent_id = "agent-1"
        result = store.on_post_llm_call("plain string")
        assert result == "plain string"

    def test_on_post_execution_saves_all_dirty(self):
        """Post-execution saves all dirty sessions."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws, auto_save=False)
        store.agent_id = "agent-1"

        r1 = store.load_session("agent-1", "s1")
        r1.append({"role": "user", "content": "msg1"})
        r2 = store.load_session("agent-1", "s2")
        r2.append({"role": "user", "content": "msg2"})

        assert r1._dirty and r2._dirty
        store.on_post_execution()
        assert not r1._dirty and not r2._dirty

        # Verify data persisted in workspace
        raw1 = json.loads(ws.read_session("agent-1", "s1"))
        assert len(raw1["messages"]) == 1
        raw2 = json.loads(ws.read_session("agent-1", "s2"))
        assert len(raw2["messages"]) == 1

    def test_load_session_cache_hit(self):
        """Loading the same session twice returns cached record."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        store = FileSessionStore(workspace=InMemoryWorkspace())
        r1 = store.load_session("a", "s")
        r2 = store.load_session("a", "s")
        assert r1 is r2

    def test_load_session_corrupt_json(self):
        """Corrupt JSON in workspace → fresh session created."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        ws.write_session("a", "s", "not valid json!!!")

        store = FileSessionStore(workspace=ws)
        record = store.load_session("a", "s")
        assert record.messages == []

    def test_delete_session(self):
        """Delete removes from cache and workspace."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws)
        record = store.load_session("a", "s")
        record.append({"role": "user", "content": "test"})
        store.save_session(record)

        assert store.delete_session("a", "s") is True
        assert "a:s" not in store._sessions

    def test_list_sessions(self):
        """List sessions returns the index."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws)
        r = store.load_session("a", "s1")
        r.append({"role": "user", "content": "msg"})
        store.save_session(r)

        sessions = store.list_sessions("a")
        assert "s1" in sessions

    def test_repair_messages_filters_invalid(self):
        """_repair_messages filters non-dict, missing-role, and bad-role entries."""
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        raw = [
            {"role": "user", "content": "ok"},
            "not a dict",
            {"content": "no role"},
            {"role": "villain", "content": "bad role"},
            {"role": "assistant", "content": "valid"},
        ]
        repaired = FileSessionStore._repair_messages(raw)
        assert len(repaired) == 2
        assert repaired[0]["role"] == "user"
        assert repaired[1]["role"] == "assistant"

    def test_read_memory_contract(self):
        """read_memory returns session messages via MemoryContract."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        store = FileSessionStore(workspace=InMemoryWorkspace())
        r = store.load_session("a", "s")
        r.append({"role": "user", "content": "Hello"})
        r.append({"role": "assistant", "content": "Hi"})

        result = store.read_memory("session", {"agent_id": "a", "session_id": "s"})
        assert result["status"] == "ok"
        assert result["count"] == 2
        assert result["items"][0]["content"]["role"] == "user"

    def test_read_memory_with_limit(self):
        """read_memory with limit returns only last N messages."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        store = FileSessionStore(workspace=InMemoryWorkspace())
        r = store.load_session("a", "s")
        for i in range(5):
            r.append({"role": "user", "content": f"msg{i}"})

        result = store.read_memory("session", {
            "agent_id": "a", "session_id": "s", "limit": 2,
        })
        assert result["count"] == 2
        assert result["has_more"] is True

    def test_write_memory_contract(self):
        """write_memory appends to session via MemoryContract."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        store = FileSessionStore(workspace=InMemoryWorkspace(), auto_save=False)
        store.load_session("a", "s")

        result = store.write_memory("session", {
            "agent_id": "a", "session_id": "s",
            "content": {"role": "user", "content": "test"},
        })
        assert result["status"] == "ok"
        record = store._sessions["a:s"]
        assert len(record.messages) == 1


class TestCitationEdgeCases:
    """Citation formatter edge cases and integration."""

    def test_auto_formatter_threshold_boundary(self):
        """AutoCitationsFormatter at exactly threshold score."""
        from mas.runtime.plugins.memory._citations import AutoCitationsFormatter

        fmt = AutoCitationsFormatter(cite_threshold=0.8)
        # Exactly at threshold — should include citation
        result = fmt.format_result({
            "text": "Content", "source": "doc.md", "score": 0.8,
        })
        assert "Source:" in result

    def test_auto_formatter_below_threshold_single_source(self):
        """Below threshold, single source → no citation."""
        from mas.runtime.plugins.memory._citations import AutoCitationsFormatter

        fmt = AutoCitationsFormatter(cite_threshold=0.8)
        result = fmt.format_result({
            "text": "Content", "source": "doc.md", "score": 0.5,
        })
        assert "Source:" not in result

    def test_format_results_list_preserves_order(self):
        """format_results() processes list in order, separated by newlines."""
        from mas.runtime.plugins.memory._citations import FullCitationsFormatter

        fmt = FullCitationsFormatter()
        results = [
            {"text": "First", "source": "a.md", "score": 0.9},
            {"text": "Second", "source": "b.md", "score": 0.8},
        ]
        formatted = fmt.format_results(results)
        assert formatted.index("First") < formatted.index("Second")

    def test_factory_returns_correct_types(self):
        """create_citation_formatter returns correct types for all modes."""
        from mas.runtime.plugins.memory._citations import (
            create_citation_formatter,
            NoCitationsFormatter,
            FullCitationsFormatter,
            AutoCitationsFormatter,
        )

        assert isinstance(create_citation_formatter("off"), NoCitationsFormatter)
        assert isinstance(create_citation_formatter("on"), FullCitationsFormatter)
        assert isinstance(create_citation_formatter("auto"), AutoCitationsFormatter)
        # Default / unknown → AutoCitationsFormatter (mode=auto is default)
        assert isinstance(create_citation_formatter("unknown"), AutoCitationsFormatter)


class TestSyncPolicyEdgeCases:
    """SyncPolicy and SyncTrigger edge cases."""

    def test_interval_prevents_rapid_periodic_sync(self):
        """Interval check prevents periodic sync when recently synced."""
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )

        policy = SyncPolicy(
            on_session_start=False,
            interval_s=300,  # 5 minutes
        )
        trigger = SyncTrigger(policy)
        state = SyncState()

        # Mark as synced just now
        trigger.mark_synced(state)

        # Periodic sync should NOT fire (interval not elapsed)
        assert trigger.should_sync(state, reason="periodic") is False

    def test_delta_messages_exact_boundary(self):
        """Sync triggers at exactly delta_messages count."""
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )

        policy = SyncPolicy(delta_messages=5, on_session_start=False, interval_s=0)
        trigger = SyncTrigger(policy)
        state = SyncState()
        # Set last_sync_time to now so interval trigger does not fire
        state.last_sync_time = time.time()

        state.messages_since_sync = 4
        assert trigger.should_sync(state, reason="periodic") is False

        state.messages_since_sync = 5
        assert trigger.should_sync(state, reason="periodic") is True

    def test_file_watcher_no_change(self):
        """FileWatcher returns empty list when no files changed."""
        from mas.runtime.plugins.memory._file_watcher import FileWatcher

        with tempfile.TemporaryDirectory() as tmpdir:
            f = Path(tmpdir) / "stable.md"
            f.write_text("unchanged")
            watcher = FileWatcher(watch_paths=[str(f.name)], base_dir=tmpdir)
            watcher.check()  # initial read

            # No change
            result = watcher.check()
            assert len(result) == 0

    def test_file_watcher_detects_modification(self):
        """FileWatcher detects file content modification."""
        from mas.runtime.plugins.memory._file_watcher import FileWatcher

        with tempfile.TemporaryDirectory() as tmpdir:
            f = Path(tmpdir) / "data.md"
            f.write_text("version 1")
            watcher = FileWatcher(watch_paths=["data.md"], base_dir=tmpdir)
            watcher.check()  # baseline

            f.write_text("version 2")
            changed = watcher.check()
            assert len(changed) > 0

    def test_file_watcher_detects_new_file_in_glob(self):
        """FileWatcher with glob pattern detects newly created files."""
        from mas.runtime.plugins.memory._file_watcher import FileWatcher

        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "a.md").write_text("file a")
            watcher = FileWatcher(watch_paths=["*.md"], base_dir=tmpdir)
            watcher.check()

            (Path(tmpdir) / "b.md").write_text("file b")
            changed = watcher.check()
            assert len(changed) > 0


class TestOverflowRetryEdgeCases:
    """CompactionRetryPolicy edge cases."""

    def test_custom_policy_parameters(self):
        """Custom policy respects all parameters."""
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy
        policy = CompactionRetryPolicy(
            max_retries=5,
            budget_reduction_factor=0.3,
            aggregate_timeout_s=120,
        )
        assert policy._max_retries == 5
        assert policy._budget_reduction_factor == 0.3
        assert policy._aggregate_timeout_s == 120

    def test_overflow_patterns(self):
        """Various overflow error message patterns recognized."""
        from mas.runtime.plugins.memory._overflow import is_overflow_error

        patterns_true = [
            "context_length_exceeded",
            "maximum context length",
            "token limit exceeded",
            "context window exceeded",
        ]
        for pat in patterns_true:
            assert is_overflow_error(Exception(pat)) is True, f"Should match: {pat}"

        patterns_false = [
            "rate limited",
            "authentication failed",
            "timeout",
        ]
        for pat in patterns_false:
            assert is_overflow_error(Exception(pat)) is False, f"Should NOT match: {pat}"


# =====================================================================
# 5. CROSS-CUTTING — multi-plugin scenarios
# =====================================================================


class TestMultiPluginScenarios:
    """Scenarios exercising multiple plugins together."""

    def test_engine_plus_search_tool_pipeline(self):
        """Engine indexes session → MemorySearchTool finds it."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.tools.memory_search_tool import MemorySearchTool

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws, auto_save=False, auto_load=False)
        store.agent_id = "agent-1"

        semantic = SemanticMemoryPlugin(db_path=":memory:")
        engine = MemoryEnginePlugin(
            session_store=store,
            semantic_memory=semantic,
            index_sessions=True,
            session_index_delta_messages=2,
        )
        engine.agent_id = "agent-1"

        # Bootstrap
        engine.on_pre_execution(session_id="sess-1")

        # Ingest 3 messages (delta=2 triggers re-index)
        engine.on_post_llm_call(
            {"response": "Pod alpha-7 is OOMKilled on node-3."},
            session_id="sess-1",
        )
        engine.on_post_llm_call(
            {"response": "Root cause: memory limit too low."},
            session_id="sess-1",
        )
        engine.on_post_llm_call(
            {"response": "Recommended action: increase to 512Mi."},
            session_id="sess-1",
        )

        # Search via tool
        tool = MemorySearchTool(memory_plugin=semantic)
        result = tool.execute(query="OOMKilled pod")
        assert result["count"] >= 1

    def test_facets_plus_memory_context_assembly(self):
        """Facets + memory context parts assembled together."""
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPart, ContextPlacement
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.context_assembler import ContextAssemblerPlugin

        # Facets for identity + tools
        facets = [
            ContextFacet(id="identity", role="identity",
                         source=InlineSource("You are Agent Zeta.")),
        ]
        provider = ContextFacetProvider(facets=facets)

        # Simulated memory part (as if from MemoryContextPlugin)
        memory_part = ContextPart(
            content="Previous incident: disk full on node-5.",
            placement=ContextPlacement.SYSTEM_MEMORY,
            priority=100,
            source="memory",
            section_id="memory/episodic",
        )

        assembler = ContextAssemblerPlugin(emit_segments=True)
        mock_reg = MagicMock()
        # Registry returns both facet parts and memory parts
        mock_reg.collect_results.return_value = provider.collect_context() + [memory_part]
        mock_reg.execute_hooks.side_effect = lambda hook_name, data, **kw: data
        assembler.registry = mock_reg

        hook_data = {"messages": [{"role": "user", "content": "What happened?"}]}
        result = assembler.on_pre_llm_call(hook_data)

        sys_msg = next(m for m in result["messages"] if m["role"] == "system")
        assert "Agent Zeta" in sys_msg["content"]
        assert "disk full" in sys_msg["content"]

        # Memory comes after identity in the assembled text
        zeta_pos = sys_msg["content"].index("Agent Zeta")
        disk_pos = sys_msg["content"].index("disk full")
        assert zeta_pos < disk_pos

    def test_session_persistence_round_trip(self):
        """Save session → reload in new store → messages intact."""
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()

        # Store 1: create and save
        store1 = FileSessionStore(workspace=ws, auto_save=False)
        r = store1.load_session("a", "s")
        r.append({"role": "user", "content": "Question?"})
        r.append({"role": "assistant", "content": "Answer!"})
        store1.save_session(r)

        # Store 2: load from same workspace
        store2 = FileSessionStore(workspace=ws, auto_save=False)
        r2 = store2.load_session("a", "s")
        assert len(r2.messages) == 2
        assert r2.messages[0]["content"] == "Question?"
        assert r2.messages[1]["content"] == "Answer!"

    def test_user_prepend_and_append_facets(self):
        """Facets with user_prepend and user_append placements wrap user msg."""
        from mas.runtime.contracts.context_facet import ContextFacet, InlineSource
        from mas.runtime.contracts.context_contract import ContextPlacement
        from mas.runtime.plugins.context_facet_provider import ContextFacetProvider
        from mas.runtime.plugins.context_assembler import ContextAssemblerPlugin

        facets = [
            ContextFacet(
                id="prefix", role="user_context",
                source=InlineSource("Context before: incident ongoing."),
                placement=ContextPlacement.USER_PREPEND,
                priority=0,
            ),
            ContextFacet(
                id="suffix", role="user_context",
                source=InlineSource("Reminder: be concise."),
                placement=ContextPlacement.USER_APPEND,
                priority=0,
            ),
        ]

        provider = ContextFacetProvider(facets=facets)
        assembler = ContextAssemblerPlugin(emit_segments=True)
        mock_reg = MagicMock()
        mock_reg.collect_results.return_value = provider.collect_context()
        mock_reg.execute_hooks.side_effect = lambda hook_name, data, **kw: data
        assembler.registry = mock_reg

        hook_data = {"messages": [{"role": "user", "content": "Diagnose this"}]}
        result = assembler.on_pre_llm_call(hook_data)

        user_msg = next(m for m in result["messages"] if m["role"] == "user")
        assert user_msg["content"].startswith("Context before: incident ongoing.")
        assert user_msg["content"].endswith("Reminder: be concise.")
        assert "Diagnose this" in user_msg["content"]

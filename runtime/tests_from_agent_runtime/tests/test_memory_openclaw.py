"""Tests for OpenClaw-equivalent memory plugins.

Covers:
- FileSessionStore: persistence, load/save, repair, append, index
- ChunkedCompactionStrategy: token-based compaction, chunking, identifier preservation
- SemanticMemoryPlugin: indexing, FTS search, hybrid search, caching, context injection
- MemoryEnginePlugin: lifecycle orchestration
- MemoryProviderPlugin → MemoryContract unification (G7)
- autonomous/openclaw flavour registration
"""

from __future__ import annotations

import json
import os
import tempfile
import shutil
import pytest
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock


# =====================================================================
# FileSessionStore
# =====================================================================

class TestFileSessionStore:
    """Tests for session persistence — OpenClaw equivalence."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        self.store = FileSessionStore(state_dir=self.tmpdir, auto_save=True, auto_load=True)

    def teardown_method(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_create_and_load_session(self):
        """New session is created on first load, persists on save, reloads correctly."""
        record = self.store.load_session("agent-1", "session-1")
        assert record.session_id == "session-1"
        assert record.agent_id == "agent-1"
        assert record.messages == []

        record.append({"role": "user", "content": "Hello"})
        record.append({"role": "assistant", "content": "Hi there"})
        self.store.save_session(record)

        # Clear in-memory cache and reload from disk
        self.store._sessions.clear()
        reloaded = self.store.load_session("agent-1", "session-1")
        assert len(reloaded.messages) == 2
        assert reloaded.messages[0]["role"] == "user"
        assert reloaded.messages[1]["content"] == "Hi there"

    def test_file_layout_matches_openclaw(self):
        """Storage layout: {state_dir}/agents/{agent_id}/sessions/{session_id}/messages.json"""
        record = self.store.load_session("myagent", "sess42")
        record.append({"role": "user", "content": "test"})
        self.store.save_session(record)

        expected_path = Path(self.tmpdir) / "agents" / "myagent" / "sessions" / "sess42" / "messages.json"
        assert expected_path.exists()
        data = json.loads(expected_path.read_text())
        assert data["session_id"] == "sess42"
        assert len(data["messages"]) == 1

    def test_sessions_index(self):
        """sessions.json index is updated on save."""
        record = self.store.load_session("a1", "s1")
        record.append({"role": "user", "content": "msg"})
        self.store.save_session(record)

        idx_path = Path(self.tmpdir) / "agents" / "a1" / "sessions" / "sessions.json"
        assert idx_path.exists()
        index = json.loads(idx_path.read_text())
        assert "s1" in index
        assert index["s1"]["message_count"] == 1

    def test_repair_malformed_messages(self):
        """Messages without 'role' are stripped on load (mirrors session-file-repair.ts)."""
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        repaired = FileSessionStore._repair_messages([
            {"role": "user", "content": "ok"},
            {"bad_field": "no role"},
            {"role": "invalid_role", "content": "bad"},
            {"role": "assistant", "content": "good"},
        ])
        assert len(repaired) == 2
        assert repaired[0]["role"] == "user"
        assert repaired[1]["role"] == "assistant"

    def test_write_lock_prevents_corruption(self):
        """Concurrent writes to the same session do not corrupt."""
        import threading
        record = self.store.load_session("a", "s")
        errors = []

        def writer(n):
            try:
                for i in range(10):
                    record.append({"role": "user", "content": f"msg-{n}-{i}"})
                    self.store.save_session(record)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        # File should be valid JSON
        path = self.store._messages_path("a", "s")
        data = json.loads(path.read_text())
        assert isinstance(data["messages"], list)

    def test_delete_session(self):
        record = self.store.load_session("a", "s")
        record.append({"role": "user", "content": "x"})
        self.store.save_session(record)
        assert self.store.delete_session("a", "s")
        assert not self.store._session_dir("a", "s").exists()

    def test_memory_contract_read_write(self):
        """FileSessionStore implements MemoryContract read_memory / write_memory."""
        self.store.write_memory("session", {
            "agent_id": "a1", "session_id": "s1",
            "content": {"role": "user", "content": "hello"},
        })
        result = self.store.read_memory("session", {
            "agent_id": "a1", "session_id": "s1",
        })
        assert result["status"] == "ok"
        assert result["count"] >= 1


# =====================================================================
# ChunkedCompactionStrategy
# =====================================================================

class TestChunkedCompaction:
    """Tests for OpenClaw-equivalent compaction."""

    def setup_method(self):
        from mas.runtime.plugins.memory_compaction import ChunkedCompactionStrategy
        self.strategy = ChunkedCompactionStrategy(
            reserve_tokens=100,
            keep_recent_ratio=0.4,
            identifier_preservation=True,
        )

    def _make_messages(self, n: int, chars_each: int = 200) -> List[Dict[str, Any]]:
        return [
            {"role": "user" if i % 2 == 0 else "assistant",
             "content": f"Message {i}: " + "x" * chars_each}
            for i in range(n)
        ]

    def test_no_compaction_within_budget(self):
        """Messages under budget are returned unchanged."""
        msgs = self._make_messages(4)
        result = self.strategy.manage_history(msgs, budget_tokens=10000)
        assert result == msgs

    def test_compaction_triggers_on_overflow(self):
        """When over budget, old messages are compressed into a summary block."""
        msgs = self._make_messages(20, chars_each=400)
        result = self.strategy.manage_history(msgs, budget_tokens=500)

        # First message should be a summary block
        assert result[0]["role"] == "system"
        assert "[Conversation summary" in result[0]["content"]
        # Recent messages preserved
        assert len(result) < len(msgs)

    def test_keep_recent_ratio(self):
        """At least keep_recent_ratio of messages are preserved verbatim."""
        msgs = self._make_messages(10, chars_each=400)
        result = self.strategy.manage_history(msgs, budget_tokens=200)
        # 40% of 10 = 4 messages + 1 summary block
        verbatim = [m for m in result if m["role"] != "system" or "[Conversation summary" not in m.get("content", "")]
        assert len(verbatim) >= 4

    def test_identifier_preservation_instructions(self):
        """When identifier_preservation=True, instructions are included."""
        from mas.runtime.plugins.memory_compaction import IDENTIFIER_PRESERVATION_INSTRUCTIONS
        instructions = self.strategy._build_instructions()
        assert "Preserve all opaque identifiers" in instructions

    def test_custom_summarize_fn(self):
        """Custom summarize_fn is called for chunk summarization."""
        calls = []
        def mock_summarize(messages, instructions):
            calls.append(len(messages))
            return f"Summary of {len(messages)} messages"

        from mas.runtime.plugins.memory_compaction import ChunkedCompactionStrategy
        strat = ChunkedCompactionStrategy(
            reserve_tokens=100,
            summarize_fn=mock_summarize,
        )
        msgs = self._make_messages(20, chars_each=400)
        result = strat.manage_history(msgs, budget_tokens=200)

        assert len(calls) > 0
        assert "Summary of" in result[0]["content"]

    def test_empty_input(self):
        assert self.strategy.manage_history([], budget_tokens=1000) == []

    def test_chunking_splits_correctly(self):
        """Messages are split into multiple chunks based on token share."""
        msgs = self._make_messages(40, chars_each=400)
        chunks = self.strategy._split_into_chunks(msgs)
        assert len(chunks) >= 1
        # All messages accounted for
        total = sum(len(c) for c in chunks)
        assert total == len(msgs)


# =====================================================================
# SemanticMemoryPlugin
# =====================================================================

class TestSemanticMemory:
    """Tests for SQLite-backed semantic memory — OpenClaw equivalence."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.sqlite")
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        self.mem = SemanticMemoryPlugin(
            db_path=self.db_path,
            embed_fn=None,  # FTS-only mode
            cache_enabled=True,
            cache_max_entries=10,
        )
        self.mem.agent_id = "test-agent"

    def teardown_method(self):
        self.mem.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_index_and_search_fts(self):
        """Index a document and retrieve via full-text search."""
        self.mem.index_document(
            source="test-doc",
            content="The quick brown fox jumps over the lazy dog",
        )
        results = self.mem.search("brown fox")
        assert len(results) >= 1
        assert "brown fox" in results[0]["text"]

    def test_index_session_transcript(self):
        """Session transcripts are indexed and searchable."""
        self.mem.index_session_transcript("agent1", "sess1", [
            {"role": "user", "content": "I need help with Python decorators"},
            {"role": "assistant", "content": "Decorators wrap functions to add behavior"},
        ])
        results = self.mem.search("Python decorators")
        assert len(results) >= 1

    def test_min_score_filtering(self):
        """Results below min_score are excluded."""
        self.mem.index_document(source="doc1", content="Quantum computing basics")
        results = self.mem.search("totally unrelated topic xyz", min_score=0.99)
        # With FTS only, irrelevant query should return nothing above threshold
        assert len(results) == 0

    def test_cache_hit(self):
        """Repeated queries hit the cache."""
        self.mem.index_document(source="doc", content="Cache test content here")
        r1 = self.mem.search("cache test")
        r2 = self.mem.search("cache test")
        assert r1 == r2

    def test_cache_invalidation_on_index(self):
        """Cache is cleared when new documents are indexed."""
        self.mem.index_document(source="doc1", content="First document")
        _ = self.mem.search("first")
        assert len(self.mem._cache) > 0
        self.mem.index_document(source="doc2", content="Second document")
        assert len(self.mem._cache) == 0

    def test_memory_contract_read_write(self):
        """SemanticMemoryPlugin implements MemoryContract interface."""
        result = self.mem.write_memory("semantic", {
            "content": "Knowledge about neural networks and deep learning",
            "source": "manual",
        })
        assert result["status"] == "ok"

        read = self.mem.read_memory("semantic", {"search": "neural networks"})
        assert read["status"] == "ok"
        assert read["count"] >= 1

    def test_collect_context_returns_context_part(self):
        """collect_context() returns a ContextPart for prompt injection."""
        self.mem.index_document(source="doc", content="Important fact about memory systems")
        self.mem._pending_query = "memory systems"
        parts = self.mem.collect_context()
        assert len(parts) >= 1
        assert parts[0].source == "memory:semantic"
        assert "Important fact" in parts[0].content

    def test_with_embed_fn(self):
        """Vector search works when embed_fn is provided."""
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin

        def mock_embed(texts):
            # Simple mock: return normalized random-ish vectors
            import hashlib
            results = []
            for t in texts:
                h = hashlib.md5(t.encode()).hexdigest()
                vec = [int(c, 16) / 15.0 for c in h]
                results.append(vec)
            return results

        mem = SemanticMemoryPlugin(
            db_path=os.path.join(self.tmpdir, "vec.sqlite"),
            embed_fn=mock_embed,
        )
        mem.agent_id = "test"
        mem.index_document(source="doc", content="Vector search test document about AI agents")
        results = mem.search("AI agents")
        # Should return at least the FTS match
        assert len(results) >= 1
        mem.close()

    def test_chunking(self):
        """Long documents are chunked correctly."""
        from mas.runtime.plugins.memory_semantic import _chunk_text
        text = "word " * 2000  # ~2000 tokens
        chunks = _chunk_text(text, chunk_tokens=400, overlap_tokens=80)
        assert len(chunks) > 1
        # Chunks overlap
        if len(chunks) >= 2:
            assert chunks[1]["char_start"] < chunks[0]["char_end"]


# =====================================================================
# MemoryEnginePlugin
# =====================================================================

class TestMemoryEngine:
    """Tests for the lifecycle coordinator."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin

        self.session_store = FileSessionStore(state_dir=self.tmpdir)
        self.engine = MemoryEnginePlugin(
            session_store=self.session_store,
            semantic_memory=None,
        )
        self.engine.agent_id = "test-agent"

    def teardown_method(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_bootstrap_loads_session(self):
        """on_pre_execution loads the session from disk."""
        # Pre-create a session
        record = self.session_store.load_session("test-agent", "s1")
        record.append({"role": "user", "content": "previous"})
        self.session_store.save_session(record)
        self.session_store._sessions.clear()

        self.engine.on_pre_execution(session_id="s1")
        loaded = self.session_store._sessions.get("test-agent:s1")
        assert loaded is not None
        assert len(loaded.messages) == 1

    def test_ingest_appends_response(self):
        """on_post_llm_call appends the assistant message."""
        self.session_store.load_session("test-agent", "s1")
        self.engine.on_post_llm_call(
            {"response": "I can help with that"},
            session_id="s1",
        )
        record = self.session_store._sessions["test-agent:s1"]
        assert record.messages[-1]["role"] == "assistant"
        assert "help" in record.messages[-1]["content"]

    def test_maintain_saves_dirty_sessions(self):
        """on_post_execution persists all dirty sessions."""
        record = self.session_store.load_session("test-agent", "s1")
        record.append({"role": "user", "content": "test"})
        assert record._dirty

        self.engine.on_post_execution()
        assert not record._dirty

        # Verify file exists
        path = self.session_store._messages_path("test-agent", "s1")
        assert path.exists()


# =====================================================================
# G7: MemoryProviderPlugin → MemoryContract unification
# =====================================================================

class TestMemoryProviderUnification:
    """Verify MemoryProviderPlugin extends MemoryContract."""

    def test_inherits_from_memory_contract(self):
        from mas.runtime.plugins.memory_provider_plugin import MemoryProviderPlugin
        from mas.runtime.contracts.memory_contract import MemoryContract
        assert issubclass(MemoryProviderPlugin, MemoryContract)

    def test_file_session_store_is_memory_contract(self):
        from mas.runtime.plugins.memory_session_store import FileSessionStore
        from mas.runtime.contracts.memory_contract import MemoryContract
        assert issubclass(FileSessionStore, MemoryContract)

    def test_semantic_memory_is_memory_contract(self):
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        from mas.runtime.contracts.memory_contract import MemoryContract
        assert issubclass(SemanticMemoryPlugin, MemoryContract)


# =====================================================================
# autonomous/openclaw flavour
# =====================================================================

class TestOpenClawFlavour:
    """Verify the autonomous/openclaw flavour YAML is present and correct."""

    @staticmethod
    def _load_oc_plugins():
        from mas.runtime.manifest.flavour_manifest import FlavourManifest
        from mas.runtime.builder import _load_bundled_flavour
        path = _load_bundled_flavour("autonomous/openclaw")
        assert path is not None, "bundled autonomous-openclaw.yaml not found"
        fm = FlavourManifest.load(path, validate=False)
        return fm.plugins

    def test_flavour_exists(self):
        from mas.runtime.builder import _load_bundled_flavour
        assert _load_bundled_flavour("autonomous/openclaw") is not None

    def test_flavour_has_memory_components(self):
        plugins = self._load_oc_plugins()
        class_names = [p["class_name"] for p in plugins]
        assert "FileSessionStore" in class_names
        assert "SemanticMemoryPlugin" in class_names
        assert "ChunkedCompactionStrategy" in class_names
        assert "MemoryEnginePlugin" in class_names
        assert "MemoryContextPlugin" in class_names
        assert "ContextAssemblerPlugin" in class_names
        assert "ObservabilityPlugin" in class_names

    def test_flavour_has_openclaw_defaults(self):
        """Verify OpenClaw-equivalent defaults are set."""
        plugins = self._load_oc_plugins()
        components = {p["class_name"]: p for p in plugins}

        # Session store defaults
        ss = components["FileSessionStore"]["config"]
        assert ss["auto_save"] is True
        assert ss["auto_load"] is True

        # Semantic memory defaults (from OpenClaw memory-search.ts)
        sm = components["SemanticMemoryPlugin"]["config"]
        assert sm["chunk_tokens"] == 400
        assert sm["chunk_overlap"] == 80
        assert sm["max_results"] == 6
        assert sm["min_score"] == 0.35
        assert sm["vector_weight"] == 0.7
        assert sm["text_weight"] == 0.3

        # Compaction defaults (from OpenClaw compaction.ts)
        cc = components["ChunkedCompactionStrategy"]["config"]
        assert cc["reserve_tokens"] == 20000
        assert cc["keep_recent_ratio"] == 0.4
        assert cc["min_chunk_ratio"] == 0.15
        assert cc["safety_margin"] == 1.2
        assert cc["identifier_preservation"] is True

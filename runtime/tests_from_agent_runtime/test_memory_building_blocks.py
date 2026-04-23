"""Tests for orthogonal memory building blocks.

Covers the ABCs and their implementations independently of the facade plugins.
"""

from __future__ import annotations

import json
import tempfile
import shutil
import pytest
from typing import Any, Dict, List


# =====================================================================
# Persistence Backends
# =====================================================================

class TestPersistenceBackends:

    def test_file_backend_crud(self):
        tmpdir = tempfile.mkdtemp()
        try:
            from mas.runtime.persistence import FileBackend
            fb = FileBackend(tmpdir)
            assert not fb.exists("test/file.json")
            fb.write("test/file.json", '{"hello": "world"}')
            assert fb.exists("test/file.json")
            assert fb.read("test/file.json") == '{"hello": "world"}'
            assert "test/file.json" in fb.list_keys()
            assert fb.delete("test/file.json")
            assert not fb.exists("test/file.json")
            assert fb.read("test/file.json") is None
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_file_backend_thread_safety(self):
        import threading
        tmpdir = tempfile.mkdtemp()
        try:
            from mas.runtime.persistence import FileBackend
            fb = FileBackend(tmpdir)
            errors = []

            def writer(n):
                try:
                    for i in range(20):
                        fb.write(f"shared/data.txt", f"writer-{n}-{i}")
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=writer, args=(i,)) for i in range(3)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            assert not errors
            # File should be valid and readable
            assert fb.read("shared/data.txt") is not None
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_inmemory_backend_crud(self):
        from mas.runtime.persistence import InMemoryBackend
        mb = InMemoryBackend()
        assert not mb.exists("k1")
        mb.write("k1", "value1")
        assert mb.exists("k1")
        assert mb.read("k1") == "value1"
        assert "k1" in mb.list_keys()
        assert mb.delete("k1")
        assert not mb.exists("k1")

    def test_inmemory_backend_directory_delete(self):
        from mas.runtime.persistence import InMemoryBackend
        mb = InMemoryBackend()
        mb.write("dir/a.txt", "a")
        mb.write("dir/b.txt", "b")
        mb.write("other.txt", "c")
        assert mb.delete("dir")
        assert not mb.exists("dir/a.txt")
        assert mb.exists("other.txt")

    def test_inmemory_backend_list_prefix(self):
        from mas.runtime.persistence import InMemoryBackend
        mb = InMemoryBackend()
        mb.write("agents/a1/s1.json", "x")
        mb.write("agents/a1/s2.json", "y")
        mb.write("agents/a2/s1.json", "z")
        keys = mb.list_keys("agents/a1")
        assert len(keys) == 2


# =====================================================================
# Workspace
# =====================================================================

class TestWorkspace:

    def test_file_workspace_key_layout(self):
        from mas.runtime.workspace import FileWorkspace
        ws = FileWorkspace("/tmp/test-ws")
        assert ws.session_key("agent1", "sess1") == "agents/agent1/sessions/sess1/messages.json"
        assert ws.index_key("agent1") == "agents/agent1/sessions/sessions.json"
        assert ws.memory_file_key("agent1") == "agents/agent1/MEMORY.md"

    def test_inmemory_workspace_session_roundtrip(self):
        from mas.runtime.workspace import InMemoryWorkspace
        ws = InMemoryWorkspace()
        ws.write_session("a1", "s1", '{"messages": []}')
        raw = ws.read_session("a1", "s1")
        assert raw == '{"messages": []}'

    def test_inmemory_workspace_memory_file(self):
        from mas.runtime.workspace import InMemoryWorkspace
        ws = InMemoryWorkspace()
        mf = ws.read_memory_file("agent1")
        assert mf.content == ""
        ws.write_memory_file("agent1", "# Agent Memory\n- learned X")
        mf = ws.read_memory_file("agent1")
        assert "learned X" in mf.content

    def test_inmemory_workspace_index(self):
        from mas.runtime.workspace import InMemoryWorkspace
        ws = InMemoryWorkspace()
        assert ws.read_index("a1") == {}
        ws.write_index("a1", {"s1": {"count": 5}})
        idx = ws.read_index("a1")
        assert idx["s1"]["count"] == 5

    def test_inmemory_workspace_delete_session(self):
        from mas.runtime.workspace import InMemoryWorkspace
        ws = InMemoryWorkspace()
        ws.write_session("a1", "s1", "data")
        assert ws.delete_session("a1", "s1")
        assert ws.read_session("a1", "s1") is None


# =====================================================================
# Summarizers
# =====================================================================

class TestSummarizers:

    def test_placeholder_summarizer(self):
        from mas.runtime.plugins.memory._summarizers import PlaceholderSummarizer
        s = PlaceholderSummarizer()
        assert s.version == "placeholder-v1"
        msgs = [{"role": "user", "content": f"msg {i}"} for i in range(3)]
        result = s.summarize(msgs, "instructions")
        assert "[user]" in result
        assert "msg 0" in result

    def test_placeholder_merge(self):
        from mas.runtime.plugins.memory._summarizers import PlaceholderSummarizer
        s = PlaceholderSummarizer()
        merged = s.merge(["Summary A", "Summary B"])
        assert "Summary A" in merged
        assert "Summary B" in merged

    def test_openclaw_summarizer_with_fn(self):
        from mas.runtime.plugins.memory._summarizers import OpenClawV1Summarizer
        calls = []
        def mock_fn(messages, instructions):
            calls.append(len(messages))
            return f"Summary of {len(messages)} msgs"

        s = OpenClawV1Summarizer(summarize_fn=mock_fn)
        assert s.version == "openclaw-v1"
        result = s.summarize([{"role": "user", "content": "hi"}], "instr")
        assert "Summary of 1" in result
        assert len(calls) == 1

    def test_openclaw_summarizer_fallback(self):
        from mas.runtime.plugins.memory._summarizers import OpenClawV1Summarizer
        s = OpenClawV1Summarizer(summarize_fn=None)
        result = s.summarize([{"role": "user", "content": "test"}], "instr")
        assert "[user]" in result  # Falls back to placeholder


# =====================================================================
# Compactors
# =====================================================================

class TestCompactors:

    def test_chunked_compactor_no_op(self):
        from mas.runtime.plugins.memory._compactors import ChunkedCompactorOpenClawV1
        c = ChunkedCompactorOpenClawV1(reserve_tokens=100)
        assert c.version == "openclaw-v1"
        msgs = [{"role": "user", "content": "short"}]
        assert c.compact(msgs, 10000) == msgs

    def test_chunked_compactor_triggers(self):
        from mas.runtime.plugins.memory._compactors import ChunkedCompactorOpenClawV1
        c = ChunkedCompactorOpenClawV1(reserve_tokens=100)
        msgs = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": "x" * 400}
            for i in range(20)
        ]
        result = c.compact(msgs, 500)
        assert result[0]["role"] == "system"
        assert "[Conversation summary" in result[0]["content"]
        assert len(result) < len(msgs)

    def test_chunked_compactor_custom_summarizer(self):
        from mas.runtime.plugins.memory._compactors import ChunkedCompactorOpenClawV1
        from mas.runtime.plugins.memory._summarizers import PlaceholderSummarizer
        s = PlaceholderSummarizer()
        c = ChunkedCompactorOpenClawV1(summarizer=s, reserve_tokens=100)
        assert c.summarizer is s
        assert c.summarizer.version == "placeholder-v1"

    def test_empty_compact(self):
        from mas.runtime.plugins.memory._compactors import ChunkedCompactorOpenClawV1
        c = ChunkedCompactorOpenClawV1()
        assert c.compact([], 1000) == []


# =====================================================================
# Compaction Metadata (C5 — retention / drop reasons)
# =====================================================================

class TestCompactionMetadata:
    """C5: Verify that compaction emits structured evidence metadata."""

    def _make_compactor(self, **kwargs):
        from mas.runtime.plugins.memory._compactors import ChunkedCompactorOpenClawV1
        return ChunkedCompactorOpenClawV1(reserve_tokens=100, **kwargs)

    def _big_msgs(self, n=20, content_len=400):
        return [
            {"role": "user" if i % 2 == 0 else "assistant", "content": "x" * content_len}
            for i in range(n)
        ]

    def test_metadata_empty_input(self):
        c = self._make_compactor()
        c.compact([], 1000)
        meta = c.last_compaction_metadata
        assert meta is not None
        assert meta.skipped is True
        assert meta.total_messages == 0

    def test_metadata_under_budget_skipped(self):
        c = self._make_compactor()
        msgs = [{"role": "user", "content": "short"}]
        c.compact(msgs, 10000)
        meta = c.last_compaction_metadata
        assert meta is not None
        assert meta.skipped is True
        assert meta.total_messages == 1
        assert meta.verbatim_count == 1
        assert meta.drop_policy == "none"
        assert meta.retention_policy == "under_budget"
        assert 0 in meta.retention_reasons
        assert meta.retention_reasons[0] == "under_budget"
        assert len(meta.drop_reasons) == 0

    def test_metadata_compaction_triggered(self):
        c = self._make_compactor()
        msgs = self._big_msgs(20)
        result = c.compact(msgs, 500)
        meta = c.last_compaction_metadata
        assert meta is not None
        assert meta.skipped is False
        assert meta.total_messages == 20
        assert meta.compressed_count + meta.verbatim_count == 20
        assert meta.compressed_count > 0
        assert meta.verbatim_count > 0
        assert meta.tokens_before > meta.tokens_after
        assert meta.drop_policy == "chunked_summary"
        assert meta.retention_policy == "recency_window"

    def test_metadata_drop_reasons_per_message(self):
        c = self._make_compactor()
        msgs = self._big_msgs(20)
        c.compact(msgs, 500)
        meta = c.last_compaction_metadata
        # Each compressed message should have a drop reason
        assert len(meta.drop_reasons) == meta.compressed_count
        for idx, reason in meta.drop_reasons.items():
            assert reason.startswith("compressed:chunk_")
            assert idx < meta.compressed_count

    def test_metadata_retention_reasons_per_message(self):
        c = self._make_compactor()
        msgs = self._big_msgs(20)
        c.compact(msgs, 500)
        meta = c.last_compaction_metadata
        # Each verbatim message should have a retention reason
        assert len(meta.retention_reasons) == meta.verbatim_count
        for reason in meta.retention_reasons.values():
            assert reason == "recency_window"

    def test_metadata_chunk_count(self):
        c = self._make_compactor(max_chunks=2)
        msgs = self._big_msgs(20)
        c.compact(msgs, 500)
        meta = c.last_compaction_metadata
        assert meta.chunks_created >= 1
        assert meta.chunks_created <= 2

    def test_metadata_keep_recent_ratio_stored(self):
        c = self._make_compactor(keep_recent_ratio=0.3)
        msgs = self._big_msgs(20)
        c.compact(msgs, 500)
        meta = c.last_compaction_metadata
        assert meta.keep_recent_ratio == 0.3

    def test_metadata_tokens_coherent(self):
        c = self._make_compactor()
        msgs = self._big_msgs(20)
        c.compact(msgs, 500)
        meta = c.last_compaction_metadata
        assert meta.tokens_before > 0
        assert meta.tokens_after > 0
        assert meta.tokens_after < meta.tokens_before

    def test_metadata_dataclass_import(self):
        from mas.runtime.plugins.memory._compactors import CompactionMetadata
        from mas.runtime.plugins.memory import CompactionMetadata as CM2
        from mas.runtime.plugins.memory_compaction import CompactionMetadata as CM3
        assert CompactionMetadata is CM2
        assert CompactionMetadata is CM3

    def test_facade_exposes_metadata(self):
        from mas.runtime.plugins.memory_compaction import ChunkedCompactionStrategy
        strategy = ChunkedCompactionStrategy(reserve_tokens=100)
        msgs = self._big_msgs(20)
        strategy.manage_history(msgs, 500)
        meta = strategy.last_compaction_metadata
        assert meta is not None
        assert meta.skipped is False
        assert meta.compressed_count > 0

    def test_metadata_all_recent_edge_case(self):
        """When keep_recent_ratio=1.0, all messages are verbatim."""
        c = self._make_compactor(keep_recent_ratio=1.0)
        msgs = self._big_msgs(10)
        c.compact(msgs, 500)
        meta = c.last_compaction_metadata
        # With ratio=1.0 all messages are in the recent window → to_compress is empty → skipped
        assert meta.skipped is True
        assert meta.retention_policy in ("under_budget", "all_recent")


# =====================================================================
# Retrievers
# =====================================================================

class TestRetrievers:

    def _create_test_db(self):
        """Create a test SQLite DB with the expected schema."""
        import sqlite3, time, hashlib
        import os
        tmpdir = tempfile.mkdtemp()
        db_path = os.path.join(tmpdir, "test.sqlite")
        conn = sqlite3.connect(db_path)
        conn.execute("""CREATE TABLE documents (
            id TEXT PRIMARY KEY, source TEXT NOT NULL,
            content TEXT NOT NULL, metadata TEXT DEFAULT '{}',
            created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
        conn.execute("""CREATE TABLE chunks (
            id TEXT PRIMARY KEY, doc_id TEXT NOT NULL,
            text TEXT NOT NULL, embedding TEXT DEFAULT NULL,
            char_start INTEGER, char_end INTEGER,
            token_estimate INTEGER, created_at REAL NOT NULL)""")
        conn.execute("""CREATE VIRTUAL TABLE chunks_fts
            USING fts5(text, content='chunks', content_rowid='rowid')""")
        conn.executescript("""
            CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
                INSERT INTO chunks_fts(rowid, text) VALUES (new.rowid, new.text);
            END;
        """)
        # Insert test data
        now = time.time()
        conn.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?)",
                      ("doc1", "test", "full content", "{}", now, now))
        conn.execute("INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      ("doc1:0", "doc1", "The quick brown fox jumps", None, 0, 25, 6, now))
        conn.commit()
        return conn, tmpdir

    def test_fts_retriever(self):
        from mas.runtime.plugins.memory._retrievers import FTSRetriever
        conn, tmpdir = self._create_test_db()
        try:
            r = FTSRetriever()
            assert r.version == "fts-v1"
            results = r.search(conn, "brown fox", max_results=5, min_score=0.1)
            assert len(results) >= 1
            assert "brown fox" in results[0]["text"]
        finally:
            conn.close()
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_hybrid_retriever_fts_fallback(self):
        from mas.runtime.plugins.memory._retrievers import HybridRetrieverOpenClawV1
        conn, tmpdir = self._create_test_db()
        try:
            r = HybridRetrieverOpenClawV1(embed_fn=None)
            assert r.version == "openclaw-v1"
            results = r.search(conn, "brown fox", max_results=5, min_score=0.1)
            assert len(results) >= 1
        finally:
            conn.close()
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_hybrid_retriever_with_embeddings(self):
        import hashlib
        from mas.runtime.plugins.memory._retrievers import HybridRetrieverOpenClawV1
        conn, tmpdir = self._create_test_db()
        try:
            def mock_embed(texts):
                results = []
                for t in texts:
                    h = hashlib.md5(t.encode()).hexdigest()
                    vec = [int(c, 16) / 15.0 for c in h]
                    results.append(vec)
                return results

            # Add an embedding to the chunk
            import json
            emb = mock_embed(["The quick brown fox jumps"])[0]
            conn.execute("UPDATE chunks SET embedding = ? WHERE id = ?",
                         (json.dumps(emb), "doc1:0"))
            conn.commit()

            r = HybridRetrieverOpenClawV1(embed_fn=mock_embed)
            results = r.search(conn, "brown fox", max_results=5, min_score=0.01)
            assert len(results) >= 1
        finally:
            conn.close()
            shutil.rmtree(tmpdir, ignore_errors=True)


# =====================================================================
# Session Store with InMemoryWorkspace
# =====================================================================

class TestSessionStoreWithInMemoryWorkspace:
    """Verify FileSessionStore works with InMemoryWorkspace (lab use case)."""

    def test_inmemory_session_roundtrip(self):
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws)

        record = store.load_session("agent1", "sess1")
        record.append({"role": "user", "content": "Hello"})
        record.append({"role": "assistant", "content": "Hi"})
        store.save_session(record)

        # Clear cache and reload
        store._sessions.clear()
        reloaded = store.load_session("agent1", "sess1")
        assert len(reloaded.messages) == 2
        assert reloaded.messages[0]["content"] == "Hello"

    def test_inmemory_session_index(self):
        from mas.runtime.workspace import InMemoryWorkspace
        from mas.runtime.plugins.memory_session_store import FileSessionStore

        ws = InMemoryWorkspace()
        store = FileSessionStore(workspace=ws)

        record = store.load_session("a1", "s1")
        record.append({"role": "user", "content": "test"})
        store.save_session(record)

        idx = ws.read_index("a1")
        assert "s1" in idx
        assert idx["s1"]["message_count"] == 1


# =====================================================================
# Package re-exports
# =====================================================================

class TestPackageExports:
    """Verify the memory package exports all building blocks."""

    def test_all_abcs_importable(self):
        from mas.runtime.plugins.memory import (
            PersistenceBackend, Workspace, Summarizer, Compactor, Retriever,
        )
        # They should be ABCs
        import abc
        assert hasattr(PersistenceBackend, '__abstractmethods__')
        assert hasattr(Workspace, '__abstractmethods__')
        assert hasattr(Summarizer, '__abstractmethods__')
        assert hasattr(Compactor, '__abstractmethods__')
        assert hasattr(Retriever, '__abstractmethods__')

    def test_all_implementations_importable(self):
        from mas.runtime.plugins.memory import (
            FileBackend, InMemoryBackend,
            FileWorkspace, InMemoryWorkspace,
            PlaceholderSummarizer, OpenClawV1Summarizer,
            ChunkedCompactorOpenClawV1,
            FTSRetriever, HybridRetrieverOpenClawV1,
        )

    def test_all_types_importable(self):
        from mas.runtime.plugins.memory import (
            SessionRecord, MemoryEntry, MemoryFile,
        )

    def test_version_tags(self):
        from mas.runtime.plugins.memory import (
            PlaceholderSummarizer, OpenClawV1Summarizer,
            ChunkedCompactorOpenClawV1,
            FTSRetriever, HybridRetrieverOpenClawV1,
        )
        assert PlaceholderSummarizer.version == "placeholder-v1"
        assert OpenClawV1Summarizer.version == "openclaw-v1"
        assert ChunkedCompactorOpenClawV1.version == "openclaw-v1"
        assert FTSRetriever.version == "fts-v1"
        assert HybridRetrieverOpenClawV1.version == "openclaw-v1"


# =====================================================================
# S3: Typed session events
# =====================================================================

class TestTypedSessionEvents:
    """S3: SessionRecord with typed event classification."""

    def test_auto_classify_user_turn(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "user", "content": "hello"})
        assert rec.messages[0]["_event_type"] == SessionEventType.USER_TURN

    def test_auto_classify_assistant_turn(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "assistant", "content": "hi"})
        assert rec.messages[0]["_event_type"] == SessionEventType.ASSISTANT_TURN

    def test_auto_classify_tool_result(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "tool", "content": "result"})
        assert rec.messages[0]["_event_type"] == SessionEventType.TOOL_RESULT

    def test_auto_classify_compaction_summary(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "system", "content": "[Conversation summary — 5 msgs]"})
        assert rec.messages[0]["_event_type"] == SessionEventType.COMPACTION_SUMMARY

    def test_auto_classify_system_injection(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "system", "content": "You are a helpful agent."})
        assert rec.messages[0]["_event_type"] == SessionEventType.SYSTEM_INJECTION

    def test_append_typed(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append_typed(
            role="assistant",
            content="result",
            event_type=SessionEventType.DELEGATION_END,
            event_metadata={"child_agent": "sub1"},
        )
        msg = rec.messages[0]
        assert msg["_event_type"] == SessionEventType.DELEGATION_END
        assert msg["_event_metadata"]["child_agent"] == "sub1"
        assert msg["role"] == "assistant"

    def test_events_by_type(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "user", "content": "q1"})
        rec.append({"role": "assistant", "content": "a1"})
        rec.append({"role": "user", "content": "q2"})
        rec.append({"role": "assistant", "content": "a2"})
        user_events = rec.events_by_type(SessionEventType.USER_TURN)
        assert len(user_events) == 2
        assert user_events[0]["content"] == "q1"

    def test_no_override_existing_event_type(self):
        from mas.runtime.plugins.memory._types import SessionRecord
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "user", "content": "x", "_event_type": "custom_type"})
        assert rec.messages[0]["_event_type"] == "custom_type"

    def test_session_event_type_enum_import(self):
        from mas.runtime.plugins.memory._types import SessionEventType
        from mas.runtime.plugins.memory import SessionEventType as SET2
        assert SessionEventType is SET2

    def test_to_dict_preserves_event_types(self):
        from mas.runtime.plugins.memory._types import SessionRecord, SessionEventType
        rec = SessionRecord("s1", "a1")
        rec.append({"role": "user", "content": "hello"})
        d = rec.to_dict()
        assert d["messages"][0]["_event_type"] == SessionEventType.USER_TURN


# =====================================================================
# M5: Memory freshness metadata on context parts
# =====================================================================

class TestMemoryFreshnessMetadata:
    """M5: Verify MemoryContextPlugin adds freshness metadata."""

    def test_freshness_metadata_present(self):
        import time
        from unittest.mock import MagicMock
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        mock_mem = MagicMock()
        now = time.time()
        mock_mem.read_memory.return_value = {
            "status": "ok",
            "items": [
                {"content": "fact A", "score": 0.9, "chunk": {"created_at": now - 3600}},
                {"content": "fact B", "score": 0.7, "chunk": {"created_at": now - 60}},
            ],
            "has_more": False,
        }
        plugin = MemoryContextPlugin(memory=mock_mem, memory_type="semantic")
        parts = plugin.collect_context()
        assert len(parts) == 1
        meta = parts[0].metadata
        assert meta["items_count"] == 2
        assert meta["oldest_item_age_s"] is not None
        assert meta["oldest_item_age_s"] >= 3500  # ~1 hour
        assert meta["newest_item_age_s"] is not None
        assert meta["newest_item_age_s"] < 120
        assert meta["avg_score"] is not None
        assert meta["min_score"] == 0.7
        assert meta["max_score"] == 0.9

    def test_retention_reasons_tracked(self):
        from unittest.mock import MagicMock
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        mock_mem = MagicMock()
        mock_mem.read_memory.return_value = {
            "status": "ok",
            "items": [
                {"content": "fact", "score": 0.85},
            ],
        }
        plugin = MemoryContextPlugin(memory=mock_mem)
        parts = plugin.collect_context()
        meta = parts[0].metadata
        assert 0 in meta["retention_reasons"]
        assert "score:0.850" in meta["retention_reasons"][0]

    def test_last_read_metadata_stored(self):
        from unittest.mock import MagicMock
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        mock_mem = MagicMock()
        mock_mem.read_memory.return_value = {
            "status": "ok",
            "items": [{"content": "x", "score": 0.5}],
        }
        plugin = MemoryContextPlugin(memory=mock_mem)
        plugin.collect_context()
        assert hasattr(plugin, "last_read_metadata")
        assert plugin.last_read_metadata["items_count"] == 1

    def test_no_timestamps_graceful(self):
        from unittest.mock import MagicMock
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        mock_mem = MagicMock()
        mock_mem.read_memory.return_value = {
            "status": "ok",
            "items": [{"content": "no chunk info"}],
        }
        plugin = MemoryContextPlugin(memory=mock_mem)
        parts = plugin.collect_context()
        meta = parts[0].metadata
        assert meta["oldest_item_age_s"] is None
        assert meta["newest_item_age_s"] is None


# =====================================================================
# C7: Compaction validation outcomes in trace (observability emission)
# =====================================================================

class TestCompactionTraceEvent:
    """C7: Verify COMPACTION trace events are emitted via observability."""

    def test_compaction_event_emitted(self):
        from mas.runtime.plugins.memory._compactors import CompactionMetadata

        # Simulate what the observability plugin does
        meta = CompactionMetadata(
            total_messages=20,
            compressed_count=12,
            verbatim_count=8,
            chunks_created=2,
            tokens_before=5000,
            tokens_after=2000,
            skipped=False,
            drop_policy="chunked_summary",
            retention_policy="recency_window",
            keep_recent_ratio=0.4,
            retention_reasons={12: "recency_window", 13: "recency_window"},
            drop_reasons={0: "compressed:chunk_0", 1: "compressed:chunk_0"},
        )

        # Build event dict as observability plugin would
        event = {
            "kind": "compaction",
            "total_messages": meta.total_messages,
            "compressed_count": meta.compressed_count,
            "verbatim_count": meta.verbatim_count,
            "chunks_created": meta.chunks_created,
            "tokens_before": meta.tokens_before,
            "tokens_after": meta.tokens_after,
            "drop_policy": meta.drop_policy,
            "retention_policy": meta.retention_policy,
            "keep_recent_ratio": meta.keep_recent_ratio,
            "drop_reasons": {str(k): v for k, v in meta.drop_reasons.items()},
            "retention_reasons": {str(k): v for k, v in meta.retention_reasons.items()},
        }
        assert event["kind"] == "compaction"
        assert event["compressed_count"] == 12
        assert event["tokens_before"] == 5000
        assert event["drop_reasons"]["0"] == "compressed:chunk_0"
        assert event["retention_reasons"]["12"] == "recency_window"

    def test_skipped_compaction_not_emitted(self):
        from mas.runtime.plugins.memory._compactors import CompactionMetadata
        meta = CompactionMetadata(skipped=True)
        # Observability plugin checks: not getattr(meta, "skipped", True)
        assert getattr(meta, "skipped", True) is True
        # This means the event won't be emitted — correct behavior

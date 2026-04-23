"""Tests for new memory features: citations, file watcher, overflow retry, QMD, tools.

Covers:
- Citations: NoCitationsFormatter, FullCitationsFormatter, AutoCitationsFormatter, factory
- File Watcher + Sync: SyncPolicy, SyncTrigger, SyncState, FileWatcher
- Overflow + Retry: is_overflow_error, CompactionRetryPolicy
- QMD Backend: QMDRetriever (mocked subprocess)
- Memory Search Tool: MemorySearchTool, MemoryGetTool
- Integration: MemoryEnginePlugin with sync + overflow wiring
- Integration: SemanticMemoryPlugin with citations
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest


# =====================================================================
# Citations
# =====================================================================


class TestCitationFormatters:

    def test_no_citations_strips_source(self):
        from mas.runtime.plugins.memory._citations import NoCitationsFormatter
        fmt = NoCitationsFormatter()
        result = fmt.format_result({
            "text": "Hello world",
            "source": "doc.md",
            "score": 0.9,
        })
        assert "Source:" not in result
        assert "Hello world" in result

    def test_no_citations_truncates(self):
        from mas.runtime.plugins.memory._citations import NoCitationsFormatter
        fmt = NoCitationsFormatter(max_snippet_chars=5)
        result = fmt.format_result({"text": "Hello world"})
        assert result == "Hello"

    def test_full_citations_always_includes_source(self):
        from mas.runtime.plugins.memory._citations import FullCitationsFormatter
        fmt = FullCitationsFormatter()
        result = fmt.format_result({
            "text": "Hello world",
            "source": "doc.md",
            "score": 0.85,
        })
        assert "Source: doc.md" in result
        assert "0.85" in result

    def test_full_citations_with_chunk_info(self):
        from mas.runtime.plugins.memory._citations import FullCitationsFormatter
        fmt = FullCitationsFormatter()
        result = fmt.format_result({
            "text": "Hello",
            "source": "doc.md",
            "score": 0.9,
            "chunk": {"char_start": 100},
        })
        assert "doc.md#char100" in result

    def test_auto_citations_omits_low_score_single_source(self):
        from mas.runtime.plugins.memory._citations import AutoCitationsFormatter
        fmt = AutoCitationsFormatter(cite_threshold=0.5)
        result = fmt.format_result({
            "text": "Hello",
            "source": "doc.md",
            "score": 0.3,
        })
        assert "Source:" not in result

    def test_auto_citations_includes_high_score(self):
        from mas.runtime.plugins.memory._citations import AutoCitationsFormatter
        fmt = AutoCitationsFormatter(cite_threshold=0.5)
        result = fmt.format_result({
            "text": "Hello",
            "source": "doc.md",
            "score": 0.7,
        })
        assert "Source:" in result

    def test_auto_citations_forces_cite_multiple_sources(self):
        from mas.runtime.plugins.memory._citations import AutoCitationsFormatter
        fmt = AutoCitationsFormatter(cite_threshold=0.9)
        results = [
            {"text": "A", "source": "a.md", "score": 0.3},
            {"text": "B", "source": "b.md", "score": 0.3},
        ]
        formatted = fmt.format_results(results)
        assert "Source:" in formatted

    def test_factory_creates_correct_type(self):
        from mas.runtime.plugins.memory._citations import (
            AutoCitationsFormatter,
            FullCitationsFormatter,
            NoCitationsFormatter,
            create_citation_formatter,
        )
        assert isinstance(create_citation_formatter("off"), NoCitationsFormatter)
        assert isinstance(create_citation_formatter("on"), FullCitationsFormatter)
        assert isinstance(create_citation_formatter("auto"), AutoCitationsFormatter)
        assert isinstance(create_citation_formatter(), AutoCitationsFormatter)

    def test_format_results_list(self):
        from mas.runtime.plugins.memory._citations import FullCitationsFormatter
        fmt = FullCitationsFormatter()
        results = [
            {"text": "A", "source": "a.md", "score": 0.9},
            {"text": "B", "source": "b.md", "score": 0.8},
        ]
        formatted = fmt.format_results(results)
        assert "- A" in formatted
        assert "- B" in formatted
        assert formatted.count("Source:") == 2


# =====================================================================
# File Watcher + Sync
# =====================================================================


class TestSyncPolicy:

    def test_default_policy(self):
        from mas.runtime.plugins.memory._file_watcher import SyncPolicy
        p = SyncPolicy()
        assert p.on_session_start is True
        assert p.interval_s == 300
        assert p.delta_messages == 50

    def test_custom_policy(self):
        from mas.runtime.plugins.memory._file_watcher import SyncPolicy
        p = SyncPolicy(on_session_start=False, interval_s=60, delta_messages=10)
        assert p.on_session_start is False
        assert p.interval_s == 60
        assert p.delta_messages == 10


class TestSyncTrigger:

    def test_session_start_trigger(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(on_session_start=True))
        state = SyncState()
        assert trigger.should_sync(state, reason="session_start")

    def test_session_start_disabled(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(
            on_session_start=False, interval_s=0, delta_messages=999999,
        ))
        state = SyncState(last_sync_time=time.time())
        assert not trigger.should_sync(state, reason="session_start")

    def test_delta_messages_trigger(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(
            on_session_start=False, interval_s=0, delta_messages=5,
        ))
        state = SyncState()
        state.messages_since_sync = 3
        assert not trigger.should_sync(state)
        state.messages_since_sync = 5
        assert trigger.should_sync(state)

    def test_delta_bytes_trigger(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(
            on_session_start=False, interval_s=0, delta_messages=999,
            delta_bytes=100,
        ))
        state = SyncState()
        state.bytes_since_sync = 50
        assert not trigger.should_sync(state)
        state.bytes_since_sync = 100
        assert trigger.should_sync(state)

    def test_interval_trigger(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(
            on_session_start=False, interval_s=1, delta_messages=999,
        ))
        state = SyncState()
        state.last_sync_time = time.time() - 2  # 2 seconds ago
        assert trigger.should_sync(state)

    def test_post_compaction_trigger(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(
            on_session_start=False, interval_s=0, delta_messages=999,
            post_compaction_force=True,
        ))
        state = SyncState()
        assert trigger.should_sync(state, reason="post_compaction")

    def test_file_change_trigger(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(
            on_session_start=False, interval_s=0, delta_messages=999,
            on_file_change=True,
        ))
        state = SyncState()
        state.file_change_pending = True
        assert trigger.should_sync(state, reason="file_change")

    def test_mark_synced_resets_counters(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger()
        state = SyncState()
        state.messages_since_sync = 100
        state.bytes_since_sync = 50000
        state.file_change_pending = True
        trigger.mark_synced(state)
        assert state.messages_since_sync == 0
        assert state.bytes_since_sync == 0
        assert state.file_change_pending is False
        assert state.last_sync_time > 0

    def test_no_trigger_when_all_disabled(self):
        from mas.runtime.plugins.memory._file_watcher import (
            SyncPolicy, SyncState, SyncTrigger,
        )
        trigger = SyncTrigger(SyncPolicy(
            on_session_start=False, on_search=False, interval_s=0,
            delta_messages=999999, delta_bytes=999999,
            post_compaction_force=False, on_file_change=False,
        ))
        state = SyncState(last_sync_time=time.time())
        assert not trigger.should_sync(state)


class TestFileWatcher:

    def test_detects_new_file(self):
        from mas.runtime.plugins.memory._file_watcher import FileWatcher
        with tempfile.TemporaryDirectory() as tmpdir:
            watcher = FileWatcher(watch_paths=["*.md"], base_dir=tmpdir)
            assert watcher.check() == []  # nothing yet

            # Create a file
            (Path(tmpdir) / "MEMORY.md").write_text("hello")
            changed = watcher.check()
            assert "MEMORY.md" in changed

    def test_detects_modification(self):
        from mas.runtime.plugins.memory._file_watcher import FileWatcher
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "MEMORY.md"
            path.write_text("v1")
            watcher = FileWatcher(watch_paths=["*.md"], base_dir=tmpdir)
            watcher.check()  # baseline

            path.write_text("v2")
            changed = watcher.check()
            assert "MEMORY.md" in changed

    def test_no_change_detected(self):
        from mas.runtime.plugins.memory._file_watcher import FileWatcher
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "MEMORY.md").write_text("stable")
            watcher = FileWatcher(watch_paths=["*.md"], base_dir=tmpdir)
            watcher.check()  # baseline
            assert watcher.check() == []

    def test_reset_clears_hashes(self):
        from mas.runtime.plugins.memory._file_watcher import FileWatcher
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "test.md").write_text("data")
            watcher = FileWatcher(watch_paths=["*.md"], base_dir=tmpdir)
            watcher.check()  # baseline
            watcher.reset()
            changed = watcher.check()
            assert "test.md" in changed

    def test_glob_patterns(self):
        from mas.runtime.plugins.memory._file_watcher import FileWatcher
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_dir = Path(tmpdir) / "memory"
            mem_dir.mkdir()
            (mem_dir / "notes.md").write_text("note")
            (Path(tmpdir) / "other.txt").write_text("ignored")

            watcher = FileWatcher(watch_paths=["memory/*.md"], base_dir=tmpdir)
            changed = watcher.check()
            assert any("notes.md" in c for c in changed)


# =====================================================================
# Overflow + Retry
# =====================================================================


class TestOverflowDetection:

    def test_detects_overflow_errors(self):
        from mas.runtime.plugins.memory._overflow import is_overflow_error
        assert is_overflow_error(Exception("context window exceeded for model"))
        assert is_overflow_error(Exception("Error: request_too_large"))
        assert is_overflow_error(Exception("maximum context length is 128000"))
        assert is_overflow_error(Exception("context_length_exceeded"))

    def test_ignores_non_overflow_errors(self):
        from mas.runtime.plugins.memory._overflow import is_overflow_error
        assert not is_overflow_error(Exception("connection timeout"))
        assert not is_overflow_error(Exception("rate limit exceeded"))
        assert not is_overflow_error(Exception("invalid API key"))


class TestCompactionRetryPolicy:

    def test_no_retry_on_success(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy
        compact_fn = MagicMock()
        policy = CompactionRetryPolicy(compact_fn=compact_fn)

        call_count = 0
        def llm_fn(messages, **kw):
            nonlocal call_count
            call_count += 1
            return {"response": "ok"}

        result = policy.execute_with_retry(llm_fn, [{"role": "user", "content": "hi"}], 10000)
        assert result == {"response": "ok"}
        assert call_count == 1
        compact_fn.assert_not_called()

    def test_retries_on_overflow(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy

        compact_fn = MagicMock(side_effect=lambda msgs, budget: [{"role": "system", "content": "summary"}])
        policy = CompactionRetryPolicy(compact_fn=compact_fn, max_retries=2)

        call_count = 0
        def llm_fn(messages, **kw):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise Exception("context window exceeded")
            return {"response": "ok after retry"}

        messages = [{"role": "user", "content": "hi"}]
        result = policy.execute_with_retry(llm_fn, messages, 10000)
        assert result == {"response": "ok after retry"}
        assert call_count == 2
        compact_fn.assert_called_once()

    def test_raises_after_max_retries(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy

        compact_fn = MagicMock(side_effect=lambda msgs, budget: msgs)  # no-op compaction
        policy = CompactionRetryPolicy(compact_fn=compact_fn, max_retries=1)

        def llm_fn(messages, **kw):
            raise Exception("context window exceeded always")

        with pytest.raises(Exception, match="context window exceeded"):
            policy.execute_with_retry(llm_fn, [{"role": "user", "content": "hi"}], 10000)

    def test_records_overflow_events(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy

        compact_fn = MagicMock(side_effect=lambda msgs, budget: [{"role": "system", "content": "s"}])
        policy = CompactionRetryPolicy(compact_fn=compact_fn, max_retries=2)

        call_count = 0
        def llm_fn(messages, **kw):
            nonlocal call_count
            call_count += 1
            if call_count <= 1:
                raise Exception("context window exceeded")
            return {"response": "ok"}

        policy.execute_with_retry(llm_fn, [{"role": "user", "content": "hi"}], 10000)
        events = policy.events
        assert len(events) == 1
        assert events[0].retry_number == 1
        assert "context window exceeded" in events[0].error_message

    def test_restores_snapshot_on_failure(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy

        compact_fn = MagicMock(side_effect=lambda msgs, budget: [{"role": "system", "content": "x"}])
        policy = CompactionRetryPolicy(compact_fn=compact_fn, max_retries=1)

        def llm_fn(messages, **kw):
            raise Exception("context window exceeded")

        original = [{"role": "user", "content": "hello"}]
        messages = list(original)
        with pytest.raises(Exception):
            policy.execute_with_retry(llm_fn, messages, 10000)
        # Messages should be restored to original
        assert messages == original

    def test_no_compact_fn_passes_through(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy
        policy = CompactionRetryPolicy(compact_fn=None)

        def llm_fn(messages, **kw):
            return {"result": "direct"}

        result = policy.execute_with_retry(llm_fn, [], 10000)
        assert result == {"result": "direct"}

    def test_non_overflow_error_not_caught(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy
        policy = CompactionRetryPolicy(compact_fn=lambda m, b: m, max_retries=2)

        def llm_fn(messages, **kw):
            raise ValueError("totally different error")

        with pytest.raises(ValueError, match="totally different"):
            policy.execute_with_retry(llm_fn, [], 10000)

    def test_budget_reduces_on_each_retry(self):
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy

        budgets_seen = []
        def compact_fn(msgs, budget):
            budgets_seen.append(budget)
            return [{"role": "system", "content": "s"}]

        policy = CompactionRetryPolicy(
            compact_fn=compact_fn, max_retries=2,
            budget_reduction_factor=0.5, overhead_tokens=100,
        )

        call_count = 0
        def llm_fn(messages, **kw):
            nonlocal call_count
            call_count += 1
            if call_count <= 2:
                raise Exception("context window exceeded")
            return {"response": "ok"}

        policy.execute_with_retry(llm_fn, [{"role": "user", "content": "hi"}], 10000)
        assert len(budgets_seen) == 2
        # First retry: 10000 * 0.5 - 100 = 4900
        assert budgets_seen[0] == 4900
        # Second retry: 4900 * 0.5 - 100 = 2350
        assert budgets_seen[1] == 2350


# =====================================================================
# QMD Backend
# =====================================================================


class TestQMDRetriever:

    def test_not_available_without_binary(self):
        from mas.runtime.plugins.memory._qmd_backend import QMDRetriever
        retriever = QMDRetriever(qmd_path=None)
        assert not retriever.available
        assert retriever.search(None, "test") == []

    @patch("mas.runtime.plugins.memory._qmd_backend.subprocess.run")
    def test_search_with_results(self, mock_run):
        import json
        from mas.runtime.plugins.memory._qmd_backend import QMDRetriever

        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps([
                {"id": "1", "file": "doc.md", "snippet": "hello world", "score": 0.9},
                {"id": "2", "file": "other.md", "snippet": "foo bar", "score": 0.4},
            ]),
        )

        retriever = QMDRetriever(qmd_path="/usr/bin/qmd")
        results = retriever.search(None, "hello", min_score=0.3)
        assert len(results) == 2
        assert results[0]["score"] == 0.9
        assert results[0]["source"] == "doc.md"

    @patch("mas.runtime.plugins.memory._qmd_backend.subprocess.run")
    def test_search_filters_by_score(self, mock_run):
        import json
        from mas.runtime.plugins.memory._qmd_backend import QMDRetriever

        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps([
                {"id": "1", "file": "doc.md", "snippet": "hello", "score": 0.9},
                {"id": "2", "file": "doc.md", "snippet": "low", "score": 0.1},
            ]),
        )

        retriever = QMDRetriever(qmd_path="/usr/bin/qmd")
        results = retriever.search(None, "hello", min_score=0.5)
        assert len(results) == 1
        assert results[0]["id"] == "1"

    @patch("mas.runtime.plugins.memory._qmd_backend.subprocess.run")
    def test_search_handles_timeout(self, mock_run):
        import subprocess as sp
        from mas.runtime.plugins.memory._qmd_backend import QMDRetriever

        mock_run.side_effect = sp.TimeoutExpired("qmd", 4.0)
        retriever = QMDRetriever(qmd_path="/usr/bin/qmd")
        results = retriever.search(None, "hello")
        assert results == []

    @patch("mas.runtime.plugins.memory._qmd_backend.subprocess.run")
    def test_search_handles_bad_json(self, mock_run):
        from mas.runtime.plugins.memory._qmd_backend import QMDRetriever

        mock_run.return_value = MagicMock(returncode=0, stdout="not json")
        retriever = QMDRetriever(qmd_path="/usr/bin/qmd")
        results = retriever.search(None, "hello")
        assert results == []

    @patch("mas.runtime.plugins.memory._qmd_backend.subprocess.run")
    def test_truncates_snippets(self, mock_run):
        import json
        from mas.runtime.plugins.memory._qmd_backend import QMDRetriever

        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps([
                {"id": "1", "file": "doc.md", "snippet": "x" * 2000, "score": 0.9},
            ]),
        )

        retriever = QMDRetriever(qmd_path="/usr/bin/qmd", max_snippet_chars=100)
        results = retriever.search(None, "test")
        assert len(results[0]["text"]) == 100


# =====================================================================
# Memory Search Tool
# =====================================================================


class TestMemorySearchTool:

    def test_name_and_schema(self):
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        tool = MemorySearchTool()
        assert tool.get_name() == "memory_search"
        schema = tool.get_parameters_schema()
        assert "query" in schema["properties"]
        assert "query" in schema["required"]

    def test_error_without_plugin(self):
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        tool = MemorySearchTool()
        result = tool.execute(query="hello")
        assert "error" in result

    def test_error_without_query(self):
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        tool = MemorySearchTool()
        result = tool.execute()
        assert "error" in result

    def test_delegates_to_memory_plugin(self):
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        mock_plugin = MagicMock()
        mock_plugin.search.return_value = [
            {"text": "hello world", "source": "doc.md", "score": 0.9},
        ]
        tool = MemorySearchTool(memory_plugin=mock_plugin)
        result = tool.execute(query="hello")
        assert result["count"] == 1
        assert result["results"][0]["source"] == "doc.md"

    def test_with_citation_formatter(self):
        from mas.runtime.tools.memory_search_tool import MemorySearchTool
        from mas.runtime.plugins.memory._citations import FullCitationsFormatter

        mock_plugin = MagicMock()
        mock_plugin.search.return_value = [
            {"text": "hello", "source": "doc.md", "score": 0.9},
        ]
        fmt = FullCitationsFormatter()
        tool = MemorySearchTool(memory_plugin=mock_plugin, citation_formatter=fmt)
        result = tool.execute(query="hello")
        assert "formatted" in result
        assert "Source:" in result["formatted"]


class TestMemoryGetTool:

    def test_name_and_schema(self):
        from mas.runtime.tools.memory_search_tool import MemoryGetTool
        tool = MemoryGetTool()
        assert tool.get_name() == "memory_get"
        schema = tool.get_parameters_schema()
        assert "key" in schema["properties"]

    def test_error_without_plugin(self):
        from mas.runtime.tools.memory_search_tool import MemoryGetTool
        tool = MemoryGetTool()
        result = tool.execute(key="something")
        assert "error" in result

    def test_delegates_to_read_memory(self):
        from mas.runtime.tools.memory_search_tool import MemoryGetTool
        mock_plugin = MagicMock()
        mock_plugin.read_memory.return_value = {
            "items": [{"content": "document content"}],
        }
        tool = MemoryGetTool(memory_plugin=mock_plugin)
        result = tool.execute(key="doc1")
        assert result["content"] == "document content"


# =====================================================================
# Integration: MemoryEnginePlugin with sync + overflow
# =====================================================================


class TestMemoryEngineSyncIntegration:

    def test_engine_has_sync_trigger(self):
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.plugins.memory._file_watcher import SyncPolicy
        engine = MemoryEnginePlugin(sync_policy=SyncPolicy(interval_s=120))
        assert engine.sync_trigger.policy.interval_s == 120

    def test_engine_has_file_watcher(self):
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.plugins.memory._file_watcher import FileWatcher
        watcher = FileWatcher(base_dir="/tmp")
        engine = MemoryEnginePlugin(file_watcher=watcher)
        assert engine.file_watcher is watcher

    def test_engine_has_overflow_retry(self):
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.plugins.memory._overflow import CompactionRetryPolicy
        retry = CompactionRetryPolicy(compact_fn=lambda m, b: m)
        engine = MemoryEnginePlugin(overflow_retry=retry)
        assert engine.overflow_retry is retry

    def test_sync_tracks_messages(self):
        from mas.runtime.plugins.memory_engine import MemoryEnginePlugin
        from mas.runtime.plugins.memory._types import SessionRecord

        # Setup a mock session store
        store = MagicMock()
        record = SessionRecord("s1", "a1")
        store._sessions = {"a1:s1": record}

        engine = MemoryEnginePlugin(session_store=store)
        engine.agent_id = "a1"

        # Simulate post_llm_call
        engine.on_post_llm_call(
            data={"response": "hello world"},
            session_id="s1"
        )

        assert engine.sync_state.messages_since_sync == 1
        assert engine.sync_state.bytes_since_sync == len("hello world")


# =====================================================================
# Integration: SemanticMemoryPlugin with citations
# =====================================================================


class TestSemanticMemoryCitations:

    def test_default_citations_mode(self):
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        from mas.runtime.plugins.memory._citations import AutoCitationsFormatter
        plugin = SemanticMemoryPlugin(db_path=":memory:")
        assert isinstance(plugin._citation_formatter, AutoCitationsFormatter)

    def test_explicit_citations_off(self):
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        from mas.runtime.plugins.memory._citations import NoCitationsFormatter
        plugin = SemanticMemoryPlugin(db_path=":memory:", citations_mode="off")
        assert isinstance(plugin._citation_formatter, NoCitationsFormatter)

    def test_explicit_citations_on(self):
        from mas.runtime.plugins.memory_semantic import SemanticMemoryPlugin
        from mas.runtime.plugins.memory._citations import FullCitationsFormatter
        plugin = SemanticMemoryPlugin(db_path=":memory:", citations_mode="on")
        assert isinstance(plugin._citation_formatter, FullCitationsFormatter)


# =====================================================================
# Package exports
# =====================================================================


class TestPackageExports:

    def test_new_exports_available(self):
        from mas.runtime.plugins.memory import (
            # Citations
            CitationFormatter,
            NoCitationsFormatter,
            FullCitationsFormatter,
            AutoCitationsFormatter,
            create_citation_formatter,
            # File Watcher
            SyncPolicy,
            SyncState,
            SyncTrigger,
            FileWatcher,
            # Overflow
            CompactionRetryPolicy,
            OverflowEvent,
            is_overflow_error,
            # QMD
            QMDRetriever,
            # Constants
            DEFAULT_CITATIONS_MODE,
            DEFAULT_MAX_SNIPPET_CHARS,
            DEFAULT_DEBOUNCE_MS,
            DEFAULT_SYNC_INTERVAL_S,
            DEFAULT_DELTA_MESSAGES,
            DEFAULT_DELTA_BYTES,
            DEFAULT_POST_COMPACTION_FORCE,
            SUMMARIZATION_OVERHEAD_TOKENS,
            DEFAULT_MAX_RETRIES,
            DEFAULT_AGGREGATE_TIMEOUT_S,
            DEFAULT_QMD_SEARCH_MODE,
            DEFAULT_QMD_MAX_SNIPPET_CHARS,
            DEFAULT_QMD_TIMEOUT_S,
        )
        # Just verify they import without error
        assert CitationFormatter is not None
        assert QMDRetriever is not None
        assert SyncPolicy is not None
        assert CompactionRetryPolicy is not None

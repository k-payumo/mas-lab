"""Tests for context management, checkpointing, and skill catalog plugins.

Covers:
- C3: PreCompactionFlushPlugin (pre-compaction memory flush)
- C4: CacheAwarePruner (Anthropic prompt-cache–aware eviction)
- SK1: SkillEligibilityChecker (YAML frontmatter prerequisite validation)
- T1: ToolRAGPlugin (embedding-based tool selection)
- D1: SnapshotStorePlugin (per-tool-call state serialization)
- D4: NegativeConstraintPlugin (failure-derived prompt constraints)
"""

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# C3: PreCompactionFlushPlugin
# ---------------------------------------------------------------------------

from mas.runtime.plugins.pre_compaction_flush import (
    PreCompactionFlushPlugin,
    default_fact_extractor,
)


class TestDefaultFactExtractor:
    """Test the heuristic fact extractor."""

    def test_extracts_decisions(self):
        messages = [
            {"role": "assistant", "content": "We decided to use PostgreSQL for the main database."}
        ]
        facts = default_fact_extractor(messages)
        assert any("PostgreSQL" in f for f in facts)

    def test_extracts_constraints(self):
        messages = [
            {"role": "user", "content": "Constraint: the API must respond within 200ms at p99."}
        ]
        facts = default_fact_extractor(messages)
        assert any("200ms" in f for f in facts)

    def test_extracts_todos(self):
        messages = [
            {"role": "assistant", "content": "TODO: migrate the legacy users table before next sprint."}
        ]
        facts = default_fact_extractor(messages)
        assert any("migrate" in f for f in facts)

    def test_extracts_uuids(self):
        messages = [
            {"role": "assistant", "content": "Service ID: a1b2c3d4-e5f6-7890-abcd-ef1234567890"}
        ]
        facts = default_fact_extractor(messages)
        assert any("a1b2c3d4" in f for f in facts)

    def test_deduplicates(self):
        messages = [
            {"role": "user", "content": "We decided to use Redis for caching purposes."},
            {"role": "assistant", "content": "We decided to use Redis for caching purposes."},
        ]
        facts = default_fact_extractor(messages)
        redis_facts = [f for f in facts if "Redis" in f]
        assert len(redis_facts) == 1

    def test_skips_short_matches(self):
        messages = [{"role": "user", "content": "must: ok"}]
        facts = default_fact_extractor(messages)
        # "ok" is < 10 chars — should be skipped
        assert all(len(f) >= 10 for f in facts)

    def test_empty_messages(self):
        assert default_fact_extractor([]) == []

    def test_non_string_content(self):
        messages = [{"role": "user", "content": 42}]
        assert default_fact_extractor(messages) == []


class TestPreCompactionFlushPlugin:
    """Test the pre-compaction flush plugin."""

    def _make_workspace(self):
        """Create a mock workspace with an in-memory backend."""
        workspace = MagicMock()
        workspace.backend = MagicMock()
        workspace.backend.read = MagicMock(return_value=None)
        workspace.backend.write = MagicMock()
        return workspace

    def test_flush_writes_to_memory_file(self):
        ws = self._make_workspace()
        plugin = PreCompactionFlushPlugin(workspace=ws)

        messages = [
            {"role": "assistant", "content": "We decided to containerize all microservices for consistency."},
        ]
        facts = plugin.flush_facts(messages, agent_id="agent-1")

        assert len(facts) > 0
        ws.backend.write.assert_called_once()
        key, content = ws.backend.write.call_args[0]
        assert "agent-1" in key
        assert "MEMORY.md" in key
        assert "containerize" in content

    def test_deduplication_against_existing(self):
        ws = self._make_workspace()
        # Existing MEMORY.md already has this fact (with trailing period from regex)
        ws.backend.read.return_value = "- containerize all microservices for consistency."
        plugin = PreCompactionFlushPlugin(workspace=ws)

        messages = [
            {"role": "assistant", "content": "We decided to containerize all microservices for consistency."},
        ]
        facts = plugin.flush_facts(messages, agent_id="agent-1")
        # The fact about containerization is already in MEMORY.md — should be deduped
        assert not any("containerize all microservices for consistency." == f for f in facts)

    def test_no_workspace_log_only(self):
        plugin = PreCompactionFlushPlugin(workspace=None)
        messages = [
            {"role": "assistant", "content": "We decided to use a message queue for async processing now."},
        ]
        # Should not raise — logs instead of writing
        facts = plugin.flush_facts(messages, agent_id="test")
        assert len(facts) > 0

    def test_max_facts_limit(self):
        plugin = PreCompactionFlushPlugin(workspace=None, max_facts_per_flush=2)
        messages = [
            {"role": "assistant", "content": "TODO: fix the login endpoint performance issue today."},
            {"role": "assistant", "content": "TODO: update the API documentation for v2 release soon."},
            {"role": "assistant", "content": "TODO: migrate database schema to support multi-tenancy."},
        ]
        facts = plugin.flush_facts(messages, agent_id="test")
        assert len(facts) <= 2

    def test_stats_tracking(self):
        plugin = PreCompactionFlushPlugin(workspace=None)
        assert plugin.stats["total_flushes"] == 0

        messages = [{"role": "assistant", "content": "We decided to use gRPC for inter-service communication."}]
        plugin.flush_facts(messages)
        assert plugin.stats["total_flushes"] == 1
        assert plugin.stats["total_facts_extracted"] > 0

    def test_hook_integration(self):
        ws = self._make_workspace()
        plugin = PreCompactionFlushPlugin(workspace=ws)
        plugin.agent_id = "hook-agent"

        data = {"messages": [
            {"role": "assistant", "content": "Constraint: all endpoints must use TLS 1.3 for encryption."},
        ]}
        result = plugin.on_pre_compaction(data, agent_id="hook-agent")
        assert result is data  # passthrough
        ws.backend.write.assert_called_once()

    def test_hook_non_dict_passthrough(self):
        plugin = PreCompactionFlushPlugin()
        assert plugin.on_pre_compaction("not a dict") == "not a dict"

    def test_custom_extractor(self):
        custom = lambda msgs: ["custom-fact-extracted-from-content"]
        plugin = PreCompactionFlushPlugin(workspace=None, fact_extractor=custom)
        facts = plugin.flush_facts([{"role": "user", "content": "anything"}])
        assert facts == ["custom-fact-extracted-from-content"]

    def test_empty_messages_no_write(self):
        ws = self._make_workspace()
        plugin = PreCompactionFlushPlugin(workspace=ws)
        facts = plugin.flush_facts([])
        assert facts == []
        ws.backend.write.assert_not_called()


# ---------------------------------------------------------------------------
# C4: CacheAwarePruner
# ---------------------------------------------------------------------------

from mas.runtime.plugins.cache_aware_pruner import CacheAwarePruner
from mas.runtime.contracts.context_contract import ContextPart, ContextPlacement


class TestCacheAwarePruner:
    """Test the cache-aware context eviction strategy."""

    def _make_part(self, section: str, tokens: int, priority: int, pinned: bool = False) -> ContextPart:
        return ContextPart(
            content=f"Content for {section}",
            placement=ContextPlacement.SYSTEM_BODY,
            priority=priority,
            source="test",
            section_id=section,
            token_estimate=tokens,
            pinned=pinned,
        )

    def test_under_budget_passthrough(self):
        pruner = CacheAwarePruner(cache_prefix_tokens=2000)
        parts = [self._make_part("a", 100, 50), self._make_part("b", 100, 60)]
        result = pruner.filter(parts, budget_tokens=1000)
        assert len(result) == 2

    def test_cache_not_active_fallback_to_max_token(self):
        pruner = CacheAwarePruner(cache_prefix_tokens=2000)
        # No record_call → cache is not active
        assert not pruner.cache_active

        parts = [
            self._make_part("a", 500, 10),  # low priority number → evicted first
            self._make_part("b", 500, 90),  # high priority number → kept first
        ]
        result = pruner.filter(parts, budget_tokens=600)
        # MaxTokenStrategy keeps higher priority numbers first
        assert len(result) == 1
        assert result[0].section_id == "b"

    def test_cache_active_protects_cached_segments(self):
        pruner = CacheAwarePruner(cache_prefix_tokens=600, cache_bonus=100)
        pruner.record_call()  # Activate cache
        assert pruner.cache_active

        # Part 'cached' is within cache window (500 < 600), bonus protects it
        # Part 'uncached' is outside cache window, no bonus
        # Without cache: 'uncached' (priority 90) kept, 'cached' (priority 10) evicted
        # With cache: 'cached' gets +100 bonus → effective 110, now kept over 'uncached' (90)
        parts = [
            self._make_part("cached", 500, 10),   # Low priority but within cache window
            self._make_part("uncached", 500, 90),  # High priority but outside cache
        ]
        result = pruner.filter(parts, budget_tokens=600)
        assert len(result) == 1
        # 'cached' survives because cache bonus raises its effective priority
        assert result[0].section_id == "cached"

    def test_cache_ttl_expiry(self):
        pruner = CacheAwarePruner(cache_prefix_tokens=600, cache_ttl_seconds=0.1)
        pruner.record_call()
        assert pruner.cache_active
        time.sleep(0.15)
        assert not pruner.cache_active

    def test_pinned_parts_always_kept(self):
        pruner = CacheAwarePruner(cache_prefix_tokens=100)
        pruner.record_call()

        parts = [
            self._make_part("pinned", 500, 50, pinned=True),
            self._make_part("normal", 500, 60),
        ]
        result = pruner.filter(parts, budget_tokens=600)
        pinned_ids = [p.section_id for p in result if p.pinned]
        assert "pinned" in pinned_ids

    def test_priorities_restored_after_filter(self):
        pruner = CacheAwarePruner(cache_prefix_tokens=1000, cache_bonus=100)
        pruner.record_call()

        part_a = self._make_part("a", 300, 50)
        part_b = self._make_part("b", 300, 70)
        original_a_priority = part_a.priority
        original_b_priority = part_b.priority

        pruner.filter([part_a, part_b], budget_tokens=2000)

        # Priorities should be restored
        assert part_a.priority == original_a_priority
        assert part_b.priority == original_b_priority

    def test_stats(self):
        pruner = CacheAwarePruner(cache_prefix_tokens=4096, cache_ttl_seconds=300)
        stats = pruner.stats
        assert stats["cache_prefix_tokens"] == 4096
        assert stats["cache_ttl_seconds"] == 300.0
        assert stats["cache_active"] is False

    def test_record_call_updates_time(self):
        pruner = CacheAwarePruner()
        assert pruner._last_call_time == 0.0
        pruner.record_call()
        assert pruner._last_call_time > 0

    def test_empty_parts(self):
        pruner = CacheAwarePruner()
        pruner.record_call()
        result = pruner.filter([], budget_tokens=1000)
        assert result == []


# ---------------------------------------------------------------------------
# SK1: SkillEligibilityChecker
# ---------------------------------------------------------------------------

from mas.runtime.plugins.skill_eligibility import (
    EligibilityResult,
    SkillEligibilityChecker,
    parse_frontmatter,
)


class TestParseFrontmatter:
    """Test YAML frontmatter parsing."""

    def test_no_frontmatter(self):
        assert parse_frontmatter("# Just a heading") is None

    def test_empty_frontmatter(self):
        assert parse_frontmatter("---\n---\n# Heading") is None

    def test_simple_frontmatter(self):
        content = "---\nname: test-skill\nversion: 2\n---\n# Body"
        fm = parse_frontmatter(content)
        assert fm is not None
        assert fm["name"] == "test-skill"
        assert fm["version"] == 2

    def test_inline_list(self):
        content = "---\nrequires:\n  binaries: [kubectl, helm]\n---\n# Body"
        fm = parse_frontmatter(content)
        assert fm is not None
        # Either nested or flattened depending on parser
        requires = fm.get("requires", fm)
        if isinstance(requires, dict):
            assert "binaries" in requires
            assert "kubectl" in requires["binaries"]
        else:
            # Mini parser may put binaries at top level
            assert "binaries" in fm

    def test_boolean_values(self):
        content = "---\nenabled: true\ndisabled: false\n---\n# Body"
        fm = parse_frontmatter(content)
        assert fm is not None
        assert fm["enabled"] is True
        assert fm["disabled"] is False


class TestSkillEligibilityChecker:
    """Test skill eligibility checking."""

    def test_no_requirements_passes(self):
        checker = SkillEligibilityChecker()
        result = checker.check_content("test-skill", "# Just markdown, no frontmatter")
        assert result.passed

    def test_empty_requires_passes(self):
        checker = SkillEligibilityChecker()
        result = checker.check("test-skill", {})
        assert result.passed

    def test_binary_check_present(self):
        checker = SkillEligibilityChecker(
            binary_checker=lambda name: name == "python3"
        )
        result = checker.check("test-skill", {"binaries": ["python3"]})
        assert result.passed
        assert result.missing_binaries == []

    def test_binary_check_missing(self):
        checker = SkillEligibilityChecker(
            binary_checker=lambda name: False
        )
        result = checker.check("test-skill", {"binaries": ["kubectl", "helm"]})
        assert not result.passed
        assert "kubectl" in result.missing_binaries
        assert "helm" in result.missing_binaries

    def test_env_check_present(self):
        checker = SkillEligibilityChecker(
            env_checker=lambda name: name == "HOME"
        )
        result = checker.check("test-skill", {"env": ["HOME"]})
        assert result.passed

    def test_env_check_missing(self):
        checker = SkillEligibilityChecker(
            env_checker=lambda name: False
        )
        result = checker.check("test-skill", {"env": ["MISSING_VAR"]})
        assert not result.passed
        assert "MISSING_VAR" in result.missing_env

    def test_config_match(self):
        checker = SkillEligibilityChecker(
            runtime_config={"model_supports_tools": True, "max_tokens": 4096}
        )
        result = checker.check("test-skill", {"config": {"model_supports_tools": True}})
        assert result.passed

    def test_config_mismatch(self):
        checker = SkillEligibilityChecker(
            runtime_config={"model_supports_tools": False}
        )
        result = checker.check("test-skill", {"config": {"model_supports_tools": True}})
        assert not result.passed
        assert "model_supports_tools" in result.config_mismatches

    def test_config_missing_key(self):
        checker = SkillEligibilityChecker(runtime_config={})
        result = checker.check("test-skill", {"config": {"some_key": "required_value"}})
        assert not result.passed

    def test_multiple_failures(self):
        checker = SkillEligibilityChecker(
            binary_checker=lambda name: False,
            env_checker=lambda name: False,
            runtime_config={},
        )
        result = checker.check("test-skill", {
            "binaries": ["missing-bin"],
            "env": ["MISSING_ENV"],
            "config": {"key": "val"},
        })
        assert not result.passed
        assert len(result.reasons) == 3

    def test_reasons_formatting(self):
        result = EligibilityResult(
            skill_name="test",
            passed=False,
            missing_binaries=["kubectl"],
            missing_env=["KUBECONFIG"],
            config_mismatches={"x": {"expected": True, "actual": None}},
        )
        reasons = result.reasons
        assert len(reasons) == 3
        assert "kubectl" in reasons[0]
        assert "KUBECONFIG" in reasons[1]
        assert "expected" in reasons[2]

    def test_check_content_with_frontmatter(self):
        checker = SkillEligibilityChecker(
            binary_checker=lambda name: name == "python3"
        )
        content = "---\nname: my-skill\nrequires:\n  binaries: [python3]\n---\n# Skill body"
        result = checker.check_content("my-skill", content)
        assert result.passed

    def test_check_file_nonexistent(self, tmp_path):
        checker = SkillEligibilityChecker()
        result = checker.check_file(tmp_path / "nonexistent.md")
        # Fail-open: missing file passes
        assert result.passed

    def test_check_file_real(self, tmp_path):
        skill_file = tmp_path / "SKILL.md"
        skill_file.write_text("---\nname: test\nrequires:\n  binaries: [nonexistent_binary_xyz]\n---\n# Body")
        checker = SkillEligibilityChecker(
            binary_checker=lambda name: False
        )
        result = checker.check_file(skill_file)
        assert not result.passed

    def test_filter_skills(self):
        checker = SkillEligibilityChecker(
            binary_checker=lambda name: name == "python3"
        )
        docs = {
            "eligible": "---\nname: eligible\nrequires:\n  binaries: [python3]\n---\n# OK",
            "ineligible": "---\nname: bad\nrequires:\n  binaries: [nonexistent_xyz]\n---\n# NO",
            "no_reqs": "# Just markdown",
        }
        filtered = checker.filter_skills(docs)
        assert "eligible" in filtered
        assert "no_reqs" in filtered
        assert "ineligible" not in filtered


# ---------------------------------------------------------------------------
# T1: ToolRAGPlugin
# ---------------------------------------------------------------------------

from mas.runtime.plugins.tool_rag import ToolRAGPlugin, _cosine_similarity, _keyword_embed


class TestCosineAndKeywordEmbed:
    """Test vector utilities."""

    def test_cosine_identical(self):
        v = [1.0, 2.0, 3.0]
        assert abs(_cosine_similarity(v, v) - 1.0) < 1e-6

    def test_cosine_orthogonal(self):
        assert abs(_cosine_similarity([1, 0], [0, 1])) < 1e-6

    def test_cosine_zero_vector(self):
        assert _cosine_similarity([0, 0], [1, 1]) == 0.0

    def test_keyword_embed_produces_vectors(self):
        texts = ["hello world", "world peace"]
        embeddings = _keyword_embed(texts)
        assert len(embeddings) == 2
        assert len(embeddings[0]) == len(embeddings[1])

    def test_keyword_embed_similar_texts(self):
        texts = ["search database query", "database search results", "weather forecast today"]
        embs = _keyword_embed(texts)
        sim_01 = _cosine_similarity(embs[0], embs[1])
        sim_02 = _cosine_similarity(embs[0], embs[2])
        # Texts 0 and 1 share more words, should be more similar
        assert sim_01 > sim_02

    def test_keyword_embed_empty(self):
        embs = _keyword_embed(["", ""])
        assert len(embs) == 2


class TestToolRAGPlugin:
    """Test embedding-based tool selection."""

    def _make_tools(self) -> List[Dict[str, Any]]:
        return [
            {"name": "calculator", "description": "Perform arithmetic calculations with numbers", "parameters": {"properties": {"expression": {}}}},
            {"name": "web_search", "description": "Search the web for information and news", "parameters": {"properties": {"query": {}}}},
            {"name": "file_read", "description": "Read a file from the filesystem", "parameters": {"properties": {"path": {}}}},
            {"name": "database_query", "description": "Execute SQL query against the database", "parameters": {"properties": {"sql": {}}}},
            {"name": "send_email", "description": "Send an email message to a recipient", "parameters": {"properties": {"to": {}, "body": {}}}},
            {"name": "create_chart", "description": "Create a data visualization chart or graph", "parameters": {"properties": {"data": {}}}},
            {"name": "translate", "description": "Translate text between languages", "parameters": {"properties": {"text": {}, "target_lang": {}}}},
            {"name": "summarize", "description": "Summarize a long text document concisely", "parameters": {"properties": {"text": {}}}},
            {"name": "code_execute", "description": "Execute Python code in a sandbox environment", "parameters": {"properties": {"code": {}}}},
            {"name": "image_gen", "description": "Generate an image from a text description", "parameters": {"properties": {"prompt": {}}}},
            {"name": "weather", "description": "Get current weather forecast for a location", "parameters": {"properties": {"location": {}}}},
            {"name": "calendar", "description": "Manage calendar events and schedules", "parameters": {"properties": {"action": {}}}},
            {"name": "notes", "description": "Create and manage personal notes and memos", "parameters": {"properties": {"content": {}}}},
        ]

    def test_below_threshold_passthrough(self):
        plugin = ToolRAGPlugin(enabled_threshold=20)
        tools = self._make_tools()[:5]
        result = plugin.select_tools("calculate something", tools)
        assert len(result) == 5  # All passed through

    def test_above_threshold_filters(self):
        plugin = ToolRAGPlugin(top_k=3, enabled_threshold=5)
        tools = self._make_tools()
        result = plugin.select_tools("calculate arithmetic numbers", tools)
        assert len(result) <= 3 + len(plugin.always_include)
        assert len(result) < len(tools)

    def test_always_include(self):
        plugin = ToolRAGPlugin(top_k=2, enabled_threshold=5, always_include={"calculator"})
        tools = self._make_tools()
        result = plugin.select_tools("send an email to someone", tools)
        names = [t["name"] for t in result]
        assert "calculator" in names

    def test_stats_tracking(self):
        plugin = ToolRAGPlugin(top_k=3, enabled_threshold=5)
        tools = self._make_tools()
        plugin.select_tools("query the database", tools)
        assert plugin.stats["total_selections"] == 1
        assert plugin.stats["total_filtered"] > 0

    def test_on_pre_llm_call_hook(self):
        plugin = ToolRAGPlugin(top_k=3, enabled_threshold=5)
        tools = self._make_tools()
        data = {
            "messages": [{"role": "user", "content": "calculate 2+2 for me"}],
            "tools": tools,
        }
        result = plugin.on_pre_llm_call(data)
        assert len(result["tools"]) <= 3

    def test_on_pre_llm_call_no_tools(self):
        plugin = ToolRAGPlugin()
        data = {"messages": [{"role": "user", "content": "hello"}]}
        result = plugin.on_pre_llm_call(data)
        assert "tools" not in result or not result.get("tools")

    def test_on_pre_llm_call_non_dict(self):
        plugin = ToolRAGPlugin()
        assert plugin.on_pre_llm_call("not a dict") == "not a dict"

    def test_custom_embed_fn(self):
        call_count = [0]
        def mock_embed(texts):
            call_count[0] += 1
            return [[1.0] * 10 for _ in texts]

        plugin = ToolRAGPlugin(embed_fn=mock_embed, top_k=2, enabled_threshold=5)
        tools = self._make_tools()
        plugin.select_tools("test query", tools)
        assert call_count[0] > 0

    def test_caching_embeddings(self):
        embed_calls = [0]
        def counting_embed(texts):
            embed_calls[0] += len(texts)
            return [[1.0] * 10 for _ in texts]

        plugin = ToolRAGPlugin(embed_fn=counting_embed, top_k=3, enabled_threshold=5)
        tools = self._make_tools()

        plugin.select_tools("first query", tools)
        first_count = embed_calls[0]

        plugin.select_tools("second query", tools)
        # Second call should only embed the query, not re-embed tools
        assert embed_calls[0] < first_count * 2


# ---------------------------------------------------------------------------
# D1: SnapshotStorePlugin
# ---------------------------------------------------------------------------

from mas.runtime.plugins.snapshot_store import (
    FileSnapshotBackend,
    InMemorySnapshotBackend,
    Snapshot,
    SnapshotStorePlugin,
)


class TestSnapshot:
    """Test the Snapshot dataclass."""

    def test_to_dict(self):
        snap = Snapshot(
            run_id="run-1",
            step_index=0,
            tool_name="calculator",
            boundary="pre",
            tool_arguments={"x": 1},
        )
        d = snap.to_dict()
        assert d["run_id"] == "run-1"
        assert d["boundary"] == "pre"
        assert d["tool_arguments"] == {"x": 1}

    def test_defaults(self):
        snap = Snapshot(run_id="r", step_index=0, tool_name="t", boundary="pre")
        assert snap.agent_state is None
        assert snap.tool_result is None
        assert snap.timestamp > 0


class TestInMemorySnapshotBackend:
    """Test the in-memory snapshot backend."""

    def test_save_and_list(self):
        backend = InMemorySnapshotBackend()
        snap = Snapshot(run_id="run-1", step_index=0, tool_name="calc", boundary="pre")
        backend.save(snap)

        listed = backend.list_snapshots("run-1")
        assert len(listed) == 1
        assert listed[0].tool_name == "calc"

    def test_list_filters_by_run_id(self):
        backend = InMemorySnapshotBackend()
        backend.save(Snapshot(run_id="run-1", step_index=0, tool_name="a", boundary="pre"))
        backend.save(Snapshot(run_id="run-2", step_index=0, tool_name="b", boundary="pre"))

        assert len(backend.list_snapshots("run-1")) == 1
        assert len(backend.list_snapshots("run-2")) == 1

    def test_get_snapshot(self):
        backend = InMemorySnapshotBackend()
        backend.save(Snapshot(run_id="r", step_index=1, tool_name="web", boundary="post"))

        snap = backend.get_snapshot("r", 1, "web", "post")
        assert snap is not None
        assert snap.boundary == "post"

        assert backend.get_snapshot("r", 1, "web", "pre") is None

    def test_clear_all(self):
        backend = InMemorySnapshotBackend()
        backend.save(Snapshot(run_id="r1", step_index=0, tool_name="a", boundary="pre"))
        backend.save(Snapshot(run_id="r2", step_index=0, tool_name="b", boundary="pre"))

        count = backend.clear()
        assert count == 2
        assert len(backend.list_snapshots("r1")) == 0

    def test_clear_by_run_id(self):
        backend = InMemorySnapshotBackend()
        backend.save(Snapshot(run_id="r1", step_index=0, tool_name="a", boundary="pre"))
        backend.save(Snapshot(run_id="r2", step_index=0, tool_name="b", boundary="pre"))

        count = backend.clear("r1")
        assert count == 1
        assert len(backend.list_snapshots("r1")) == 0
        assert len(backend.list_snapshots("r2")) == 1


class TestFileSnapshotBackend:
    """Test the file-based snapshot backend."""

    def test_save_and_list(self, tmp_path):
        backend = FileSnapshotBackend(snapshot_dir=str(tmp_path))
        snap = Snapshot(run_id="run-1", step_index=0, tool_name="calc", boundary="pre")
        backend.save(snap)

        files = list(tmp_path.glob("*.json"))
        assert len(files) == 1

        listed = backend.list_snapshots("run-1")
        assert len(listed) == 1

    def test_get_snapshot(self, tmp_path):
        backend = FileSnapshotBackend(snapshot_dir=str(tmp_path))
        backend.save(Snapshot(run_id="run-1", step_index=2, tool_name="search", boundary="post"))

        snap = backend.get_snapshot("run-1", 2, "search", "post")
        assert snap is not None
        assert snap.tool_name == "search"

    def test_clear(self, tmp_path):
        backend = FileSnapshotBackend(snapshot_dir=str(tmp_path))
        backend.save(Snapshot(run_id="r1", step_index=0, tool_name="a", boundary="pre"))
        count = backend.clear("r1")
        assert count == 1
        assert list(tmp_path.glob("*.json")) == []


class TestSnapshotStorePlugin:
    """Test the snapshot store plugin."""

    def _make_state(self, run_id="run-1", step_index=0):
        state = MagicMock()
        state.run_id = run_id
        state.step_index = step_index
        state.execution_session = None
        return state

    def test_pre_tool_call_captures(self):
        backend = InMemorySnapshotBackend()
        plugin = SnapshotStorePlugin(backend=backend)

        state = self._make_state()
        data = {"tool_name": "calculator", "arguments": {"x": 42}}
        plugin.on_pre_tool_call(data, state=state)

        assert plugin.snapshot_count == 1
        snaps = backend.list_snapshots("run-1")
        assert len(snaps) == 1
        assert snaps[0].boundary == "pre"
        assert snaps[0].tool_arguments == {"x": 42}

    def test_post_tool_call_captures(self):
        backend = InMemorySnapshotBackend()
        plugin = SnapshotStorePlugin(backend=backend)

        state = self._make_state()
        data = {"tool_name": "calculator", "result": {"value": 84}}
        plugin.on_post_tool_call(data, state=state)

        snaps = backend.list_snapshots("run-1")
        assert len(snaps) == 1
        assert snaps[0].boundary == "post"
        assert snaps[0].tool_result == {"value": 84}

    def test_full_cycle(self):
        backend = InMemorySnapshotBackend()
        plugin = SnapshotStorePlugin(backend=backend)

        state = self._make_state(step_index=3)
        pre_data = {"tool_name": "web_search", "arguments": {"q": "test"}}
        post_data = {"tool_name": "web_search", "result": ["result1"]}

        plugin.on_pre_tool_call(pre_data, state=state)
        plugin.on_post_tool_call(post_data, state=state)

        assert plugin.snapshot_count == 2
        snaps = backend.list_snapshots("run-1")
        assert len(snaps) == 2

    def test_non_dict_passthrough(self):
        plugin = SnapshotStorePlugin()
        assert plugin.on_pre_tool_call("string") == "string"
        assert plugin.on_post_tool_call(None) is None

    def test_captures_agent_state(self):
        backend = InMemorySnapshotBackend()
        plugin = SnapshotStorePlugin(backend=backend, capture_agent_state=True)

        state = self._make_state()
        state.to_dict = MagicMock(return_value={"agent_id": "a", "run_id": "run-1"})

        plugin.on_pre_tool_call({"tool_name": "t"}, state=state)
        snap = backend.list_snapshots("run-1")[0]
        assert snap.agent_state is not None

    def test_disabled_captures(self):
        backend = InMemorySnapshotBackend()
        plugin = SnapshotStorePlugin(
            backend=backend,
            capture_agent_state=False,
            capture_tool_args=False,
            capture_tool_result=False,
        )

        state = self._make_state()
        plugin.on_pre_tool_call({"tool_name": "t", "arguments": {"x": 1}}, state=state)
        snap = backend.list_snapshots("run-1")[0]
        assert snap.agent_state is None
        assert snap.tool_arguments is None

    def test_default_backend_is_in_memory(self):
        plugin = SnapshotStorePlugin()
        assert isinstance(plugin.backend, InMemorySnapshotBackend)


# ---------------------------------------------------------------------------
# D4: NegativeConstraintPlugin
# ---------------------------------------------------------------------------

from mas.runtime.plugins.negative_constraint import (
    NegativeConstraint,
    NegativeConstraintPlugin,
)


class TestNegativeConstraint:
    """Test the NegativeConstraint dataclass."""

    def test_to_dict_round_trip(self):
        c = NegativeConstraint(reason="Do not use deprecated API", source="web_search")
        d = c.to_dict()
        c2 = NegativeConstraint.from_dict(d)
        assert c2.reason == c.reason
        assert c2.source == c.source

    def test_defaults(self):
        c = NegativeConstraint(reason="test")
        assert c.source == "unknown"
        assert c.step_index == 0
        assert c.created_at > 0


class TestNegativeConstraintPlugin:
    """Test the negative constraint plugin."""

    def test_add_constraint(self):
        plugin = NegativeConstraintPlugin()
        c = plugin.add_constraint("Do not retry the same query without changes", source="db_tool")
        assert c.reason == "Do not retry the same query without changes"
        assert len(plugin.constraints) == 1

    def test_deduplication(self):
        plugin = NegativeConstraintPlugin()
        plugin.add_constraint("error A occurred in the system")
        plugin.add_constraint("error A occurred in the system")
        assert len(plugin.all_constraints) == 1

    def test_ttl_expiry(self):
        plugin = NegativeConstraintPlugin(ttl_seconds=0.1)
        plugin.add_constraint("temporary constraint for testing purposes")
        assert len(plugin.constraints) == 1
        time.sleep(0.15)
        assert len(plugin.constraints) == 0
        # Still in all_constraints
        assert len(plugin.all_constraints) == 1

    def test_max_constraints(self):
        plugin = NegativeConstraintPlugin(max_constraints=3)
        for i in range(30):
            plugin.add_constraint(f"constraint number {i} for testing limits", source=f"tool_{i}")
        # After cleanup in add_constraint (triggers at 2*max)
        assert len(plugin.all_constraints) <= 6  # max * 2

    def test_clear(self):
        plugin = NegativeConstraintPlugin()
        plugin.add_constraint("some constraint about error handling")
        count = plugin.clear()
        assert count == 1
        assert len(plugin.all_constraints) == 0

    def test_on_pre_llm_call_injects_constraints(self):
        plugin = NegativeConstraintPlugin()
        plugin.add_constraint("Do not call the deprecated endpoint again", source="api_tool")

        data = {
            "messages": [
                {"role": "system", "content": "You are a helpful assistant."},
                {"role": "user", "content": "Call the API"},
            ]
        }
        result = plugin.on_pre_llm_call(data)
        system_msg = result["messages"][0]["content"]
        assert "deprecated endpoint" in system_msg
        assert "Constraints from previous failures" in system_msg

    def test_on_pre_llm_call_no_constraints_no_change(self):
        plugin = NegativeConstraintPlugin()
        data = {
            "messages": [
                {"role": "system", "content": "You are a helper."},
                {"role": "user", "content": "Hi"},
            ]
        }
        result = plugin.on_pre_llm_call(data)
        assert result["messages"][0]["content"] == "You are a helper."

    def test_on_pre_llm_call_creates_system_message_if_missing(self):
        plugin = NegativeConstraintPlugin()
        plugin.add_constraint("Avoid using raw SQL with user input directly", source="security")

        data = {"messages": [{"role": "user", "content": "Query the DB"}]}
        result = plugin.on_pre_llm_call(data)
        assert result["messages"][0]["role"] == "system"
        assert "raw SQL" in result["messages"][0]["content"]

    def test_on_pre_llm_call_non_dict(self):
        plugin = NegativeConstraintPlugin()
        assert plugin.on_pre_llm_call("not a dict") == "not a dict"

    def test_on_post_tool_call_auto_extract(self):
        plugin = NegativeConstraintPlugin(auto_extract=True)
        state = MagicMock()
        state.step_index = 2

        data = {
            "tool_name": "web_search",
            "result": {"error": "Rate limit exceeded, please wait before retrying the request"},
        }
        plugin.on_post_tool_call(data, state=state)

        assert len(plugin.constraints) == 1
        assert "Rate limit" in plugin.constraints[0].reason
        assert plugin.constraints[0].source == "web_search"

    def test_on_post_tool_call_no_error(self):
        plugin = NegativeConstraintPlugin(auto_extract=True)
        data = {"tool_name": "calculator", "result": {"value": 42}}
        plugin.on_post_tool_call(data)
        assert len(plugin.constraints) == 0

    def test_on_post_tool_call_string_error(self):
        plugin = NegativeConstraintPlugin(auto_extract=True)
        data = {"tool_name": "shell", "result": "error: command not found in the PATH"}
        plugin.on_post_tool_call(data)
        assert len(plugin.constraints) == 1

    def test_auto_extract_disabled(self):
        plugin = NegativeConstraintPlugin(auto_extract=False)
        data = {"tool_name": "t", "result": {"error": "fail"}}
        plugin.on_post_tool_call(data)
        assert len(plugin.constraints) == 0

    def test_loads_from_agent_state_variables(self):
        plugin = NegativeConstraintPlugin()
        state = MagicMock()
        state.variables = {
            "negative_constraints": [
                {"reason": "Previous approach timed out after 60 seconds", "source": "state"},
            ]
        }

        data = {
            "messages": [
                {"role": "system", "content": "Hello."},
                {"role": "user", "content": "Try again"},
            ]
        }
        plugin.on_pre_llm_call(data, state=state)
        assert len(plugin.constraints) == 1
        assert "timed out" in plugin.constraints[0].reason

    def test_custom_header(self):
        plugin = NegativeConstraintPlugin(constraint_header="## CUSTOM HEADER\n")
        plugin.add_constraint("Custom constraint about error avoidance")

        data = {"messages": [{"role": "system", "content": "Base."}]}
        result = plugin.on_pre_llm_call(data)
        assert "CUSTOM HEADER" in result["messages"][0]["content"]

    def test_format_with_sources(self):
        plugin = NegativeConstraintPlugin()
        plugin.add_constraint("Index does not exist in the collection", source="db_query")
        plugin.add_constraint("Permission denied on /etc/shadow file", source="file_read")

        text = plugin._format_constraints()
        assert "[db_query]" in text
        assert "[file_read]" in text
        assert "1." in text
        assert "2." in text

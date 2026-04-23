"""Tests for Phase 9 features: checkpoint backends, skill catalog, execution
trace, governance verification, and chat system.

Covers:
- Checkpoint backends (InMemory + File)
- SkillCatalogProtocol (InMemory catalog, search, eligibility)
- ExecutionTrace / TraceRecorderPlugin / compare_traces
- GovernanceVerificationPlugin (enforce, warn, audit modes)
- ChatContract / InMemoryChatServer / ChatBotPlugin
- ChatUIHandler (HTTP handler)
"""

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest


# ===================================================================
# Part 1: Checkpoint backends
# ===================================================================

from mas.runtime.plugins.checkpoint import (
    CheckpointBackend,
    CheckpointPlugin,
    FileCheckpointBackend,
    InMemoryCheckpointBackend,
)


class TestInMemoryCheckpointBackend:
    """InMemoryCheckpointBackend — dict-based checkpoint storage."""

    def test_save_and_load(self):
        be = InMemoryCheckpointBackend()
        be.save("run-1", 0, {"step": 0, "data": "init"})
        result = be.load("run-1", 0)
        assert result == {"step": 0, "data": "init"}

    def test_load_missing(self):
        be = InMemoryCheckpointBackend()
        assert be.load("nope", 0) is None

    def test_load_latest(self):
        be = InMemoryCheckpointBackend()
        be.save("run-1", 0, {"s": 0})
        be.save("run-1", 1, {"s": 1})
        be.save("run-1", 5, {"s": 5})
        latest = be.load_latest("run-1")
        assert latest == {"s": 5}

    def test_load_latest_empty(self):
        be = InMemoryCheckpointBackend()
        assert be.load_latest("nope") is None

    def test_list_steps(self):
        be = InMemoryCheckpointBackend()
        be.save("run-1", 3, {})
        be.save("run-1", 1, {})
        be.save("run-1", 7, {})
        assert be.list_steps("run-1") == [1, 3, 7]

    def test_list_steps_empty(self):
        be = InMemoryCheckpointBackend()
        assert be.list_steps("nope") == []

    def test_clear_all(self):
        be = InMemoryCheckpointBackend()
        be.save("r1", 0, {"a": 1})
        be.save("r2", 0, {"b": 2})
        count = be.clear()
        assert count == 2
        assert be.load("r1", 0) is None

    def test_clear_specific_run(self):
        be = InMemoryCheckpointBackend()
        be.save("r1", 0, {"a": 1})
        be.save("r2", 0, {"b": 2})
        count = be.clear("r1")
        assert count == 1
        assert be.load("r1", 0) is None
        assert be.load("r2", 0) == {"b": 2}

    def test_overwrite(self):
        be = InMemoryCheckpointBackend()
        be.save("r1", 0, {"v": 1})
        be.save("r1", 0, {"v": 2})
        assert be.load("r1", 0) == {"v": 2}


class TestFileCheckpointBackend:
    """FileCheckpointBackend — JSON files on disk."""

    def test_save_and_load(self, tmp_path):
        be = FileCheckpointBackend(str(tmp_path))
        be.save("run-1", 0, {"step": 0})
        result = be.load("run-1", 0)
        assert result == {"step": 0}

    def test_load_missing(self, tmp_path):
        be = FileCheckpointBackend(str(tmp_path))
        assert be.load("nope", 0) is None

    def test_load_latest(self, tmp_path):
        be = FileCheckpointBackend(str(tmp_path))
        be.save("r1", 0, {"s": 0})
        be.save("r1", 3, {"s": 3})
        be.save("r1", 1, {"s": 1})
        assert be.load_latest("r1") == {"s": 3}

    def test_list_steps(self, tmp_path):
        be = FileCheckpointBackend(str(tmp_path))
        be.save("r1", 5, {})
        be.save("r1", 2, {})
        assert be.list_steps("r1") == [2, 5]

    def test_clear_all(self, tmp_path):
        be = FileCheckpointBackend(str(tmp_path))
        be.save("r1", 0, {})
        be.save("r2", 0, {})
        count = be.clear()
        assert count == 2

    def test_clear_specific(self, tmp_path):
        be = FileCheckpointBackend(str(tmp_path))
        be.save("r1", 0, {"a": 1})
        be.save("r2", 0, {"b": 2})
        be.clear("r1")
        assert be.load("r1", 0) is None
        assert be.load("r2", 0) == {"b": 2}


class TestCheckpointPluginWithBackend:
    """CheckpointPlugin with InMemoryCheckpointBackend injection."""

    def _make_state(self, run_id="run-1", step=0):
        from mas.runtime.contracts.agent_state import AgentState
        state = AgentState(agent_id="test", run_id=run_id, step_index=step)
        state.messages = [{"role": "user", "content": "hello"}]
        return state

    def test_in_memory_backend_injection(self):
        backend = InMemoryCheckpointBackend()
        plugin = CheckpointPlugin(backend=backend)
        assert plugin.backend is backend

    def test_save_and_restore_via_hooks(self):
        backend = InMemoryCheckpointBackend()
        plugin = CheckpointPlugin(backend=backend)
        state = self._make_state("r1", 2)
        plugin.on_post_llm_call(data={}, state=state)
        assert backend.list_steps("r1") == [2]

    def test_checkpoint_dir_fallback(self, tmp_path):
        plugin = CheckpointPlugin(checkpoint_dir=str(tmp_path))
        assert isinstance(plugin.backend, FileCheckpointBackend)


# ===================================================================
# Part 2: Skill catalog
# ===================================================================

from mas.runtime.plugins.skill_catalog import (
    InMemorySkillCatalog,
    SearchResult,
    SkillCatalogContextProvider,
    SkillCatalogPlugin,
    SkillCatalogProtocol,
    SkillEntry,
)


class TestSkillEntry:
    """SkillEntry data model."""

    def test_to_from_dict(self):
        entry = SkillEntry(
            name="k8s-triage", description="Kubernetes triage",
            content="# K8s\n...", tags=["k8s", "sre"],
        )
        d = entry.to_dict()
        restored = SkillEntry.from_dict(d)
        assert restored.name == "k8s-triage"
        assert restored.tags == ["k8s", "sre"]

    def test_requires_field(self):
        entry = SkillEntry(
            name="test", requires={"binaries": ["kubectl"]}
        )
        assert entry.requires == {"binaries": ["kubectl"]}


class TestInMemorySkillCatalog:
    """InMemorySkillCatalog — dict-backed catalog."""

    def _make_catalog(self) -> InMemorySkillCatalog:
        cat = InMemorySkillCatalog()
        cat.register(SkillEntry(
            name="k8s-triage",
            description="Kubernetes pod restart triage",
            content="# K8s Triage\nCheck pod logs...",
            tags=["k8s", "sre", "debugging"],
        ))
        cat.register(SkillEntry(
            name="log-analysis",
            description="Analyze application logs for error patterns",
            content="# Log Analysis\nUse grep...",
            tags=["logs", "sre"],
        ))
        cat.register(SkillEntry(
            name="sql-optimizer",
            description="Optimize SQL queries",
            content="# SQL\nUse EXPLAIN...",
            tags=["sql", "database"],
        ))
        return cat

    def test_list_skills(self):
        cat = self._make_catalog()
        skills = cat.list_skills()
        assert len(skills) == 3
        names = {s.name for s in skills}
        assert "k8s-triage" in names

    def test_get_skill(self):
        cat = self._make_catalog()
        skill = cat.get_skill("k8s-triage")
        assert skill is not None
        assert skill.content.startswith("# K8s Triage")

    def test_get_skill_missing(self):
        cat = self._make_catalog()
        assert cat.get_skill("nonexistent") is None

    def test_search_by_keyword(self):
        cat = self._make_catalog()
        results = cat.search("kubernetes pod")
        assert len(results) >= 1
        assert results[0].name == "k8s-triage"

    def test_search_no_results(self):
        cat = self._make_catalog()
        results = cat.search("blockchain")
        assert len(results) == 0

    def test_search_max_results(self):
        cat = self._make_catalog()
        results = cat.search("sre", max_results=1)
        assert len(results) == 1

    def test_register_from_dict(self):
        cat = InMemorySkillCatalog()
        cat.register_from_dict({
            "name": "test-skill",
            "description": "A test",
            "tags": ["test"],
        })
        assert cat.get_skill("test-skill") is not None

    def test_check_eligibility_no_requires(self):
        cat = self._make_catalog()
        result = cat.check_eligibility("k8s-triage", {})
        assert result["eligible"] is True

    def test_check_eligibility_missing_skill(self):
        cat = self._make_catalog()
        result = cat.check_eligibility("nope", {})
        assert result["eligible"] is False


class TestSkillCatalogPlugin:
    """SkillCatalogPlugin — pure ToolContract; context via SkillCatalogContextProvider."""

    def test_plugin_id(self):
        cat = InMemorySkillCatalog()
        plugin = SkillCatalogPlugin(catalog=cat)
        assert "skill_catalog" in plugin.plugin_id

    def test_provides_context(self):
        cat = InMemorySkillCatalog()
        cat.register(SkillEntry(
            name="test", description="Test skill", content="Do the thing"
        ))
        provider = SkillCatalogContextProvider(catalog=cat)
        parts = provider.collect_context()
        assert len(parts) >= 1
        # At minimum, the skills list context part
        texts = [p.content for p in parts]
        assert any("test" in t.lower() for t in texts)


# ===================================================================
# Part 3: Execution trace
# ===================================================================

from mas.runtime.plugins.execution_trace import (
    ExecutionTrace,
    ReplayDiff,
    TraceEvent,
    TraceEventKind,
    TraceRecorderPlugin,
    TraceStore,
    compare_traces,
)


class TestTraceEvent:
    """TraceEvent dataclass."""

    def test_to_from_dict(self):
        ev = TraceEvent(
            kind=TraceEventKind.TOOL_CALL_START,
            step_index=3,
            data={"tool_name": "calculator"},
            duration_ms=42.5,
        )
        d = ev.to_dict()
        restored = TraceEvent.from_dict(d)
        assert restored.kind == TraceEventKind.TOOL_CALL_START
        assert restored.step_index == 3
        assert restored.duration_ms == 42.5

    def test_optional_fields(self):
        ev = TraceEvent(kind="custom")
        d = ev.to_dict()
        assert "duration_ms" not in d  # None → omitted
        assert "metadata" not in d     # empty → omitted


class TestExecutionTrace:
    """ExecutionTrace — ordered event sequence."""

    def _make_trace(self) -> ExecutionTrace:
        trace = ExecutionTrace(run_id="run-1", agent_id="sre")
        trace.append(TraceEvent(kind=TraceEventKind.RUN_START, step_index=0))
        trace.append(TraceEvent(kind=TraceEventKind.LLM_CALL_START, step_index=0))
        trace.append(TraceEvent(kind=TraceEventKind.LLM_CALL_END, step_index=0, duration_ms=250))
        trace.append(TraceEvent(kind=TraceEventKind.TOOL_CALL_START, step_index=1, data={"tool_name": "calc"}))
        trace.append(TraceEvent(kind=TraceEventKind.TOOL_CALL_END, step_index=1, duration_ms=10))
        trace.append(TraceEvent(kind=TraceEventKind.ERROR, step_index=2, data={"error": "timeout"}))
        trace.append(TraceEvent(kind=TraceEventKind.RUN_END, step_index=3))
        trace.ended_at = trace.started_at + 1.5
        return trace

    def test_event_count(self):
        trace = self._make_trace()
        assert len(trace.events) == 7

    def test_filter_by_kind(self):
        trace = self._make_trace()
        assert len(trace.filter(TraceEventKind.LLM_CALL_END)) == 1
        assert len(trace.filter(TraceEventKind.ERROR)) == 1

    def test_tool_calls_property(self):
        trace = self._make_trace()
        assert len(trace.tool_calls) == 1

    def test_llm_calls_property(self):
        trace = self._make_trace()
        assert len(trace.llm_calls) == 1

    def test_errors_property(self):
        trace = self._make_trace()
        assert len(trace.errors) == 1

    def test_duration_ms(self):
        trace = self._make_trace()
        assert trace.duration_ms is not None
        assert abs(trace.duration_ms - 1500) < 10

    def test_summary(self):
        trace = self._make_trace()
        s = trace.summary()
        assert s["total_events"] == 7
        assert s["llm_calls"] == 1
        assert s["tool_calls"] == 1
        assert s["errors"] == 1

    def test_json_round_trip(self):
        trace = self._make_trace()
        raw = trace.to_json()
        restored = ExecutionTrace.from_json(raw)
        assert restored.run_id == "run-1"
        assert len(restored.events) == 7
        assert restored.events[0].kind == TraceEventKind.RUN_START

    def test_to_from_dict(self):
        trace = self._make_trace()
        d = trace.to_dict()
        restored = ExecutionTrace.from_dict(d)
        assert restored.agent_id == "sre"


class TestTraceStore:
    """TraceStore — in-memory trace storage."""

    def test_save_and_load(self):
        store = TraceStore()
        trace = ExecutionTrace(run_id="r1", agent_id="a1")
        store.save(trace)
        loaded = store.load("r1")
        assert loaded is not None
        assert loaded.agent_id == "a1"

    def test_load_missing(self):
        store = TraceStore()
        assert store.load("nope") is None

    def test_list_runs(self):
        store = TraceStore()
        store.save(ExecutionTrace(run_id="r1"))
        store.save(ExecutionTrace(run_id="r2"))
        assert set(store.list_runs()) == {"r1", "r2"}

    def test_clear(self):
        store = TraceStore()
        store.save(ExecutionTrace(run_id="r1"))
        store.save(ExecutionTrace(run_id="r2"))
        count = store.clear()
        assert count == 2
        assert store.list_runs() == []


class TestTraceRecorderPlugin:
    """TraceRecorderPlugin — lifecycle hook recording."""

    def _make_state(self, run_id="run-1", step=0, agent_id="sre"):
        state = MagicMock()
        state.run_id = run_id
        state.step_index = step
        state.agent_id = agent_id
        return state

    def test_records_run_start(self):
        recorder = TraceRecorderPlugin()
        state = self._make_state()
        recorder.on_pre_execution(state=state)
        trace = recorder._active_traces.get("run-1")
        assert trace is not None
        assert trace.events[0].kind == TraceEventKind.RUN_START

    def test_records_run_end(self):
        recorder = TraceRecorderPlugin()
        state = self._make_state()
        recorder.on_pre_execution(state=state)
        recorder.on_post_execution(data="done", state=state)
        trace = recorder.store.load("run-1")
        assert trace is not None
        kinds = [e.kind for e in trace.events]
        assert TraceEventKind.RUN_END in kinds

    def test_records_llm_call(self):
        recorder = TraceRecorderPlugin()
        state = self._make_state()
        recorder.on_pre_execution(state=state)
        recorder.on_pre_llm_call(
            data={"messages": [{"role": "user", "content": "hi"}], "tools": []},
            state=state,
        )
        recorder.on_post_llm_call(
            data={"content": "Hello!"},
            state=state,
        )
        trace = recorder._active_traces["run-1"]
        kinds = [e.kind for e in trace.events]
        assert TraceEventKind.LLM_CALL_START in kinds
        assert TraceEventKind.LLM_CALL_END in kinds

    def test_records_tool_call(self):
        recorder = TraceRecorderPlugin()
        state = self._make_state()
        recorder.on_pre_execution(state=state)
        recorder.on_pre_tool_call(
            data={"tool_name": "calc", "arguments": {"x": 5}},
            state=state,
        )
        recorder.on_post_tool_call(
            data={"tool_name": "calc", "result": "10"},
            state=state,
        )
        trace = recorder._active_traces["run-1"]
        tool_events = [e for e in trace.events if e.kind == TraceEventKind.TOOL_CALL_END]
        assert len(tool_events) == 1
        assert tool_events[0].data["tool_name"] == "calc"

    def test_custom_event(self):
        recorder = TraceRecorderPlugin()
        state = self._make_state()
        recorder.on_pre_execution(state=state)
        recorder.record_event("run-1", "custom", 5, {"note": "testing"})
        trace = recorder._active_traces["run-1"]
        custom_events = [e for e in trace.events if e.kind == "custom"]
        assert len(custom_events) == 1
        assert custom_events[0].data["note"] == "testing"


class TestCompareTraces:
    """compare_traces — replay diff engine."""

    def _make_trace(self, events: List[TraceEvent]) -> ExecutionTrace:
        t = ExecutionTrace(run_id="test")
        for e in events:
            t.append(e)
        return t

    def test_identical_traces(self):
        events = [
            TraceEvent(kind=TraceEventKind.RUN_START, step_index=0),
            TraceEvent(kind=TraceEventKind.RUN_END, step_index=1),
        ]
        t1 = self._make_trace(events)
        t2 = self._make_trace(events)
        diffs = compare_traces(t1, t2)
        assert diffs == []

    def test_different_event_kinds(self):
        t1 = self._make_trace([TraceEvent(kind=TraceEventKind.RUN_START, step_index=0)])
        t2 = self._make_trace([TraceEvent(kind=TraceEventKind.RUN_END, step_index=0)])
        diffs = compare_traces(t1, t2)
        assert any(d.field == "kind" for d in diffs)

    def test_missing_event(self):
        t1 = self._make_trace([
            TraceEvent(kind=TraceEventKind.RUN_START, step_index=0),
            TraceEvent(kind=TraceEventKind.RUN_END, step_index=1),
        ])
        t2 = self._make_trace([
            TraceEvent(kind=TraceEventKind.RUN_START, step_index=0),
            TraceEvent(kind=TraceEventKind.RUN_END, step_index=1),
            TraceEvent(kind=TraceEventKind.ERROR, step_index=2),
        ])
        diffs = compare_traces(t1, t2)
        assert any(d.kind == "missing" for d in diffs)

    def test_extra_event(self):
        t1 = self._make_trace([
            TraceEvent(kind=TraceEventKind.RUN_START, step_index=0),
            TraceEvent(kind=TraceEventKind.RUN_END, step_index=1),
            TraceEvent(kind=TraceEventKind.ERROR, step_index=2),
        ])
        t2 = self._make_trace([
            TraceEvent(kind=TraceEventKind.RUN_START, step_index=0),
            TraceEvent(kind=TraceEventKind.RUN_END, step_index=1),
        ])
        diffs = compare_traces(t1, t2)
        assert any(d.kind == "extra" for d in diffs)

    def test_data_difference(self):
        t1 = self._make_trace([
            TraceEvent(kind=TraceEventKind.TOOL_CALL_END, step_index=0,
                       data={"tool_name": "calc"}),
        ])
        t2 = self._make_trace([
            TraceEvent(kind=TraceEventKind.TOOL_CALL_END, step_index=0,
                       data={"tool_name": "search"}),
        ])
        diffs = compare_traces(t1, t2)
        assert any(d.field == "data.tool_name" for d in diffs)


# ===================================================================
# Part 4: Governance verification
# ===================================================================

from mas.runtime.plugins.governance_verification import (
    GovernanceAudit,
    GovernanceVerificationPlugin,
    VerificationMode,
    VerificationResult,
    VerificationRule,
    VerificationScope,
)
from mas.runtime.contracts.base import PolicyViolation


class TestVerificationResult:
    """VerificationResult data model."""

    def test_to_dict(self):
        r = VerificationResult(
            scope="tool_access", passed=True, rule="allowlist",
            details="Tool allowed"
        )
        d = r.to_dict()
        assert d["scope"] == "tool_access"
        assert d["passed"] is True

    def test_defaults(self):
        r = VerificationResult(scope="custom", passed=False, rule="test")
        assert r.agent_id == ""
        assert r.step_index == 0


class TestGovernanceAudit:
    """GovernanceAudit — accumulated check results."""

    def test_empty_audit_passes(self):
        audit = GovernanceAudit(run_id="r1")
        assert audit.passed is True
        assert audit.violations == []

    def test_audit_with_violations(self):
        audit = GovernanceAudit(run_id="r1")
        audit.append(VerificationResult(scope="tool_access", passed=True, rule="r1"))
        audit.append(VerificationResult(scope="tool_access", passed=False, rule="r2"))
        assert not audit.passed
        assert len(audit.violations) == 1

    def test_summary(self):
        audit = GovernanceAudit(run_id="r1")
        audit.append(VerificationResult(scope="task_auth", passed=True, rule="auth"))
        audit.append(VerificationResult(scope="tool_access", passed=True, rule="allow"))
        s = audit.summary()
        assert s["total_checks"] == 2
        assert s["passed"] == 2
        assert s["failed"] == 0
        assert s["all_passed"] is True

    def test_to_dict(self):
        audit = GovernanceAudit(run_id="r1", mode="warn")
        audit.append(VerificationResult(scope="custom", passed=True, rule="x"))
        d = audit.to_dict()
        assert d["run_id"] == "r1"
        assert d["mode"] == "warn"
        assert len(d["results"]) == 1


class TestGovernanceVerificationPlugin:
    """GovernanceVerificationPlugin — enforce/warn/audit modes."""

    def _make_state(self, run_id="run-1", step=0):
        state = MagicMock()
        state.run_id = run_id
        state.step_index = step
        return state

    def test_enforce_mode_allows_valid_tool(self):
        plugin = GovernanceVerificationPlugin(mode="enforce", allowed_tools={"calc", "search"})
        state = self._make_state()
        result = plugin.on_pre_tool_call(
            data={"tool_name": "calc"},
            state=state,
        )
        audit = plugin.get_audit("run-1")
        assert audit.passed

    def test_enforce_mode_blocks_invalid_tool(self):
        plugin = GovernanceVerificationPlugin(mode="enforce", allowed_tools={"calc"})
        state = self._make_state()
        with pytest.raises(PolicyViolation):
            plugin.on_pre_tool_call(
                data={"tool_name": "dangerous_tool"},
                state=state,
            )

    def test_enforce_mode_blocks_blocklisted_tool(self):
        plugin = GovernanceVerificationPlugin(mode="enforce", blocked_tools={"rm_rf"})
        state = self._make_state()
        with pytest.raises(PolicyViolation):
            plugin.on_pre_tool_call(
                data={"tool_name": "rm_rf"},
                state=state,
            )

    def test_warn_mode_logs_but_allows(self):
        plugin = GovernanceVerificationPlugin(mode="warn", blocked_tools={"bad_tool"})
        state = self._make_state()
        # Should not raise
        plugin.on_pre_tool_call(data={"tool_name": "bad_tool"}, state=state)
        audit = plugin.get_audit("run-1")
        assert not audit.passed
        assert len(audit.violations) >= 1

    def test_audit_mode_records_silently(self):
        plugin = GovernanceVerificationPlugin(mode="audit", blocked_tools={"bad"})
        state = self._make_state()
        plugin.on_pre_tool_call(data={"tool_name": "bad"}, state=state)
        audit = plugin.get_audit("run-1")
        assert len(audit.violations) >= 1

    def test_result_size_check(self):
        plugin = GovernanceVerificationPlugin(mode="enforce", max_tool_result_size=10)
        state = self._make_state()
        with pytest.raises(PolicyViolation):
            plugin.on_post_tool_call(
                data={"tool_name": "huge", "result": "x" * 100},
                state=state,
            )

    def test_result_size_ok(self):
        plugin = GovernanceVerificationPlugin(mode="enforce", max_tool_result_size=1000)
        state = self._make_state()
        plugin.on_post_tool_call(
            data={"tool_name": "small", "result": "ok"},
            state=state,
        )
        audit = plugin.get_audit("run-1")
        results = [r for r in audit.results if r.scope == VerificationScope.TOOL_RESULT]
        assert all(r.passed for r in results)

    def test_custom_rule_in_pre_execution(self):
        calls = []

        def my_rule(data, ctx):
            calls.append(True)
            return True

        rule = VerificationRule(
            name="my_rule", scope=VerificationScope.TASK_AUTH, checker=my_rule
        )
        plugin = GovernanceVerificationPlugin(mode="enforce", rules=[rule])
        state = self._make_state()
        plugin.on_pre_execution(state=state)
        assert len(calls) == 1

    def test_custom_tool_access_rule(self):
        def block_delete(tool_name, data, ctx):
            return not tool_name.startswith("delete_")

        rule = VerificationRule(
            name="no_delete", scope=VerificationScope.TOOL_ACCESS, checker=block_delete
        )
        plugin = GovernanceVerificationPlugin(mode="enforce", rules=[rule])
        state = self._make_state()
        with pytest.raises(PolicyViolation):
            plugin.on_pre_tool_call(data={"tool_name": "delete_all"}, state=state)

    def test_post_execution_finalizes_audit(self):
        plugin = GovernanceVerificationPlugin(mode="audit")
        state = self._make_state()
        plugin.on_pre_execution(state=state)
        plugin.on_post_execution(state=state)
        audit = plugin.get_audit("run-1")
        assert audit.ended_at is not None

    def test_add_rule_after_creation(self):
        plugin = GovernanceVerificationPlugin()
        plugin.add_rule(VerificationRule(
            name="late_rule", scope=VerificationScope.TASK_AUTH,
            checker=lambda d, c: True,
        ))
        assert len(plugin._rules) == 1

    def test_no_data_passthrough(self):
        plugin = GovernanceVerificationPlugin(mode="audit")
        assert plugin.on_pre_tool_call(data="not a dict") == "not a dict"
        assert plugin.on_post_tool_call(data=42) == 42


# ===================================================================
# GV6: Standardized governance metadata
# ===================================================================


class TestGovernanceStandardizedMetadata:
    """GV6: Verify that all governance results include standard metadata fields."""

    def _make_state(self, run_id="gv6-run", step=0):
        from unittest.mock import MagicMock
        state = MagicMock()
        state.run_id = run_id
        state.step_index = step
        return state

    def test_standard_fields_on_allow(self):
        plugin = GovernanceVerificationPlugin(mode="enforce", allowed_tools={"calc"})
        state = self._make_state()
        plugin.on_pre_tool_call(data={"tool_name": "calc"}, state=state)
        audit = plugin.get_audit("gv6-run")
        result = audit.results[-1]
        assert result.metadata["decision"] == "allow"
        assert result.metadata["enforcement_mode"] == "enforce"

    def test_standard_fields_on_deny(self):
        plugin = GovernanceVerificationPlugin(mode="warn", blocked_tools={"bad"})
        state = self._make_state()
        plugin.on_pre_tool_call(data={"tool_name": "bad"}, state=state)
        audit = plugin.get_audit("gv6-run")
        denied = [r for r in audit.results if not r.passed]
        assert len(denied) >= 1
        assert denied[0].metadata["decision"] == "deny"
        assert denied[0].metadata["enforcement_mode"] == "warn"

    def test_tool_access_metadata_includes_tool_name(self):
        plugin = GovernanceVerificationPlugin(mode="warn", blocked_tools={"rm"})
        state = self._make_state()
        plugin.on_pre_tool_call(data={"tool_name": "rm"}, state=state)
        audit = plugin.get_audit("gv6-run")
        denied = [r for r in audit.results if not r.passed]
        assert denied[0].metadata["tool_name"] == "rm"
        assert denied[0].metadata["policy"] == "blocklist"

    def test_tool_access_allowlist_metadata(self):
        plugin = GovernanceVerificationPlugin(mode="warn", allowed_tools={"calc", "search"})
        state = self._make_state()
        plugin.on_pre_tool_call(data={"tool_name": "hack"}, state=state)
        audit = plugin.get_audit("gv6-run")
        denied = [r for r in audit.results if not r.passed]
        assert denied[0].metadata["tool_name"] == "hack"
        assert denied[0].metadata["policy"] == "allowlist"
        assert sorted(denied[0].metadata["allowed_set"]) == ["calc", "search"]

    def test_tool_result_metadata_includes_sizes(self):
        plugin = GovernanceVerificationPlugin(mode="warn", max_tool_result_size=10)
        state = self._make_state()
        plugin.on_post_tool_call(
            data={"tool_name": "big", "result": "x" * 100},
            state=state,
        )
        audit = plugin.get_audit("gv6-run")
        result_checks = [r for r in audit.results if r.scope == "tool_result"]
        assert len(result_checks) >= 1
        meta = result_checks[0].metadata
        assert meta["tool_name"] == "big"
        assert meta["result_size"] == 100
        assert meta["max_size"] == 10

    def test_tool_result_ok_metadata(self):
        plugin = GovernanceVerificationPlugin(mode="enforce", max_tool_result_size=1000)
        state = self._make_state()
        plugin.on_post_tool_call(
            data={"tool_name": "small", "result": "ok"},
            state=state,
        )
        audit = plugin.get_audit("gv6-run")
        result_checks = [r for r in audit.results if r.scope == "tool_result"]
        meta = result_checks[0].metadata
        assert meta["decision"] == "allow"
        assert meta["tool_name"] == "small"
        assert meta["result_size"] == 2
        assert meta["max_size"] == 1000

    def test_default_allow_metadata(self):
        """When no allowlist/blocklist configured, tool gets default_allow policy."""
        plugin = GovernanceVerificationPlugin(mode="enforce")
        state = self._make_state()
        plugin.on_pre_tool_call(data={"tool_name": "any_tool"}, state=state)
        audit = plugin.get_audit("gv6-run")
        allowed = [r for r in audit.results if r.passed and r.scope == "tool_access"]
        assert len(allowed) >= 1
        assert allowed[0].metadata["policy"] == "default_allow"
        assert allowed[0].metadata["tool_name"] == "any_tool"

    def test_all_modes_include_enforcement_mode(self):
        """Verify enforcement_mode metadata is set for all three modes."""
        for mode in ["enforce", "warn", "audit"]:
            plugin = GovernanceVerificationPlugin(mode=mode)
            state = self._make_state(run_id=f"gv6-{mode}")
            plugin.on_pre_tool_call(data={"tool_name": "calc"}, state=state)
            audit = plugin.get_audit(f"gv6-{mode}")
            for result in audit.results:
                assert result.metadata["enforcement_mode"] == mode


# ===================================================================
# Part 5: Chat system
# ===================================================================

from mas.runtime.contracts.chat_contract import (
    ChatContract,
    ChatMessage,
    ChatRoom,
)
from mas.runtime.plugins.chat_room import (
    ChatBotPlugin,
    InMemoryChatServer,
)
from mas.runtime.plugins.chat_ui import ChatUIHandler


class TestChatMessage:
    """ChatMessage data model."""

    def test_to_from_dict(self):
        msg = ChatMessage(room="general", sender="alice", content="hello")
        d = msg.to_dict()
        restored = ChatMessage.from_dict(d)
        assert restored.sender == "alice"
        assert restored.content == "hello"
        assert restored.room == "general"

    def test_auto_id(self):
        msg = ChatMessage()
        assert len(msg.id) == 12  # hex[:12]


class TestChatRoom:
    """ChatRoom data model."""

    def test_to_dict(self):
        room = ChatRoom(name="dev", topic="Development", members=["alice", "bob"])
        d = room.to_dict()
        assert d["name"] == "dev"
        assert d["members"] == ["alice", "bob"]


class TestInMemoryChatServer:
    """InMemoryChatServer — full ChatContract implementation."""

    @pytest.fixture
    def server(self):
        s = InMemoryChatServer()
        loop = asyncio.new_event_loop()
        loop.run_until_complete(s.start())
        yield s, loop
        loop.run_until_complete(s.stop())
        loop.close()

    def _run(self, server_loop, coro):
        _, loop = server_loop
        return loop.run_until_complete(coro)

    def test_create_room(self, server):
        s, _ = server
        room = self._run(server, s.create_room("general", topic="Main"))
        assert room.name == "general"
        assert room.topic == "Main"

    def test_create_duplicate_room(self, server):
        s, _ = server
        self._run(server, s.create_room("x"))
        with pytest.raises(ValueError, match="already exists"):
            self._run(server, s.create_room("x"))

    def test_list_rooms(self, server):
        s, _ = server
        self._run(server, s.create_room("a"))
        self._run(server, s.create_room("b"))
        rooms = self._run(server, s.list_rooms())
        assert len(rooms) == 2

    def test_get_room(self, server):
        s, _ = server
        self._run(server, s.create_room("dev"))
        room = self._run(server, s.get_room("dev"))
        assert room is not None
        assert room.name == "dev"

    def test_get_room_missing(self, server):
        s, _ = server
        assert self._run(server, s.get_room("nope")) is None

    def test_delete_room(self, server):
        s, _ = server
        self._run(server, s.create_room("tmp"))
        self._run(server, s.delete_room("tmp"))
        assert self._run(server, s.get_room("tmp")) is None

    def test_join_and_list_members(self, server):
        s, _ = server
        self._run(server, s.create_room("dev"))
        self._run(server, s.join_room("dev", "alice"))
        self._run(server, s.join_room("dev", "bob"))
        members = self._run(server, s.list_members("dev"))
        assert set(members) == {"alice", "bob"}

    def test_join_idempotent(self, server):
        s, _ = server
        self._run(server, s.create_room("dev"))
        self._run(server, s.join_room("dev", "alice"))
        self._run(server, s.join_room("dev", "alice"))  # no-op
        members = self._run(server, s.list_members("dev"))
        assert members.count("alice") == 1

    def test_leave_room(self, server):
        s, _ = server
        self._run(server, s.create_room("dev"))
        self._run(server, s.join_room("dev", "alice"))
        self._run(server, s.leave_room("dev", "alice"))
        members = self._run(server, s.list_members("dev"))
        assert "alice" not in members

    def test_send_and_get_history(self, server):
        s, _ = server
        self._run(server, s.create_room("general"))
        self._run(server, s.send_message("general", "alice", "hello"))
        self._run(server, s.send_message("general", "bob", "hi"))
        history = self._run(server, s.get_history("general", limit=10))
        assert len(history) == 2

    def test_send_to_nonexistent_room(self, server):
        s, _ = server
        with pytest.raises(ValueError, match="does not exist"):
            self._run(server, s.send_message("nope", "alice", "hello"))

    def test_history_limit(self, server):
        s, _ = server
        self._run(server, s.create_room("ch"))
        for i in range(10):
            self._run(server, s.send_message("ch", "bot", f"msg {i}"))
        history = self._run(server, s.get_history("ch", limit=3))
        assert len(history) == 3

    def test_history_before_filter(self, server):
        s, _ = server
        self._run(server, s.create_room("ch"))
        self._run(server, s.send_message("ch", "a", "old"))
        cutoff = time.time() + 0.01
        time.sleep(0.02)
        self._run(server, s.send_message("ch", "a", "new"))
        history = self._run(server, s.get_history("ch", before=cutoff))
        assert len(history) == 1
        assert history[0].content == "old"

    def test_on_message_callback(self, server):
        s, _ = server
        received = []
        s.on_message(lambda msg: received.append(msg))
        self._run(server, s.create_room("ch"))
        self._run(server, s.send_message("ch", "a", "test"))
        assert len(received) == 1
        assert received[0].content == "test"

    def test_join_nonexistent_room(self, server):
        s, _ = server
        with pytest.raises(ValueError, match="does not exist"):
            self._run(server, s.join_room("nope", "alice"))


class TestChatBotPlugin:
    """ChatBotPlugin — agent as a chat bot."""

    @pytest.fixture
    def bot_setup(self):
        server = InMemoryChatServer()
        loop = asyncio.new_event_loop()
        loop.run_until_complete(server.start())
        loop.run_until_complete(server.create_room("general"))
        bot = ChatBotPlugin(server=server, bot_id="sre-bot", rooms=["general"])
        yield server, bot, loop
        loop.run_until_complete(server.stop())
        loop.close()

    def test_receives_messages_as_sensor_events(self, bot_setup):
        server, bot, loop = bot_setup
        loop.run_until_complete(server.send_message("general", "alice", "help me"))
        event = loop.run_until_complete(bot.pull())
        assert event is not None
        assert event.content == "help me"
        assert event.source == "chat:general"

    def test_ignores_own_messages(self, bot_setup):
        server, bot, loop = bot_setup
        loop.run_until_complete(server.send_message("general", "sre-bot", "I said this"))
        event = loop.run_until_complete(bot.pull())
        assert event is None

    def test_ignores_other_rooms(self, bot_setup):
        server, bot, loop = bot_setup
        loop.run_until_complete(server.create_room("other"))
        loop.run_until_complete(server.send_message("other", "alice", "not for bot"))
        event = loop.run_until_complete(bot.pull())
        assert event is None

    def test_send_chat(self, bot_setup):
        server, bot, loop = bot_setup
        result = loop.run_until_complete(bot.send_chat("general", "Hello from bot"))
        assert result["sender"] == "sre-bot"
        assert result["room"] == "general"
        history = loop.run_until_complete(server.get_history("general"))
        assert any(m.content == "Hello from bot" for m in history)

    def test_list_chat_rooms(self, bot_setup):
        server, bot, loop = bot_setup
        rooms = loop.run_until_complete(bot.list_chat_rooms())
        assert len(rooms) >= 1
        assert rooms[0]["name"] == "general"

    def test_get_chat_history(self, bot_setup):
        server, bot, loop = bot_setup
        loop.run_until_complete(server.send_message("general", "alice", "msg1"))
        loop.run_until_complete(server.send_message("general", "bob", "msg2"))
        history = loop.run_until_complete(bot.get_chat_history("general", limit=5))
        assert len(history) == 2

    def test_auto_reply_false_needs_mention(self, bot_setup):
        server, bot, loop = bot_setup
        bot._auto_reply = False
        loop.run_until_complete(server.send_message("general", "alice", "hello"))
        event = loop.run_until_complete(bot.pull())
        assert event is None  # no mention → no event

        loop.run_until_complete(server.send_message("general", "alice", "hey sre-bot help"))
        event = loop.run_until_complete(bot.pull())
        assert event is not None

    def test_push_reply(self, bot_setup):
        server, bot, loop = bot_setup
        loop.run_until_complete(bot.push_reply("session-1", "Reply content"))
        history = loop.run_until_complete(server.get_history("general"))
        assert any(m.content == "Reply content" for m in history)

    def test_get_source(self, bot_setup):
        _, bot, _ = bot_setup
        assert bot.get_source() == "chat:sre-bot"


class TestChatUIHandler:
    """ChatUIHandler — HTTP endpoint handlers."""

    @pytest.fixture
    def handler(self):
        server = InMemoryChatServer()
        loop = asyncio.new_event_loop()
        loop.run_until_complete(server.start())
        h = ChatUIHandler(server)
        yield h, server, loop
        loop.run_until_complete(server.stop())
        loop.close()

    def test_handle_page(self, handler):
        h, _, _ = handler
        status, body = h.handle_page({"method": "GET", "path": "/chat"})
        assert status == 200
        assert "body" in body
        assert "MAS Chat" in body["body"]

    def test_create_and_list_rooms(self, handler):
        h, _, _ = handler
        # Create
        status, body = h.handle_create_room({"body": {"name": "dev", "topic": "Dev talk"}})
        assert status == 201
        assert body["name"] == "dev"

        # List
        status, body = h.handle_list_rooms({})
        assert status == 200
        assert len(body["rooms"]) == 1

    def test_create_duplicate_room(self, handler):
        h, _, _ = handler
        h.handle_create_room({"body": {"name": "x"}})
        status, body = h.handle_create_room({"body": {"name": "x"}})
        assert status == 409

    def test_create_room_no_name(self, handler):
        h, _, _ = handler
        status, body = h.handle_create_room({"body": {}})
        assert status == 400

    def test_join_room(self, handler):
        h, _, _ = handler
        h.handle_create_room({"body": {"name": "ch"}})
        status, body = h.handle_join({"body": {"room": "ch", "member": "alice"}})
        assert status == 200

    def test_join_missing_params(self, handler):
        h, _, _ = handler
        status, _ = h.handle_join({"body": {"room": "ch"}})
        assert status == 400

    def test_leave_room(self, handler):
        h, _, _ = handler
        h.handle_create_room({"body": {"name": "ch"}})
        h.handle_join({"body": {"room": "ch", "member": "alice"}})
        status, _ = h.handle_leave({"body": {"room": "ch", "member": "alice"}})
        assert status == 200

    def test_send_and_history(self, handler):
        h, _, _ = handler
        h.handle_create_room({"body": {"name": "ch"}})
        # Send
        status, body = h.handle_send({
            "body": {"room": "ch", "sender": "alice", "content": "hello!"}
        })
        assert status == 200
        assert body["sender"] == "alice"

        # History
        status, body = h.handle_history({"path": "/chat/messages?room=ch&limit=10"})
        assert status == 200
        assert len(body["messages"]) == 1

    def test_send_missing_params(self, handler):
        h, _, _ = handler
        status, _ = h.handle_send({"body": {"room": "ch"}})
        assert status == 400

    def test_history_no_room(self, handler):
        h, _, _ = handler
        status, _ = h.handle_history({"path": "/chat/messages"})
        assert status == 400

    def test_send_to_nonexistent_room(self, handler):
        h, _, _ = handler
        status, _ = h.handle_send({
            "body": {"room": "nope", "sender": "a", "content": "x"}
        })
        assert status == 404

    def test_join_nonexistent_room(self, handler):
        h, _, _ = handler
        status, _ = h.handle_join({"body": {"room": "nope", "member": "a"}})
        assert status == 404

    def test_register_on_http_plugin(self, handler):
        h, _, _ = handler
        mock_http = MagicMock()
        h.register(mock_http)
        assert mock_http.register.call_count >= 7  # at least 7 endpoints

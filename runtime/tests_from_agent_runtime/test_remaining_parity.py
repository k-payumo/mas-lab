"""Tests for remaining parity items: M6, O5, GV7, E3.

M6 — Rich working-memory annotations (RetentionPolicy, WorkingMemoryAnnotation)
O5 — Progressive observability L3 (ObservabilityLevel, classify_event_level)
GV7 — Routed observability export policy (ObservabilityRouter, ExportPolicy)
E3 — Provider/inference isolation (InferenceIsolationPlugin)
"""

import time

import pytest

# ===================================================================
# M6 — Working-memory annotations
# ===================================================================

from mas.runtime.contracts.context_contract import (
    ContextPart,
    RetentionPolicy,
    WorkingMemoryAnnotation,
)


class TestRetentionPolicy:
    """RetentionPolicy.evaluate() and verdict logic."""

    def test_retain_when_within_limits(self):
        policy = RetentionPolicy(max_age_s=3600, min_score=0.5)
        assert policy.evaluate(age_s=100.0, score=0.8) == "retain"

    def test_stale_when_too_old(self):
        policy = RetentionPolicy(max_age_s=3600)
        assert policy.evaluate(age_s=7200.0, score=0.9) == "stale"

    def test_low_score_when_below_threshold(self):
        policy = RetentionPolicy(min_score=0.5)
        assert policy.evaluate(age_s=100.0, score=0.2) == "low_score"

    def test_pinned_overrides_all(self):
        policy = RetentionPolicy(max_age_s=10, min_score=0.99, pinned=True)
        assert policy.evaluate(age_s=99999.0, score=0.01) == "policy_pin"

    def test_none_values_skip_checks(self):
        policy = RetentionPolicy(max_age_s=3600, min_score=0.5)
        assert policy.evaluate(age_s=None, score=None) == "retain"

    def test_default_policy_retains_all(self):
        policy = RetentionPolicy()
        assert policy.evaluate(age_s=99999, score=0.001) == "retain"


class TestWorkingMemoryAnnotation:
    """WorkingMemoryAnnotation dataclass and to_dict()."""

    def test_basic_annotation(self):
        ann = WorkingMemoryAnnotation(
            item_index=0,
            source_type="episodic",
            score=0.85,
            age_s=120.5,
            verdict="retain",
        )
        d = ann.to_dict()
        assert d["item_index"] == 0
        assert d["source_type"] == "episodic"
        assert d["score"] == 0.85
        assert d["age_s"] == 120.5
        assert d["verdict"] == "retain"
        assert "drop_reason" not in d

    def test_dropped_annotation(self):
        ann = WorkingMemoryAnnotation(
            item_index=2,
            source_type="semantic",
            score=0.1,
            verdict="dropped",
            drop_reason="low_score",
        )
        d = ann.to_dict()
        assert d["verdict"] == "dropped"
        assert d["drop_reason"] == "low_score"

    def test_preferred_over_annotation(self):
        ann = WorkingMemoryAnnotation(
            item_index=1,
            source_type="episodic",
            verdict="retain",
            preferred_over="semantic",
        )
        d = ann.to_dict()
        assert d.get("preferred_over") == "semantic"


class TestMemoryContextPluginM6:
    """MemoryContextPlugin with RetentionPolicy and rich annotations."""

    def test_annotations_in_metadata(self):
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        class MockMemory:
            def read_memory(self, _type, query):
                now = time.time()
                return {
                    "items": [
                        {"content": "fact A", "score": 0.9, "chunk": {"created_at": now - 60}},
                        {"content": "fact B", "score": 0.3, "chunk": {"created_at": now - 100}},
                        {"content": "fact C", "score": 0.7, "chunk": {"created_at": now - 30}},
                    ]
                }

        policy = RetentionPolicy(min_score=0.5)
        plugin = MemoryContextPlugin(
            memory=MockMemory(), memory_type="semantic", retention_policy=policy
        )
        plugin._pending_query = "test"
        parts = plugin.collect_context()
        assert len(parts) == 1
        meta = parts[0].metadata
        assert "annotations" in meta
        assert len(meta["annotations"]) == 3
        # fact B (score=0.3) should be dropped
        assert meta["items_dropped"] >= 1
        dropped = [a for a in meta["annotations"] if a["verdict"] == "low_score"]
        assert len(dropped) >= 1

    def test_stale_items_dropped(self):
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        class MockMemory:
            def read_memory(self, _type, query):
                now = time.time()
                return {
                    "items": [
                        {"content": "recent", "score": 0.9, "chunk": {"created_at": now - 10}},
                        {"content": "old", "score": 0.9, "chunk": {"created_at": now - 99999}},
                    ]
                }

        policy = RetentionPolicy(max_age_s=3600)
        plugin = MemoryContextPlugin(
            memory=MockMemory(), memory_type="episodic", retention_policy=policy
        )
        plugin._pending_query = "test"
        parts = plugin.collect_context()
        meta = parts[0].metadata
        stale = [a for a in meta["annotations"] if a["verdict"] == "stale"]
        assert len(stale) >= 1
        assert meta["items_dropped"] >= 1

    def test_default_policy_retains_all(self):
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        class MockMemory:
            def read_memory(self, _type, query):
                return {"items": [
                    {"content": "x", "score": 0.5},
                    {"content": "y", "score": 0.1},
                ]}

        plugin = MemoryContextPlugin(memory=MockMemory())
        plugin._pending_query = "test"
        parts = plugin.collect_context()
        meta = parts[0].metadata
        assert meta["items_dropped"] == 0

    def test_drop_reasons_tracked(self):
        from mas.runtime.plugins.memory_context_plugin import MemoryContextPlugin

        class MockMemory:
            def read_memory(self, _type, query):
                return {"items": [
                    {"content": "good", "score": 0.8},
                    {"content": "bad", "score": 0.05},
                ]}

        policy = RetentionPolicy(min_score=0.5)
        plugin = MemoryContextPlugin(
            memory=MockMemory(), retention_policy=policy
        )
        plugin._pending_query = "q"
        parts = plugin.collect_context()
        meta = parts[0].metadata
        assert 1 in meta["drop_reasons"]
        assert meta["drop_reasons"][1] == "low_score"


# ===================================================================
# O5 — Progressive observability L3
# ===================================================================

from mas.runtime.plugins.execution_trace import (
    ObservabilityLevel,
    TraceEvent,
    TraceEventKind,
    classify_event_level,
)


class TestObservabilityLevel:
    """ObservabilityLevel enum and classification."""

    def test_l1_operation_boundaries(self):
        for kind in [
            TraceEventKind.RUN_START, TraceEventKind.RUN_END,
            TraceEventKind.LLM_CALL_START, TraceEventKind.LLM_CALL_END,
            TraceEventKind.TOOL_CALL_START, TraceEventKind.TOOL_CALL_END,
        ]:
            assert classify_event_level(kind) == ObservabilityLevel.L1_OBSERVE

    def test_l2_typed_context(self):
        for kind in [
            TraceEventKind.CONTEXT_ASSEMBLED,
            TraceEventKind.COMPACTION,
            TraceEventKind.ROUTING_DECISION,
            TraceEventKind.GOVERNANCE_CHECK,
        ]:
            assert classify_event_level(kind) == ObservabilityLevel.L2_INTERPRET

    def test_l3_cognitive(self):
        for kind in [
            TraceEventKind.WORKING_MEMORY_ANNOTATION,
            TraceEventKind.COGNITIVE_ASSESSMENT,
        ]:
            assert classify_event_level(kind) == ObservabilityLevel.L3_COGNITIVE

    def test_unknown_defaults_to_l2(self):
        assert classify_event_level("unknown_custom") == ObservabilityLevel.L2_INTERPRET

    def test_trace_event_to_dict_includes_level(self):
        evt = TraceEvent(kind=TraceEventKind.RUN_START)
        d = evt.to_dict()
        assert d["observability_level"] == "L1"

    def test_l3_event_to_dict(self):
        evt = TraceEvent(kind=TraceEventKind.COGNITIVE_ASSESSMENT, data={"type": "failure_attribution"})
        d = evt.to_dict()
        assert d["observability_level"] == "L3"

    def test_enum_values(self):
        assert ObservabilityLevel.L1_OBSERVE.value == "L1"
        assert ObservabilityLevel.L2_INTERPRET.value == "L2"
        assert ObservabilityLevel.L3_COGNITIVE.value == "L3"


# ===================================================================
# GV7 — Routed observability export policy
# ===================================================================

from mas.runtime.plugins.observability_router import (
    ExportPolicy,
    ExportRule,
    ObservabilityRouter,
    RetentionClass,
    RoutingSink,
    Sensitivity,
)


class TestExportPolicy:
    """ExportPolicy rule matching."""

    def test_default_policy_routes_l1_to_platform(self):
        policy = ExportPolicy.default()
        evt = TraceEvent(kind=TraceEventKind.RUN_START)
        rule = policy.match(evt)
        assert rule is not None
        assert rule.sink == RoutingSink.PLATFORM

    def test_default_policy_routes_l2_to_specialist(self):
        policy = ExportPolicy.default()
        evt = TraceEvent(kind=TraceEventKind.CONTEXT_ASSEMBLED)
        rule = policy.match(evt)
        assert rule is not None
        assert rule.sink == RoutingSink.SPECIALIST

    def test_default_policy_routes_l3_to_local(self):
        policy = ExportPolicy.default()
        evt = TraceEvent(kind=TraceEventKind.COGNITIVE_ASSESSMENT)
        rule = policy.match(evt)
        assert rule is not None
        assert rule.sink == RoutingSink.LOCAL

    def test_governance_events_to_specialist(self):
        policy = ExportPolicy.default()
        evt = TraceEvent(kind=TraceEventKind.GOVERNANCE_CHECK)
        rule = policy.match(evt)
        assert rule is not None
        assert rule.sink == RoutingSink.SPECIALIST
        assert rule.consumer == "guardrail"

    def test_custom_policy(self):
        policy = ExportPolicy(rules=[
            ExportRule(kind_prefix="tool_", sink=RoutingSink.PLATFORM),
            ExportRule(sink=RoutingSink.LOCAL),  # catch-all
        ])
        tool_evt = TraceEvent(kind=TraceEventKind.TOOL_CALL_START)
        assert policy.match(tool_evt).sink == RoutingSink.PLATFORM
        other_evt = TraceEvent(kind=TraceEventKind.RUN_START)
        assert policy.match(other_evt).sink == RoutingSink.LOCAL

    def test_no_match_returns_none(self):
        policy = ExportPolicy(rules=[
            ExportRule(kind_prefix="xyz_only", sink=RoutingSink.PLATFORM),
        ])
        evt = TraceEvent(kind=TraceEventKind.RUN_START)
        assert policy.match(evt) is None


class TestObservabilityRouter:
    """ObservabilityRouter routing and dispatch."""

    def test_route_sets_routing_on_event(self):
        router = ObservabilityRouter()
        evt = TraceEvent(kind=TraceEventKind.RUN_START)
        routing = router.route(evt)
        assert routing["sink"] == "platform"
        assert evt.routing == routing

    def test_route_dispatches_to_sink(self):
        dispatched = []
        sinks = {RoutingSink.PLATFORM: lambda d: dispatched.append(d)}
        router = ObservabilityRouter(sinks=sinks)
        evt = TraceEvent(kind=TraceEventKind.RUN_START)
        router.route(evt)
        assert len(dispatched) == 1
        assert dispatched[0]["kind"] == "run_start"

    def test_route_batch(self):
        router = ObservabilityRouter()
        events = [
            TraceEvent(kind=TraceEventKind.RUN_START),
            TraceEvent(kind=TraceEventKind.CONTEXT_ASSEMBLED),
            TraceEvent(kind=TraceEventKind.COGNITIVE_ASSESSMENT),
        ]
        results = router.route_batch(events)
        assert len(results) == 3
        assert results[0]["sink"] == "platform"
        assert results[1]["sink"] == "specialist"
        assert results[2]["sink"] == "local"

    def test_routed_log_audit_trail(self):
        router = ObservabilityRouter()
        for kind in [TraceEventKind.RUN_START, TraceEventKind.ERROR]:
            router.route(TraceEvent(kind=kind))
        log = router.routed_log
        assert len(log) == 2
        assert all("event_id" in entry for entry in log)

    def test_summary_counts_by_sink(self):
        router = ObservabilityRouter()
        router.route(TraceEvent(kind=TraceEventKind.RUN_START))        # platform
        router.route(TraceEvent(kind=TraceEventKind.CONTEXT_ASSEMBLED))  # specialist
        router.route(TraceEvent(kind=TraceEventKind.COGNITIVE_ASSESSMENT))  # local
        s = router.summary()
        assert s["total_routed"] == 3
        assert s["by_sink"]["platform"] == 1
        assert s["by_sink"]["specialist"] == 1
        assert s["by_sink"]["local"] == 1

    def test_no_sink_handler_still_classifies(self):
        router = ObservabilityRouter()
        evt = TraceEvent(kind=TraceEventKind.RUN_START)
        routing = router.route(evt)
        assert routing["observability_level"] == "L1"

    def test_unmatched_event_defaults_to_local(self):
        policy = ExportPolicy(rules=[
            ExportRule(kind_prefix="xyz_", sink=RoutingSink.PLATFORM),
        ])
        router = ObservabilityRouter(policy=policy)
        evt = TraceEvent(kind=TraceEventKind.RUN_START)
        routing = router.route(evt)
        assert routing["sink"] == "local"

    def test_sensitivity_propagated(self):
        policy = ExportPolicy(rules=[
            ExportRule(
                kind_prefix="llm_",
                sink=RoutingSink.LOCAL,
                sensitivity=Sensitivity.SENSITIVE,
            ),
            ExportRule(sink=RoutingSink.PLATFORM),
        ])
        router = ObservabilityRouter(policy=policy)
        evt = TraceEvent(kind=TraceEventKind.LLM_CALL_START)
        routing = router.route(evt)
        assert routing["sensitivity"] == "sensitive"
        assert routing["sink"] == "local"

    def test_retention_class_propagated(self):
        policy = ExportPolicy(rules=[
            ExportRule(
                kind_prefix="error",
                sink=RoutingSink.SPECIALIST,
                retention=RetentionClass.INCIDENT,
            ),
            ExportRule(sink=RoutingSink.LOCAL),
        ])
        router = ObservabilityRouter(policy=policy)
        evt = TraceEvent(kind=TraceEventKind.ERROR)
        routing = router.route(evt)
        assert routing["retention_class"] == "incident"


# ===================================================================
# E3 — Provider/inference isolation
# ===================================================================

from mas.runtime.plugins.inference_isolation import (
    InferenceDecision,
    InferenceIsolationPlugin,
    InferencePolicy,
    InferenceRoute,
    InferenceViolation,
)


class TestInferencePolicy:
    """InferencePolicy matching and factory methods."""

    def test_permissive_matches_any(self):
        policy = InferencePolicy.permissive()
        route = policy.match("gpt-4o")
        assert route is not None
        assert route.allowed

    def test_prefix_matching(self):
        policy = InferencePolicy(routes=[
            InferenceRoute(model_pattern="gpt-", provider="openai", allowed=True),
            InferenceRoute(model_pattern="claude-", provider="anthropic", allowed=True),
            InferenceRoute(model_pattern="*", provider="blocked", allowed=False),
        ])
        assert policy.match("gpt-4o").provider == "openai"
        assert policy.match("claude-3-opus").provider == "anthropic"
        assert policy.match("llama-3").provider == "blocked"
        assert not policy.match("llama-3").allowed

    def test_no_match_returns_none(self):
        policy = InferencePolicy(routes=[
            InferenceRoute(model_pattern="gpt-", provider="openai"),
        ])
        assert policy.match("claude-3") is None

    def test_restricted_factory(self):
        policy = InferencePolicy.restricted(["openai", "anthropic"])
        assert len(policy.routes) == 3  # 2 allowed + 1 blocked catch-all


class TestInferenceIsolationPlugin:
    """InferenceIsolationPlugin hook behavior."""

    def test_permissive_allows_all(self):
        plugin = InferenceIsolationPlugin()
        result = plugin.on_pre_llm_call({"model": "gpt-4o", "messages": []})
        assert result["model"] == "gpt-4o"
        assert len(plugin.decisions) == 1
        assert plugin.decisions[0].allowed

    def test_blocked_model_raises(self):
        policy = InferencePolicy(
            routes=[
                InferenceRoute(model_pattern="gpt-", provider="openai", allowed=True),
                InferenceRoute(model_pattern="*", provider="blocked", allowed=False, reason="policy"),
            ],
            on_violation="raise",
        )
        plugin = InferenceIsolationPlugin(policy=policy)
        with pytest.raises(InferenceViolation, match="policy"):
            plugin.on_pre_llm_call({"model": "llama-3", "messages": []})

    def test_blocked_model_warns_by_default(self):
        policy = InferencePolicy(
            routes=[
                InferenceRoute(model_pattern="*", provider="blocked", allowed=False),
            ],
            on_violation="warn",
        )
        plugin = InferenceIsolationPlugin(policy=policy)
        result = plugin.on_pre_llm_call({"model": "gpt-4o", "messages": []})
        assert result["model"] == "gpt-4o"  # not rewritten
        assert plugin.blocked_count == 1

    def test_rewrite_on_violation(self):
        policy = InferencePolicy(
            routes=[
                InferenceRoute(model_pattern="gpt-", provider="openai", allowed=True, api_base="http://proxy:8080"),
                InferenceRoute(model_pattern="*", provider="blocked", allowed=False),
            ],
            on_violation="rewrite",
        )
        plugin = InferenceIsolationPlugin(policy=policy)
        result = plugin.on_pre_llm_call({"model": "llama-3", "messages": []})
        # Should be rewritten to fallback
        assert plugin.decisions[-1].rewritten_model is not None

    def test_api_base_override(self):
        policy = InferencePolicy(routes=[
            InferenceRoute(
                model_pattern="gpt-",
                provider="openai",
                allowed=True,
                api_base="http://internal-proxy:9090/v1",
            ),
        ])
        plugin = InferenceIsolationPlugin(policy=policy)
        result = plugin.on_pre_llm_call({"model": "gpt-4o", "messages": []})
        assert result["api_base"] == "http://internal-proxy:9090/v1"

    def test_no_route_uses_default(self):
        policy = InferencePolicy(
            routes=[InferenceRoute(model_pattern="gpt-", provider="openai")],
            default_provider="fallback",
        )
        plugin = InferenceIsolationPlugin(policy=policy)
        plugin.on_pre_llm_call({"model": "claude-3", "messages": []})
        assert plugin.decisions[-1].provider == "fallback"
        assert plugin.decisions[-1].reason == "default_route"

    def test_summary(self):
        plugin = InferenceIsolationPlugin()
        plugin.on_pre_llm_call({"model": "gpt-4o", "messages": []})
        plugin.on_pre_llm_call({"model": "gpt-4o-mini", "messages": []})
        s = plugin.summary()
        assert s["total_calls"] == 2
        assert s["blocked"] == 0

    def test_decision_log_accumulates(self):
        plugin = InferenceIsolationPlugin()
        for _ in range(5):
            plugin.on_pre_llm_call({"model": "gpt-4", "messages": []})
        assert len(plugin.decisions) == 5

    def test_empty_model_handled(self):
        plugin = InferenceIsolationPlugin()
        result = plugin.on_pre_llm_call({"messages": []})
        assert len(plugin.decisions) == 1

"""Exhaustive coverage matrix for IoapObservePlugin ↔ Contracts ↔ SDK features.

Two complementary axes:

Axis 1 — SDK feature → contract providing it
    Every observe SDK capability (span hierarchy, metrics, linking, routing
    events, …) must map back to at least one contract from
    ``mas.runtime.contracts``.  A missing mapping means a feature was added
    to the SDK without defining how the runtime provides it.

Axis 2 — standard hooks → plugin handler
    Every hook in ``STANDARD_HOOKS`` is classified as:
    - **covered**: IoapObservePlugin has a handler (on_{hook_name})
    - **not-applicable**: the hook is NOT an observability concern (e.g.
      ``collect_tools``, ``execute_tool``); the plugin correctly ignores it.
    - **expected-not-implemented**: the hook IS an observability concern but
      the plugin does not yet cover it.  These are tracked explicitly so new
      coverage shrinks this set over time.

Both axes are tested as frozen sets.  Adding a hook or SDK feature without
updating these sets triggers a test failure, forcing a conscious decision.
"""

from __future__ import annotations

import inspect
import pytest

from mas.runtime.core.hooks import STANDARD_HOOKS
from mas.runtime.plugins.ioa_observe_plugin import IoapObservePlugin


# ═══════════════════════════════════════════════════════════════════════════
# Axis 1 — SDK feature → contract mapping
# ═══════════════════════════════════════════════════════════════════════════
#
# Each entry documents one observe SDK feature and the contract(s) that
# provide it.  ``contract_ids`` is the set of contract_id strings from
# ``mas.runtime.contracts``.  ``plugin_method`` is the IoapObservePlugin
# method that emits the corresponding span/event.
#
# When a new SDK feature is added, a row must be appended here AND the
# corresponding contract / plugin method must be wired.

SDK_FEATURE_MAP: list[dict] = [
    # ── Span hierarchy ──────────────────────────────────────────────────
    {
        "feature": "WORKFLOW span (root, entry-agent only)",
        "sdk_entity": "ObserveSpanKindValues.WORKFLOW",
        "contract_ids": {"main_loop"},
        "plugin_method": "on_pre_execution",
        "notes": "Opened in on_pre_execution when is_entry_agent=True",
    },
    {
        "feature": "AGENT span (one per agent invocation)",
        "sdk_entity": "ObserveSpanKindValues.AGENT",
        "contract_ids": set(),  # execution lifecycle, not a specific contract
        "plugin_method": "on_pre_execution",
        "notes": "Every agent gets an AGENT span; closed in on_post_execution",
    },
    {
        "feature": "TOOL span (one per tool call)",
        "sdk_entity": "ObserveSpanKindValues.TOOL",
        "contract_ids": {"tool"},
        "plugin_method": "on_pre_tool_call",
        "notes": "Uses entity_path from tool_name; closed in on_post_tool_call",
    },
    # ── Agent linking ───────────────────────────────────────────────────
    {
        "feature": "Agent handoff Link (agent_handoff)",
        "sdk_entity": "OTel Link(link.type=agent_handoff)",
        "contract_ids": {"delegation"},
        "plugin_method": "on_pre_execution",
        "notes": "Links consecutive AGENT spans via class-level session state",
    },
    {
        "feature": "Orchestrator Link (langgraph_compat_links)",
        "sdk_entity": "OTel Link(link.type=orchestrator_invoked)",
        "contract_ids": {"delegation"},
        "plugin_method": "on_pre_execution",
        "notes": "Optional back-link from sub-agent → orchestrator span",
    },
    # ── Routing ─────────────────────────────────────────────────────────
    {
        "feature": "Routing span (delegation topology)",
        "sdk_entity": "{source}.routing span",
        "contract_ids": {"delegation"},
        "plugin_method": "on_pre_agent_communication",
        "notes": "emit_routing_events=True; reads AgentCommunicationEvent",
    },
    # ── LLM enrichment ──────────────────────────────────────────────────
    {
        "feature": "LLM call pre-event (design pattern, cycle)",
        "sdk_entity": "agent_span.add_event(llm_call_pre)",
        "contract_ids": {"model_access"},
        "plugin_method": "on_pre_llm_call",
        "notes": "Enriches auto-instrumented gen_ai.* span with MAS metadata",
    },
    {
        "feature": "LLM call post-event (model, usage, compaction)",
        "sdk_entity": "agent_span.add_event(llm_call_post)",
        "contract_ids": {"model_access"},
        "plugin_method": "on_post_llm_call",
        "notes": "Records actual model used, token usage, compaction flag",
    },
    # ── Memory ──────────────────────────────────────────────────────────
    {
        "feature": "Memory store span",
        "sdk_entity": "memory_store span (OBSERVE_SPAN_KIND=memory)",
        "contract_ids": {"memory"},
        "plugin_method": "on_pre_memory_store",
        "notes": "Child of AGENT span; records memory_type, source",
    },
    {
        "feature": "Memory read span",
        "sdk_entity": "memory_read span (OBSERVE_SPAN_KIND=memory)",
        "contract_ids": {"memory"},
        "plugin_method": "on_pre_memory_read",
        "notes": "Child of AGENT span; records query, result_count",
    },
    # ── Network ─────────────────────────────────────────────────────────
    {
        "feature": "Network call span",
        "sdk_entity": "network_call span (OBSERVE_SPAN_KIND=network)",
        "contract_ids": set(),  # no dedicated contract; SensorContract is closest
        "plugin_method": "on_pre_network_call",
        "notes": "Generic HTTP/API call; no specific contract (sensor is inbound)",
    },
    # ── Skills ──────────────────────────────────────────────────────────
    {
        "feature": "Skill execution span",
        "sdk_entity": "{skill_name}.skill span (OBSERVE_SPAN_KIND=skill)",
        "contract_ids": set(),  # skills are a higher-level abstraction
        "plugin_method": "on_pre_skill_execution",
        "notes": "Child of AGENT span; skill system is above single contracts",
    },
    # ── State ───────────────────────────────────────────────────────────
    {
        "feature": "Agent state update events",
        "sdk_entity": "agent_span.add_event(state_update_{start,end})",
        "contract_ids": {"session"},
        "plugin_method": "on_pre_agent_state_update",
        "notes": "Records field being updated; post handler closes event",
    },
    # ── User I/O ────────────────────────────────────────────────────────
    {
        "feature": "User output attribute capture",
        "sdk_entity": "OBSERVE_ENTITY_OUTPUT on agent span",
        "contract_ids": set(),  # user I/O is cross-cutting
        "plugin_method": "on_user_output",
        "notes": "Captures output attribute; post_execution is authoritative closer",
    },
    {
        "feature": "User input event",
        "sdk_entity": "agent_span.add_event(user_input)",
        "contract_ids": set(),  # user I/O is cross-cutting
        "plugin_method": "on_user_input",
        "notes": "Records user input text (trace_content controlled)",
    },
    # ── Governance ──────────────────────────────────────────────────────
    {
        "feature": "Governance event (deny/approve)",
        "sdk_entity": "agent_span.add_event(governance_event)",
        "contract_ids": {"budget", "sandbox", "tbac"},
        "plugin_method": "emit_governance_event",
        "notes": "Called by governance contracts before PolicyViolation",
    },
    # ── Context provenance ──────────────────────────────────────────────
    {
        "feature": "Context contribution event (L4 provenance)",
        "sdk_entity": "agent_span.add_event(context_contribution)",
        "contract_ids": {"context"},
        "plugin_method": "emit_context_contribution",
        "notes": "Records source, mechanism, token_count per context part",
    },
    # ── Parallel orchestration ──────────────────────────────────────────
    {
        "feature": "Parallel group boundary event (L5)",
        "sdk_entity": "agent_span.add_event(parallel_group_{start,end})",
        "contract_ids": {"main_loop"},
        "plugin_method": "emit_parallel_group",
        "notes": "Records group_id, agent_ids for parallel dispatch",
    },
    # ── Context management ──────────────────────────────────────────────
    {
        "feature": "Context management event (L4/L5)",
        "sdk_entity": "agent_span.add_event(context_management)",
        "contract_ids": {"context"},
        "plugin_method": "emit_context_management",
        "notes": "Records compression, paging, injection operations",
    },
    # ── Metrics ─────────────────────────────────────────────────────────
    {
        "feature": "gen_ai.ioa.agent.availability metric",
        "sdk_entity": "agent_availability.record_agent_activity",
        "contract_ids": set(),  # cross-cutting runtime metric
        "plugin_method": "on_pre_execution",
        "notes": "Recorded in both on_pre_execution and _close_agent_span",
    },
    {
        "feature": "gen_ai.ioa.tool.call_count metric",
        "sdk_entity": "tool_call_tracker.record_tool_call",
        "contract_ids": {"tool"},
        "plugin_method": "on_post_tool_call",
        "notes": "Incremented after each tool call completes",
    },
    {
        "feature": "gen_ai.ioa.agent.connection_reliability metric",
        "sdk_entity": "connection_tracker",
        "contract_ids": {"delegation"},
        "plugin_method": None,
        "notes": "SDK exposes tracker; plugin does not yet emit — EXPECTED GAP",
    },
    {
        "feature": "gen_ai.ioa.agent.interpretation_score metric",
        "sdk_entity": "interpretation_score tracker",
        "contract_ids": set(),
        "plugin_method": None,
        "notes": "SDK exposes tracker; plugin does not yet emit — EXPECTED GAP",
    },
    # ── File export ─────────────────────────────────────────────────────
    {
        "feature": "JSONLine file export",
        "sdk_entity": "_JSONLineSpanExporter",
        "contract_ids": {"recorder"},
        "plugin_method": "__init__",
        "notes": "file_export_path adds SimpleSpanProcessor to OTel provider",
    },
    {
        "feature": "InMemorySpanExporter (test/pipeline)",
        "sdk_entity": "InMemorySpanExporter",
        "contract_ids": {"recorder"},
        "plugin_method": "__init__",
        "notes": "Attached externally for testing and MCE pipeline",
    },
    # ── S1/S2 self-describing graph IDs ─────────────────────────────────
    {
        "feature": "Self-describing call_id / parent_call_id (S1/S2)",
        "sdk_entity": "ioa_observe.call_id, ioa_observe.parent_call_id",
        "contract_ids": set(),  # structural enrichment, no specific contract
        "plugin_method": "on_pre_execution",
        "notes": "UUID(int=span_id) on AGENT and TOOL spans; enables RT KG",
    },
    # ── Trace content control ───────────────────────────────────────────
    {
        "feature": "OBSERVE_TRACE_CONTENT suppression",
        "sdk_entity": "trace_content=False",
        "contract_ids": set(),  # privacy control, cross-cutting
        "plugin_method": "__init__",
        "notes": "Constructor param; suppresses input/output attribute capture",
    },
]


class TestAxis1_SDKFeatureToContract:
    """Every SDK feature must map to a known contract and plugin method."""

    def test_all_features_have_plugin_method_or_expected_gap(self):
        """Each SDK feature either has a plugin_method or is an EXPECTED GAP."""
        for entry in SDK_FEATURE_MAP:
            method = entry["plugin_method"]
            if method is None:
                assert "EXPECTED GAP" in entry["notes"], (
                    f"SDK feature '{entry['feature']}' has no plugin_method "
                    f"and is not marked as EXPECTED GAP"
                )
            else:
                # Verify the method actually exists on the plugin class
                assert hasattr(IoapObservePlugin, method) or method == "__init__", (
                    f"SDK feature '{entry['feature']}' references "
                    f"plugin_method='{method}' which does not exist on "
                    f"IoapObservePlugin"
                )

    def test_contract_ids_are_valid(self):
        """All referenced contract_ids must be registered or planned."""
        from mas.runtime.contracts.base import ContractRegistry

        all_known = set(ContractRegistry._registry.keys()) | PLANNED_CONTRACTS
        for entry in SDK_FEATURE_MAP:
            for cid in entry["contract_ids"]:
                assert cid in all_known, (
                    f"SDK feature '{entry['feature']}' references contract_id "
                    f"'{cid}' which is neither registered nor in "
                    f"PLANNED_CONTRACTS. Known: {sorted(all_known)}"
                )

    def test_no_duplicate_features(self):
        """Feature names must be unique."""
        names = [e["feature"] for e in SDK_FEATURE_MAP]
        assert len(names) == len(set(names)), (
            f"Duplicate feature names: "
            f"{[n for n in names if names.count(n) > 1]}"
        )

    @pytest.mark.parametrize(
        "entry",
        SDK_FEATURE_MAP,
        ids=[e["feature"] for e in SDK_FEATURE_MAP],
    )
    def test_sdk_feature_entry_is_complete(self, entry):
        """Each SDK feature entry has all required keys."""
        required_keys = {"feature", "sdk_entity", "contract_ids", "plugin_method", "notes"}
        assert required_keys <= set(entry.keys()), (
            f"Missing keys in '{entry.get('feature', '?')}': "
            f"{required_keys - set(entry.keys())}"
        )


# ═══════════════════════════════════════════════════════════════════════════
# Axis 2 — STANDARD_HOOKS → IoapObservePlugin coverage
# ═══════════════════════════════════════════════════════════════════════════
#
# Classify every hook from mas.runtime.core.hooks.STANDARD_HOOKS as:
#   covered              — the plugin has on_{hook_name}
#   not_applicable       — NOT an observability concern (data-plane, collection)
#   expected_uncovered   — IS observability-relevant but NOT YET implemented
#
# The union of these three sets must equal STANDARD_HOOKS.keys().
# Adding a new hook without updating one of these sets fails the test.

# Hooks the plugin handles (has an on_{name} method):
COVERED_HOOKS: frozenset[str] = frozenset({
    "pre_execution",
    "post_execution",
    "pre_llm_call",
    "post_llm_call",
    "pre_tool_call",
    "post_tool_call",
    "pre_memory_store",
    "post_memory_store",
    "pre_memory_read",
    "post_memory_read",
    "pre_network_call",
    "post_network_call",
    "pre_skill_execution",
    "post_skill_execution",
    "pre_agent_communication",
    "pre_agent_state_update",
    "post_agent_state_update",
    "user_input",
    "user_output",
})

# Hooks that are NOT observability concerns — the plugin correctly ignores them.
# These are data-plane / collection / modification hooks that serve other plugins.
NOT_APPLICABLE_HOOKS: frozenset[str] = frozenset({
    "collect_tools",         # ToolContract aggregation (returns tool list)
    "execute_tool",          # ToolContract dispatch (runs a tool)
    "collect_models",        # ModelAccessContract aggregation
    "collect_context",       # ContextContract aggregation
    "pre_context_assembly",  # modification hook for context assembler
    "pre_prompt_build",      # modification hook for prompt builder
    "post_prompt_build",     # modification hook for prompt builder
    "skills_check",          # skill availability check (returns boolean)
})

# Hooks that ARE observability-relevant but the plugin does NOT yet cover.
# As observe SDK expands, entries move from here to COVERED_HOOKS.
EXPECTED_UNCOVERED_HOOKS: frozenset[str] = frozenset({
    "post_context_assembly",    # could record assembled context stats
    "post_agent_communication", # could record delegation result/latency
    "pre_agent_action",         # Action Plane boundary (agent→infra)
    "post_agent_action",        # Action Plane boundary (agent→infra)
    "object_model_event",       # KG update events
    "tool_event",               # streaming tool events
    "pre_evolution",            # L8 evolution hooks
    "post_evolution",           # L8 evolution hooks
})


class TestAxis2_HookCoverage:
    """Every standard hook is classified as covered, N/A, or expected-uncovered."""

    def test_classification_is_exhaustive(self):
        """The union of all three sets equals STANDARD_HOOKS."""
        classified = COVERED_HOOKS | NOT_APPLICABLE_HOOKS | EXPECTED_UNCOVERED_HOOKS
        all_hooks = frozenset(STANDARD_HOOKS.keys())

        missing = all_hooks - classified
        extra = classified - all_hooks

        assert not missing, (
            f"Hooks in STANDARD_HOOKS but not classified: {sorted(missing)}\n"
            f"Add them to COVERED_HOOKS, NOT_APPLICABLE_HOOKS, or "
            f"EXPECTED_UNCOVERED_HOOKS in test_ioa_observe_coverage.py"
        )
        assert not extra, (
            f"Hooks in classification but not in STANDARD_HOOKS: {sorted(extra)}\n"
            f"A hook was removed from the bus — update test sets."
        )

    def test_no_overlap_between_sets(self):
        """The three hook sets are disjoint."""
        c_na = COVERED_HOOKS & NOT_APPLICABLE_HOOKS
        c_eu = COVERED_HOOKS & EXPECTED_UNCOVERED_HOOKS
        na_eu = NOT_APPLICABLE_HOOKS & EXPECTED_UNCOVERED_HOOKS

        assert not c_na, f"In both COVERED and NOT_APPLICABLE: {c_na}"
        assert not c_eu, f"In both COVERED and EXPECTED_UNCOVERED: {c_eu}"
        assert not na_eu, f"In both NOT_APPLICABLE and EXPECTED_UNCOVERED: {na_eu}"

    def test_covered_hooks_have_handler(self):
        """Each hook in COVERED_HOOKS maps to an actual method on the plugin."""
        for hook_name in sorted(COVERED_HOOKS):
            method_name = f"on_{hook_name}"
            assert hasattr(IoapObservePlugin, method_name), (
                f"Hook '{hook_name}' is classified as COVERED but "
                f"IoapObservePlugin has no '{method_name}' method"
            )

    def test_expected_uncovered_have_no_handler(self):
        """Hooks in EXPECTED_UNCOVERED must NOT have a handler yet.

        If a handler is added, move the hook to COVERED_HOOKS.
        """
        for hook_name in sorted(EXPECTED_UNCOVERED_HOOKS):
            method_name = f"on_{hook_name}"
            if hasattr(IoapObservePlugin, method_name):
                pytest.fail(
                    f"Hook '{hook_name}' now has handler '{method_name}' on "
                    f"IoapObservePlugin — move it from EXPECTED_UNCOVERED_HOOKS "
                    f"to COVERED_HOOKS in test_ioa_observe_coverage.py"
                )


# ═══════════════════════════════════════════════════════════════════════════
# Axis 3 — Contract → plugin coverage
# ═══════════════════════════════════════════════════════════════════════════
#
# For each contract in the taxonomy, classify whether the observe plugin
# emits OTel telemetry for operations on that contract.

# Contract IDs used in SDK_FEATURE_MAP that are not yet registered as
# ContractBase subclasses.  These represent architectural concerns that are
# either implicit in the runtime or planned for future contract extraction.
# Adding a real contract for one of these moves it out of PLANNED into the
# registered coverage sets below.
PLANNED_CONTRACTS: frozenset[str] = frozenset({
    "delegation",     # agent handoff + routing topology (implicit in mainloop)
    "context",        # context assembly provenance (implicit in mainloop)
    "session",        # agent state management (implicit in mainloop)
    "recorder",       # span export / recording (built into observe plugin)
})

# Registered contracts for which the plugin emits spans/events:
CONTRACTS_WITH_OBSERVE_COVERAGE: frozenset[str] = frozenset({
    "tool",           # TOOL spans via on_pre/post_tool_call
    "memory",         # memory_store/memory_read spans
    "model_access",   # LLM pre/post events on agent span
    "budget",         # governance events via emit_governance_event
    "sandbox",        # governance events via emit_governance_event
    "tbac",           # governance events via emit_governance_event
    "main_loop",      # WORKFLOW span (entry agent), parallel_group events
})

# Registered contracts that are NOT yet covered (expected — observe SDK scope
# drives this):
CONTRACTS_WITHOUT_OBSERVE_COVERAGE: frozenset[str] = frozenset({
    "prompt",           # prompt template fetching — no span yet
    "routing",          # governance edge policy (ROADMAP F2)
    "gateway",          # channel management — no span yet
    "evolution",        # L8 self-modification — no span yet
    "surface",          # surface adapters — no span yet
})


class TestAxis3_ContractCoverage:
    """Every registered contract is classified as covered or expected-uncovered."""

    def test_classification_is_exhaustive(self):
        """All registered contracts are in exactly one set."""
        from mas.runtime.contracts.base import ContractRegistry

        all_registered = frozenset(ContractRegistry._registry.keys())
        classified = CONTRACTS_WITH_OBSERVE_COVERAGE | CONTRACTS_WITHOUT_OBSERVE_COVERAGE

        missing = all_registered - classified
        extra = classified - all_registered

        assert not missing, (
            f"Contracts in registry but not classified: {sorted(missing)}\n"
            f"Add them to CONTRACTS_WITH_OBSERVE_COVERAGE or "
            f"CONTRACTS_WITHOUT_OBSERVE_COVERAGE in test_ioa_observe_coverage.py"
        )
        assert not extra, (
            f"Contracts classified but not in registry: {sorted(extra)}\n"
            f"A contract was removed — update test sets."
        )

    def test_no_overlap(self):
        """Coverage sets are disjoint."""
        overlap = CONTRACTS_WITH_OBSERVE_COVERAGE & CONTRACTS_WITHOUT_OBSERVE_COVERAGE
        assert not overlap, f"In both covered and uncovered: {overlap}"

    def test_covered_contracts_have_sdk_feature(self):
        """Each covered contract appears in at least one SDK_FEATURE_MAP entry."""
        all_referenced = set()
        for entry in SDK_FEATURE_MAP:
            all_referenced.update(entry["contract_ids"])

        # Both registered-covered and planned contracts should appear in the map
        for cid in sorted(CONTRACTS_WITH_OBSERVE_COVERAGE | PLANNED_CONTRACTS):
            assert cid in all_referenced, (
                f"Contract '{cid}' is in CONTRACTS_WITH_OBSERVE_COVERAGE or "
                f"PLANNED_CONTRACTS but no SDK_FEATURE_MAP entry references it"
            )


# ═══════════════════════════════════════════════════════════════════════════
# Axis 4 — Plugin method inventory (structural)
# ═══════════════════════════════════════════════════════════════════════════
#
# Verify the plugin's public methods are accounted for.  This catches
# methods that are added to the class but not wired into any of the above
# axes.

# All public on_* and emit_* methods expected on the plugin:
EXPECTED_PUBLIC_METHODS: frozenset[str] = frozenset({
    # Hook handlers:
    "on_pre_execution",
    "on_post_execution",
    "on_pre_llm_call",
    "on_post_llm_call",
    "on_pre_tool_call",
    "on_post_tool_call",
    "on_pre_memory_store",
    "on_post_memory_store",
    "on_pre_memory_read",
    "on_post_memory_read",
    "on_pre_network_call",
    "on_post_network_call",
    "on_pre_skill_execution",
    "on_post_skill_execution",
    "on_pre_agent_communication",
    "on_pre_agent_state_update",
    "on_post_agent_state_update",
    "on_user_input",
    "on_user_output",
    # Explicit emit methods:
    "emit_governance_event",
    "emit_context_contribution",
    "emit_parallel_group",
    "emit_context_management",
})


class TestAxis4_PluginMethodInventory:
    """Plugin public methods match the known inventory."""

    def test_no_unknown_public_methods(self):
        """All on_* and emit_* methods are accounted for."""
        actual_methods = set()
        for name, method in inspect.getmembers(IoapObservePlugin, predicate=inspect.isfunction):
            if name.startswith("on_") or name.startswith("emit_"):
                actual_methods.add(name)

        unexpected = actual_methods - EXPECTED_PUBLIC_METHODS
        assert not unexpected, (
            f"New public methods on IoapObservePlugin not in EXPECTED_PUBLIC_METHODS: "
            f"{sorted(unexpected)}\n"
            f"Add them to EXPECTED_PUBLIC_METHODS and wire into the coverage axes."
        )

    def test_no_stale_expected_methods(self):
        """All EXPECTED_PUBLIC_METHODS actually exist on the class."""
        actual_methods = {
            name for name, _ in inspect.getmembers(
                IoapObservePlugin, predicate=inspect.isfunction
            )
        }
        stale = EXPECTED_PUBLIC_METHODS - actual_methods
        assert not stale, (
            f"Methods in EXPECTED_PUBLIC_METHODS but not on IoapObservePlugin: "
            f"{sorted(stale)}\n"
            f"Remove them from EXPECTED_PUBLIC_METHODS."
        )


# ═══════════════════════════════════════════════════════════════════════════
# Axis 5 — Graceful no-op when SDK unavailable
# ═══════════════════════════════════════════════════════════════════════════

class TestAxis5_GracefulNoOp:
    """Plugin must not crash when ioa_observe SDK is not installed."""

    def test_no_op_when_no_endpoint(self):
        """Plugin without endpoint should be a silent no-op."""
        plugin = IoapObservePlugin(app_name="test", endpoint=None)
        assert not plugin._available

        # All hooks should be callable without error
        plugin.on_pre_execution(data={}, agent_id="a", run_id="r")
        plugin.on_post_execution(data={}, agent_id="a")
        plugin.on_pre_llm_call(data={})
        plugin.on_post_llm_call(data={})
        plugin.on_pre_tool_call(data={}, tool_name="t")
        plugin.on_post_tool_call(data={}, tool_name="t")
        plugin.on_pre_memory_store(data={})
        plugin.on_post_memory_store(data={})
        plugin.on_pre_memory_read(data={})
        plugin.on_post_memory_read(data={})
        plugin.on_pre_network_call(data={})
        plugin.on_post_network_call(data={})
        plugin.on_pre_skill_execution(data={})
        plugin.on_post_skill_execution(data={})
        plugin.on_pre_agent_communication(data={})
        plugin.on_pre_agent_state_update(data={})
        plugin.on_post_agent_state_update(data={})
        plugin.on_user_input(data="hello")
        plugin.on_user_output(data="world")
        plugin.emit_governance_event("deny", policy_id="p1", reason="test")
        plugin.emit_context_contribution("src", "mech")
        plugin.emit_parallel_group("g1", "start")
        plugin.emit_context_management("compress")

    def test_every_covered_hook_is_noop_safe(self):
        """Systematically call every covered hook method with minimal args."""
        plugin = IoapObservePlugin(app_name="test", endpoint=None)
        for hook_name in sorted(COVERED_HOOKS):
            method = getattr(plugin, f"on_{hook_name}")
            # Call with generic kwargs — should not raise
            method(data={}, agent_id="a", run_id="r", tool_name="t")


# ═══════════════════════════════════════════════════════════════════════════
# Summary report (informational — always passes)
# ═══════════════════════════════════════════════════════════════════════════

class TestCoverageSummary:
    """Print a human-readable coverage summary (not a gate — always passes)."""

    def test_print_summary(self, capsys):
        total_hooks = len(STANDARD_HOOKS)
        covered = len(COVERED_HOOKS)
        na = len(NOT_APPLICABLE_HOOKS)
        uncovered = len(EXPECTED_UNCOVERED_HOOKS)

        from mas.runtime.contracts.base import ContractRegistry
        total_contracts = len(ContractRegistry._registry)
        c_covered = len(CONTRACTS_WITH_OBSERVE_COVERAGE)
        c_uncovered = len(CONTRACTS_WITHOUT_OBSERVE_COVERAGE)
        c_planned = len(PLANNED_CONTRACTS)

        sdk_features = len(SDK_FEATURE_MAP)
        sdk_gaps = sum(1 for e in SDK_FEATURE_MAP if e["plugin_method"] is None)

        print("\n")
        print("=" * 60)
        print("IoapObservePlugin Coverage Summary")
        print("=" * 60)
        print(f"  Standard hooks:     {covered}/{total_hooks} covered "
              f"({na} N/A, {uncovered} expected gaps)")
        print(f"  Contracts:          {c_covered}/{total_contracts} registered-covered "
              f"({c_uncovered} registered-uncovered, {c_planned} planned)")
        print(f"  SDK features:       {sdk_features} mapped "
              f"({sdk_gaps} expected gaps)")
        print(f"  Plugin methods:     {len(EXPECTED_PUBLIC_METHODS)}")
        print("=" * 60)

        if EXPECTED_UNCOVERED_HOOKS:
            print("\n  Hooks awaiting coverage:")
            for h in sorted(EXPECTED_UNCOVERED_HOOKS):
                print(f"    - {h}")

        if CONTRACTS_WITHOUT_OBSERVE_COVERAGE:
            print("\n  Contracts awaiting coverage:")
            for c in sorted(CONTRACTS_WITHOUT_OBSERVE_COVERAGE):
                print(f"    - {c}")
        print()

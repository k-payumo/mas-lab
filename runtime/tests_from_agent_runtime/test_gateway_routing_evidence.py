"""Tests for RoutingContract, GatewayContract, and evidence metadata.

Covers:
- RoutingContract: permissive mode, strict mode, check_route(), filter_delegation_tools()
- GatewayContract + LocalGateway: lifecycle, bindings, routing, arrival policy, cron
- TraceEventKind: new evidence event kinds
"""

import pytest
from mas.runtime.contracts.routing_contract import RoutingContract
from mas.runtime.contracts.gateway_contract import (
    GatewayContract,
    ChannelMessage,
    AgentInfo,
    ArrivalPolicy,
    ChannelBinding,
)
from mas.runtime.plugins.local_gateway import LocalGateway
from mas.runtime.plugins.execution_trace import TraceEventKind, TraceEvent


# ===================================================================
# RoutingContract
# ===================================================================


class TestRoutingContractPermissive:
    """When no edges are declared, all routing is allowed."""

    def test_is_permissive_when_no_edges(self):
        rc = RoutingContract()
        assert rc.is_permissive is True

    def test_is_permissive_when_empty_edges(self):
        rc = RoutingContract(edges={})
        assert rc.is_permissive is True

    def test_check_allows_any_route_in_permissive(self):
        rc = RoutingContract()
        # Should not raise
        rc.check("delegate:a→b", {"source_id": "a", "target_id": "b"})

    def test_check_route_returns_allowed_in_permissive(self):
        rc = RoutingContract()
        decision = rc.check_route("a", "b")
        assert decision["allowed"] is True
        assert "permissive" in decision["reason"]

    def test_allowed_targets_returns_none_in_permissive(self):
        rc = RoutingContract()
        assert rc.allowed_targets("any") is None

    def test_filter_tools_passes_all_in_permissive(self):
        rc = RoutingContract()
        tools = [
            {"name": "delegate_to_sre"},
            {"name": "delegate_to_comms"},
            {"name": "calculator"},
        ]
        filtered = rc.filter_delegation_tools("coordinator", tools)
        assert len(filtered) == 3


class TestRoutingContractStrict:
    """When edges are declared, only declared routes are allowed."""

    def setup_method(self):
        self.rc = RoutingContract(
            edges={
                "coordinator": {"sre", "comms"},
                "sre": set(),  # sre cannot delegate
            }
        )

    def test_is_not_permissive(self):
        assert self.rc.is_permissive is False

    def test_allowed_route_passes(self):
        self.rc.check(
            "delegate:coordinator→sre",
            {"source_id": "coordinator", "target_id": "sre"},
        )

    def test_denied_route_raises_policy_violation(self):
        from mas.runtime.contracts.base import PolicyViolation

        with pytest.raises(PolicyViolation) as exc_info:
            self.rc.check(
                "delegate:sre→comms",
                {"source_id": "sre", "target_id": "comms"},
            )
        assert "sre" in str(exc_info.value)

    def test_check_route_allowed(self):
        d = self.rc.check_route("coordinator", "sre")
        assert d["allowed"] is True
        assert d["source"] == "coordinator"
        assert d["target"] == "sre"

    def test_check_route_denied(self):
        d = self.rc.check_route("sre", "comms")
        assert d["allowed"] is False
        assert "denied" in d["reason"]

    def test_allowed_targets(self):
        targets = self.rc.allowed_targets("coordinator")
        assert targets is not None
        assert "sre" in targets
        assert "comms" in targets

    def test_allowed_targets_empty_for_leaf(self):
        targets = self.rc.allowed_targets("sre")
        assert targets is not None
        assert len(targets) == 0

    def test_allowed_targets_empty_for_unknown(self):
        targets = self.rc.allowed_targets("unknown_agent")
        assert targets is not None
        assert len(targets) == 0

    def test_edges_property(self):
        edges = self.rc.edges
        assert "coordinator" in edges
        assert "sre" in edges

    def test_filter_tools_removes_forbidden(self):
        tools = [
            {"name": "delegate_to_sre"},
            {"name": "delegate_to_comms"},
            {"name": "delegate_to_db"},
            {"name": "calculator"},
        ]
        filtered = self.rc.filter_delegation_tools("coordinator", tools)
        names = [t["name"] for t in filtered]
        assert "delegate_to_sre" in names
        assert "delegate_to_comms" in names
        assert "calculator" in names
        assert "delegate_to_db" not in names

    def test_filter_tools_for_leaf_removes_all_delegates(self):
        tools = [
            {"name": "delegate_to_sre"},
            {"name": "delegate_to_comms"},
            {"name": "calculator"},
        ]
        filtered = self.rc.filter_delegation_tools("sre", tools)
        names = [t["name"] for t in filtered]
        assert "delegate_to_sre" not in names
        assert "delegate_to_comms" not in names
        assert "calculator" in names

    def test_filter_tools_respects_hide_flag(self):
        rc = RoutingContract(
            edges={"sre": set()},
            hide_forbidden_tools=False,
        )
        tools = [{"name": "delegate_to_comms"}, {"name": "calculator"}]
        filtered = rc.filter_delegation_tools("sre", tools)
        assert len(filtered) == 2  # Nothing filtered when hide=False


# ===================================================================
# GatewayContract + LocalGateway
# ===================================================================


class TestLocalGatewayLifecycle:
    """Agent registration, start, stop, list."""

    def test_register_agent(self):
        gw = LocalGateway()
        info = gw.register_agent("agent1", {"model": "gpt-4"})
        assert info.agent_id == "agent1"
        assert info.status == "stopped"

    def test_register_idempotent(self):
        gw = LocalGateway()
        info1 = gw.register_agent("agent1", {"model": "gpt-4"})
        info2 = gw.register_agent("agent1", {"model": "gpt-4"})
        assert info1 is info2

    def test_start_agent(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        info = gw.start_agent("agent1")
        assert info.status == "running"

    def test_start_unregistered_raises(self):
        gw = LocalGateway()
        with pytest.raises(KeyError):
            gw.start_agent("nope")

    def test_stop_agent(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.start_agent("agent1")
        info = gw.stop_agent("agent1")
        assert info.status == "stopped"

    def test_list_agents(self):
        gw = LocalGateway()
        gw.register_agent("a1", {})
        gw.register_agent("a2", {})
        agents = gw.list_agents()
        assert len(agents) == 2
        ids = {a.agent_id for a in agents}
        assert ids == {"a1", "a2"}

    def test_get_agent(self):
        gw = LocalGateway()
        gw.register_agent("a1", {})
        assert gw.get_agent("a1") is not None
        assert gw.get_agent("nope") is None


class TestLocalGatewaySessionBinding:
    """Channel identity → agent session binding."""

    def test_bind_session(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        binding = gw.bind_session("http", "ch1", "user1", "agent1")
        assert binding.agent_id == "agent1"
        assert binding.sender_id == "user1"
        assert binding.session_id  # non-empty

    def test_bind_session_idempotent(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        b1 = gw.bind_session("http", "ch1", "user1", "agent1")
        b2 = gw.bind_session("http", "ch1", "user1", "agent1")
        assert b1 is b2
        assert b1.session_id == b2.session_id

    def test_resolve_binding(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.bind_session("http", "ch1", "user1", "agent1")
        binding = gw.resolve_binding("http", "ch1", "user1")
        assert binding is not None
        assert binding.agent_id == "agent1"

    def test_resolve_binding_not_found(self):
        gw = LocalGateway()
        assert gw.resolve_binding("http", "ch1", "user1") is None

    def test_thread_scoped_binding(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        b1 = gw.bind_session("http", "ch1", "user1", "agent1", thread_id="t1")
        b2 = gw.bind_session("http", "ch1", "user1", "agent1", thread_id="t2")
        assert b1.session_id != b2.session_id

    def test_session_count_updated(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.bind_session("http", "ch1", "user1", "agent1")
        gw.bind_session("http", "ch1", "user2", "agent1")
        info = gw.get_agent("agent1")
        assert info is not None
        assert info.session_count == 2


class TestLocalGatewayRouting:
    """Message routing through the gateway."""

    def test_route_message_no_agents(self):
        gw = LocalGateway()
        msg = ChannelMessage(channel_type="http", sender_id="user1", content="hello")
        result = gw.route_message(msg)
        assert "error" in result

    def test_route_message_auto_binds(self):
        responses = []

        def handler(agent_id, task, session_id):
            responses.append((agent_id, task))
            return f"response from {agent_id}"

        gw = LocalGateway(agent_handler=handler)
        gw.register_agent("agent1", {})
        gw.start_agent("agent1")

        msg = ChannelMessage(
            channel_type="http",
            channel_id="ch1",
            sender_id="user1",
            content="hello",
        )
        result = gw.route_message(msg)
        assert result["response"] == "response from agent1"
        assert result["agent_id"] == "agent1"
        assert len(responses) == 1

    def test_route_message_agent_not_running(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.bind_session("http", "ch1", "user1", "agent1")
        msg = ChannelMessage(
            channel_type="http",
            channel_id="ch1",
            sender_id="user1",
            content="hello",
        )
        result = gw.route_message(msg)
        assert "error" in result

    def test_route_message_handler_exception(self):
        def handler(agent_id, task, session_id):
            raise RuntimeError("boom")

        gw = LocalGateway(agent_handler=handler)
        gw.register_agent("agent1", {})
        gw.start_agent("agent1")

        msg = ChannelMessage(
            channel_type="http",
            channel_id="ch1",
            sender_id="user1",
            content="hello",
        )
        result = gw.route_message(msg)
        assert "error" in result


class TestLocalGatewayArrivalPolicy:
    """Arrival policy management."""

    def test_default_policy_is_queue(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        assert gw.get_arrival_policy("agent1") == ArrivalPolicy.QUEUE

    def test_set_arrival_policy(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.set_arrival_policy("agent1", ArrivalPolicy.REJECT)
        assert gw.get_arrival_policy("agent1") == ArrivalPolicy.REJECT

    def test_custom_default_policy(self):
        gw = LocalGateway(default_arrival_policy=ArrivalPolicy.INTERRUPT)
        gw.register_agent("agent1", {})
        assert gw.get_arrival_policy("agent1") == ArrivalPolicy.INTERRUPT


class TestLocalGatewayCron:
    """Scheduled task management."""

    def test_schedule_task(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        task_id = gw.schedule_task("agent1", "0 * * * *", "heartbeat check")
        assert task_id

    def test_cancel_task(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        task_id = gw.schedule_task("agent1", "0 * * * *", "check")
        assert gw.cancel_task(task_id) is True

    def test_cancel_unknown_task(self):
        gw = LocalGateway()
        assert gw.cancel_task("nonexistent") is False

    def test_list_scheduled_tasks(self):
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.register_agent("agent2", {})
        gw.schedule_task("agent1", "0 * * * *", "task1")
        gw.schedule_task("agent2", "*/5 * * * *", "task2")
        gw.schedule_task("agent1", "0 0 * * *", "task3")

        all_tasks = gw.list_scheduled_tasks()
        assert len(all_tasks) == 3

        agent1_tasks = gw.list_scheduled_tasks(agent_id="agent1")
        assert len(agent1_tasks) == 2


class TestLocalGatewayChannelAdapters:
    """Channel adapter registration."""

    def test_register_adapter(self):
        gw = LocalGateway()
        adapter = object()
        gw.register_channel_adapter("discord", adapter)
        # Smoke test — no error


# ===================================================================
# TraceEventKind — evidence metadata events
# ===================================================================


class TestTraceEventKindEvidence:
    """New evidence event kinds exist and are valid."""

    def test_routing_decision_kind(self):
        assert TraceEventKind.ROUTING_DECISION == "routing_decision"

    def test_working_memory_update_kind(self):
        assert TraceEventKind.WORKING_MEMORY_UPDATE == "working_memory_update"

    def test_working_memory_read_kind(self):
        assert TraceEventKind.WORKING_MEMORY_READ == "working_memory_read"

    def test_governance_check_kind(self):
        assert TraceEventKind.GOVERNANCE_CHECK == "governance_check"

    def test_tool_activation_kind(self):
        assert TraceEventKind.TOOL_ACTIVATION == "tool_activation"

    def test_skill_activation_kind(self):
        assert TraceEventKind.SKILL_ACTIVATION == "skill_activation"

    def test_delegation_start_kind(self):
        assert TraceEventKind.DELEGATION_START == "delegation_start"

    def test_delegation_end_kind(self):
        assert TraceEventKind.DELEGATION_END == "delegation_end"


class TestTraceEventWithEvidenceMetadata:
    """TraceEvent can carry structured evidence metadata."""

    def test_routing_event_with_metadata(self):
        event = TraceEvent(
            kind=TraceEventKind.ROUTING_DECISION,
            data={"source": "coordinator", "target": "sre"},
            metadata={
                "allowed": True,
                "reason": "declared edge",
                "edge_set": ["comms", "sre"],
            },
        )
        d = event.to_dict()
        assert d["kind"] == "routing_decision"
        assert d["metadata"]["allowed"] is True
        assert "sre" in d["metadata"]["edge_set"]

    def test_compaction_event_with_retention_reasons(self):
        event = TraceEvent(
            kind=TraceEventKind.COMPACTION,
            data={"before_tokens": 8000, "after_tokens": 3000},
            metadata={
                "retention_reasons": {"msg_3": "recency", "msg_7": "pinned"},
                "drop_reasons": {"msg_1": "score<0.3", "msg_5": "stale"},
                "compaction_algo": "chunked_v1",
            },
        )
        d = event.to_dict()
        assert d["metadata"]["compaction_algo"] == "chunked_v1"
        assert "msg_1" in d["metadata"]["drop_reasons"]

    def test_tool_activation_provenance(self):
        event = TraceEvent(
            kind=TraceEventKind.TOOL_ACTIVATION,
            data={"tool_name": "calculator", "active": True},
            metadata={
                "provenance": "skill:math_skill",
                "policy_layer": "agent_manifest",
                "eligible_tools": 12,
                "selected_tools": 5,
            },
        )
        d = event.to_dict()
        assert d["metadata"]["provenance"] == "skill:math_skill"

    def test_roundtrip_serialization(self):
        event = TraceEvent(
            kind=TraceEventKind.GOVERNANCE_CHECK,
            data={"scope": "budget", "rule": "max_tokens"},
            metadata={"remaining": 4500, "threshold": 5000},
        )
        d = event.to_dict()
        restored = TraceEvent.from_dict(d)
        assert restored.kind == TraceEventKind.GOVERNANCE_CHECK
        assert restored.metadata["remaining"] == 4500


# ===================================================================
# Contract taxonomy — imports work
# ===================================================================


class TestContractImports:
    """Verify new contracts are importable from the contracts package."""

    def test_import_routing_contract(self):
        from mas.runtime.contracts import RoutingContract

        rc = RoutingContract()
        assert rc.contract_id == "routing"

    def test_import_gateway_contract(self):
        from mas.runtime.contracts import GatewayContract, ChannelMessage, ArrivalPolicy

        assert GatewayContract.contract_id == "gateway"
        msg = ChannelMessage(content="test")
        assert msg.content == "test"
        assert ArrivalPolicy.QUEUE == "queue"

    def test_import_local_gateway_from_plugins(self):
        from mas.runtime.plugins import LocalGateway

        gw = LocalGateway()
        assert isinstance(gw, GatewayContract)


# ===================================================================
# T5: Tool activation provenance
# ===================================================================


class TestToolProviderProvenance:
    """T5: ToolProviderPlugin auto-tags tools with _provenance."""

    def test_provenance_tag_injected(self):
        from mas.runtime.plugins.tool_provider_plugin import ToolProviderPlugin

        class MyProvider(ToolProviderPlugin):
            plugin_id = "my_tools"

            def list_tools(self):
                return [
                    {"name": "calc", "description": "calculator"},
                    {"name": "search", "description": "search engine"},
                ]

            def call_tool(self, tool_name, arguments):
                return {"result": "ok"}

        p = MyProvider()
        tools = p.on_collect_tools()
        assert len(tools) == 2
        assert tools[0]["_provenance"] == "my_tools"
        assert tools[1]["_provenance"] == "my_tools"

    def test_provenance_no_override_if_set(self):
        from mas.runtime.plugins.tool_provider_plugin import ToolProviderPlugin

        class CustomProvider(ToolProviderPlugin):
            plugin_id = "custom"

            def list_tools(self):
                return [{"name": "t1", "_provenance": "explicit_source"}]

            def call_tool(self, tool_name, arguments):
                return {}

        p = CustomProvider()
        tools = p.on_collect_tools()
        # setdefault should NOT override explicit _provenance
        assert tools[0]["_provenance"] == "explicit_source"

    def test_provenance_fallback_to_classname(self):
        from mas.runtime.plugins.tool_provider_plugin import ToolProviderPlugin

        class NoIdProvider(ToolProviderPlugin):
            def list_tools(self):
                return [{"name": "t1"}]

            def call_tool(self, tool_name, arguments):
                return {}

        p = NoIdProvider()
        tools = p.on_collect_tools()
        assert tools[0]["_provenance"] == "NoIdProvider"


class TestToolActivationMetadata:
    """T5: Verify _tool_activation_metadata is computed in llm_call flow."""

    def test_metadata_structure(self):
        """Test the metadata dict structure from before/after tool comparison."""
        # Simulate what runtime.py does
        all_tools = [
            {"name": "calc", "_provenance": "math_plugin"},
            {"name": "search", "_provenance": "web_plugin"},
            {"name": "secret_tool", "_provenance": "admin_plugin"},
        ]
        tools_before = {t["name"] for t in all_tools}

        # Simulate filtering: secret_tool removed
        filtered = [t for t in all_tools if t["name"] != "secret_tool"]
        tools_after = {t["name"] for t in filtered}
        filtered_out = tools_before - tools_after

        metadata = {
            "eligible_count": len(tools_before),
            "selected_count": len(tools_after),
            "filtered_out": sorted(filtered_out),
            "provenance_map": {
                t["name"]: t.get("_provenance", "unknown") for t in filtered
            },
        }

        assert metadata["eligible_count"] == 3
        assert metadata["selected_count"] == 2
        assert metadata["filtered_out"] == ["secret_tool"]
        assert metadata["provenance_map"]["calc"] == "math_plugin"
        assert metadata["provenance_map"]["search"] == "web_plugin"
        assert "secret_tool" not in metadata["provenance_map"]

    def test_metadata_no_filtering(self):
        """When no tools are filtered, filtered_out is empty."""
        tools = [
            {"name": "calc", "_provenance": "math"},
            {"name": "search", "_provenance": "web"},
        ]
        before = {t["name"] for t in tools}
        after = {t["name"] for t in tools}
        filtered_out = before - after

        metadata = {
            "eligible_count": len(before),
            "selected_count": len(after),
            "filtered_out": sorted(filtered_out),
            "provenance_map": {
                t["name"]: t.get("_provenance", "unknown") for t in tools
            },
        }

        assert metadata["eligible_count"] == 2
        assert metadata["selected_count"] == 2
        assert metadata["filtered_out"] == []

    def test_provenance_map_unknown_fallback(self):
        """Tools without _provenance get 'unknown'."""
        tools = [{"name": "bare_tool"}]
        provenance_map = {
            t["name"]: t.get("_provenance", "unknown") for t in tools
        }
        assert provenance_map["bare_tool"] == "unknown"


# ===================================================================
# TR2–TR5: Topology evidence
# ===================================================================


class TestRoutingDecisionLog:
    """TR2/TR5: check_route_and_record() and decision_log."""

    def setup_method(self):
        self.rc = RoutingContract(
            edges={"a": {"b", "c"}, "b": set()}
        )

    def test_check_route_and_record_allowed(self):
        d = self.rc.check_route_and_record("a", "b")
        assert d["allowed"] is True
        assert len(self.rc.decision_log) == 1

    def test_check_route_and_record_denied(self):
        d = self.rc.check_route_and_record("b", "a")
        assert d["allowed"] is False
        assert len(self.rc.decision_log) == 1

    def test_decision_log_accumulates(self):
        self.rc.check_route_and_record("a", "b")
        self.rc.check_route_and_record("a", "c")
        self.rc.check_route_and_record("b", "a")
        assert len(self.rc.decision_log) == 3

    def test_blocked_decisions_filters_denied(self):
        self.rc.check_route_and_record("a", "b")
        self.rc.check_route_and_record("b", "a")
        self.rc.check_route_and_record("a", "d")
        blocked = self.rc.blocked_decisions
        assert len(blocked) == 2
        assert all(not d["allowed"] for d in blocked)

    def test_decision_log_is_copy(self):
        self.rc.check_route_and_record("a", "b")
        log = self.rc.decision_log
        log.clear()
        assert len(self.rc.decision_log) == 1


class TestDelegationEligibility:
    """TR3: check_delegation_eligible()."""

    def setup_method(self):
        self.rc = RoutingContract(
            edges={"coordinator": {"sre", "comms"}, "sre": set()}
        )

    def test_eligible_delegation(self):
        result = self.rc.check_delegation_eligible("coordinator", "sre")
        assert result["eligible"] is True
        assert result["source"] == "coordinator"
        assert result["target"] == "sre"

    def test_ineligible_delegation(self):
        result = self.rc.check_delegation_eligible("sre", "comms")
        assert result["eligible"] is False

    def test_scenario_context_passed_through(self):
        result = self.rc.check_delegation_eligible(
            "coordinator", "sre",
            scenario="incident_triage",
            policy_context={"severity": "high"},
        )
        assert result["scenario"] == "incident_triage"
        assert result["policy_context"]["severity"] == "high"

    def test_delegation_recorded_in_log(self):
        self.rc.check_delegation_eligible("coordinator", "sre")
        assert len(self.rc.decision_log) == 1
        assert self.rc.decision_log[0].get("decision_type") == "delegation_eligibility"


class TestTopologyFreeze:
    """TR4: freeze() exports topology as serializable artifact."""

    def test_freeze_strict(self):
        rc = RoutingContract(edges={"a": {"b", "c"}, "b": {"c"}})
        frozen = rc.freeze()
        assert frozen["version"] == "1.0"
        assert frozen["permissive"] is False
        assert frozen["edges"]["a"] == ["b", "c"]
        assert frozen["edges"]["b"] == ["c"]
        assert frozen["node_count"] == 3  # a, b, c
        assert frozen["edge_count"] == 3  # a→b, a→c, b→c
        assert set(frozen["nodes"]) == {"a", "b", "c"}

    def test_freeze_permissive(self):
        rc = RoutingContract()
        frozen = rc.freeze()
        assert frozen["permissive"] is True
        assert frozen["edges"] == {}
        assert frozen["node_count"] == 0

    def test_freeze_is_serializable(self):
        import json
        rc = RoutingContract(edges={"x": {"y"}})
        frozen = rc.freeze()
        serialized = json.dumps(frozen)
        assert '"x"' in serialized

    def test_freeze_includes_hide_flag(self):
        rc = RoutingContract(edges={"a": {"b"}}, hide_forbidden_tools=False)
        frozen = rc.freeze()
        assert frozen["hide_forbidden_tools"] is False


# ===================================================================
# W1: VerifierDP
# ===================================================================


class TestVerifierDP:
    """W1: Verifier design pattern."""

    def test_registry_has_verifier(self):
        from mas.runtime.contracts.dp_factory import DPFactory
        assert "verifier" in DPFactory._REGISTRY

    def test_create_verifier_via_factory(self):
        from mas.runtime.contracts.dp_factory import DPFactory
        dp = DPFactory.create("verifier", objective="test", success_condition="done")
        assert dp.dp_id == "dp:verifier@v1"
        assert dp.objective == "test"
        assert dp.success_condition == "done"

    def test_start_returns_init_state(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(objective="find info", success_condition="has 3 items")
        state = dp.start({"user_message": "hello"})
        assert state.current_phase.value == "init"
        assert state.memory["objective"] == "find info"
        assert state.memory["success_condition"] == "has 3 items"

    def test_next_action_from_init_goes_to_act(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(objective="plan trip")
        state = dp.start({})
        action = dp.next_action(state, "")
        assert action.phase.value == "act"
        assert "plan trip" in action.content

    def test_next_action_from_act_goes_to_evaluate(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(success_condition="has prices")
        state = dp.start({})
        dp.next_action(state, "")  # init → act
        action = dp.next_action(state, "some result text")
        assert action.phase.value == "evaluate"
        assert "has prices" in action.content

    def test_verification_pass_leads_to_finalize(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(success_condition="test")
        state = dp.start({})
        dp.next_action(state, "")  # init → act
        dp.next_action(state, "result")  # act → evaluate
        action = dp.next_action(state, '{"verification": "pass", "reason": "ok"}')
        assert action.phase.value == "finalize"

    def test_verification_fail_loops_back_to_act(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(success_condition="test")
        state = dp.start({})
        dp.next_action(state, "")  # init → act
        dp.next_action(state, "result")  # act → evaluate
        action = dp.next_action(state, '{"verification": "fail", "reason": "missing"}')
        assert action.phase.value == "act"
        assert "NOT met" in action.content

    def test_should_continue_false_after_max_attempts(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(max_verify_attempts=2)
        state = dp.start({})
        state.memory["verify_attempts"] = 2
        assert dp.should_continue(state) is False

    def test_should_continue_false_after_finalize(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        from mas.runtime.contracts.dp_contract import DPPhase
        dp = VerifierDP()
        state = dp.start({})
        state.current_phase = DPPhase.FINALIZE
        assert dp.should_continue(state) is False

    def test_finalize_returns_summary(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(objective="obj", success_condition="cond")
        state = dp.start({})
        state.memory["verify_attempts"] = 1
        state.memory["verification_log"] = [{"attempt": 1, "passed": True, "response": "ok"}]
        state.memory["last_result"] = "final answer"
        result = dp.finalize(state)
        assert result["objective"] == "obj"
        assert result["passed"] is True
        assert result["result"] == "final answer"

    def test_on_action_result_increments_step(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        from mas.runtime.contracts.dp_contract import DPAction, DPPhase
        dp = VerifierDP()
        state = dp.start({})
        action = DPAction(action_type="llm", phase=DPPhase.ACT, content="x")
        updated = dp.on_action_result(state, action, "result")
        assert updated.step_id == 1

    def test_dp_instructions_includes_objective(self):
        from mas.runtime.plugins.dp_verifier import VerifierDP
        dp = VerifierDP(objective="research pricing", success_condition="3 competitors")
        instructions = dp._get_dp_instructions([])
        assert "research pricing" in instructions
        assert "3 competitors" in instructions


# ===================================================================
# W2: objective / success_condition in spec
# ===================================================================


class TestObjectiveSuccessConditionInSpec:
    """W2: objective and success_condition are forwarded from spec to DP params."""

    def test_objective_injected_into_dp_params(self):
        """Simulate what builder.py does: inject spec-level fields into dp_params."""
        spec = {
            "objective": "Research competitors",
            "success_condition": "Has 3 prices",
            "design_pattern": {
                "type": "verifier",
                "params": {},
            },
        }
        dp_params = spec["design_pattern"]["params"]
        for _field in ("objective", "success_condition"):
            if _field not in dp_params and _field in spec:
                dp_params[_field] = spec[_field]

        from mas.runtime.contracts.dp_factory import DPFactory
        dp = DPFactory.create("verifier", **dp_params)
        assert dp.objective == "Research competitors"
        assert dp.success_condition == "Has 3 prices"

    def test_dp_params_take_precedence(self):
        """Explicit dp_params should not be overridden by spec-level fields."""
        spec = {
            "objective": "from spec",
            "design_pattern": {
                "type": "verifier",
                "params": {"objective": "from params"},
            },
        }
        dp_params = spec["design_pattern"]["params"]
        for _field in ("objective", "success_condition"):
            if _field not in dp_params and _field in spec:
                dp_params[_field] = spec[_field]

        from mas.runtime.contracts.dp_factory import DPFactory
        dp = DPFactory.create("verifier", **dp_params)
        assert dp.objective == "from params"

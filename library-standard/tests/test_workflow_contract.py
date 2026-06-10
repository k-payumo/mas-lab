"""Tests for WorkflowContract, DynamicWorkflow, and SupervisedWorkflow.

Run with:

    cd agent-runtime && ../.venv/bin/python -m pytest tests/test_workflow_contract.py -v
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from mas.runtime.contracts.base import (
    CapabilityContract,
    OrchestrationContract,
    ContractRegistry,
)
from mas.runtime.contracts.workflow_contract import WorkflowContract
from mas.runtime.contracts import WorkflowContract as WorkflowContractExported
from mas.runtime.contracts import OrchestrationContract as OrchestrationContractExported
from mas.runtime.contracts import RoutingContract
from mas.library.standard.plugins.workflow.dynamic import DynamicWorkflow
from mas.library.standard.plugins.workflow.supervised import (
    SupervisedWorkflow,
    _extract_routing_decision,
)


# ---------------------------------------------------------------------------
# Inheritance and classification
# ---------------------------------------------------------------------------

class TestInheritance:
    def test_dynamic_is_workflow_contract(self):
        assert issubclass(DynamicWorkflow, WorkflowContract)

    def test_supervised_is_workflow_contract(self):
        assert issubclass(SupervisedWorkflow, WorkflowContract)

    def test_workflow_contract_is_orchestration_contract(self):
        """WorkflowContract is an OrchestrationContract, not a CapabilityContract."""
        assert issubclass(WorkflowContract, OrchestrationContract)

    def test_workflow_contract_is_not_capability_contract(self):
        """The workflow is a scheduler, not a resource boundary."""
        assert not issubclass(WorkflowContract, CapabilityContract)

    def test_routing_contract_is_governance_contract(self):
        from mas.runtime.contracts.base import GovernanceContract
        assert issubclass(RoutingContract, GovernanceContract)


# ---------------------------------------------------------------------------
# Contract registry
# ---------------------------------------------------------------------------

class TestRegistry:
    def test_workflow_registered(self):
        assert ContractRegistry.get("workflow") is WorkflowContract

    def test_routing_registered(self):
        assert ContractRegistry.get("routing") is RoutingContract

    def test_init_export(self):
        """WorkflowContract exported from contracts/__init__.py."""
        assert WorkflowContractExported is WorkflowContract

    def test_orchestration_contract_exported(self):
        assert OrchestrationContractExported is OrchestrationContract

    def test_workflow_not_in_all_capability(self):
        """WorkflowContract must not appear in the capability list."""
        cap_ids = [c.contract_id for c in ContractRegistry.all_capability()]
        assert "workflow" not in cap_ids


# ---------------------------------------------------------------------------
# WorkflowContract._REGISTRY and build()
# ---------------------------------------------------------------------------

class TestWorkflowFactory:
    def test_dynamic_registered(self):
        assert WorkflowContract._REGISTRY.get("dynamic") is DynamicWorkflow

    def test_supervised_registered(self):
        assert WorkflowContract._REGISTRY.get("supervised") is SupervisedWorkflow

    def test_build_dynamic(self):
        wf = WorkflowContract.build("dynamic")
        assert isinstance(wf, DynamicWorkflow)

    def test_build_supervised_with_kwargs(self):
        wf = WorkflowContract.build("supervised", max_rounds=3)
        assert isinstance(wf, SupervisedWorkflow)
        assert wf._max_rounds == 3

    def test_build_unknown_raises(self):
        with pytest.raises(ValueError, match="Unknown coordination"):
            WorkflowContract.build("nonexistent_workflow_xyz")


# ---------------------------------------------------------------------------
# Routing-decision parser
# ---------------------------------------------------------------------------

class TestExtractRoutingDecision:
    def test_route_decision(self):
        r = _extract_routing_decision('{"type":"route","next_agent":"sre","task":"check latency"}')
        assert r == {"type": "route", "next_agent": "sre", "task": "check latency"}

    def test_done_decision(self):
        d = _extract_routing_decision('{"type":"done","content":"all good"}')
        assert d is not None
        assert d["type"] == "done"

    def test_none_on_no_json(self):
        assert _extract_routing_decision("nothing here") is None

    def test_fenced_json_block(self):
        text = '```json\n{"type":"route","next_agent":"comms","task":"notify"}\n```'
        r = _extract_routing_decision(text)
        assert r is not None
        assert r["next_agent"] == "comms"

    def test_nested_json_object(self):
        """Depth-agnostic parser must handle nested dicts (the old [^{}]* regex failed here)."""
        text = '{"type":"route","next_agent":"sre","metadata":{"confidence":0.9},"task":"check"}'
        r = _extract_routing_decision(text)
        assert r is not None
        assert r["type"] == "route"
        assert r["metadata"] == {"confidence": 0.9}

    def test_none_does_not_mean_done(self):
        """None means parse failure — callers must not treat it as implicit DONE."""
        result = _extract_routing_decision("I'll do my best!")
        assert result is None  # parse failure, not a completion signal


# ---------------------------------------------------------------------------
# parse_error exit_reason
# ---------------------------------------------------------------------------

class TestSupervisedParseError:
    def test_parse_error_sets_exit_reason(self):
        """When LLM output has no routing JSON, response must carry exit_reason='parse_error'."""
        wf = SupervisedWorkflow(max_rounds=3)

        mock_agent = MagicMock()
        mock_runtime = MagicMock()
        mock_runtime.config = {"mas": {"entry_agent": "coordinator"}}
        mock_runtime.agents = {"coordinator": mock_agent}
        # Bus returns a response with no routing JSON
        mock_runtime.bus.send.return_value = {"content": "I think the problem is in the DB."}

        result = wf.run(mock_runtime, {"prompt": "What is wrong?"})
        assert result.get("exit_reason") == "parse_error"

    def test_explicit_done_has_no_parse_error(self):
        """An explicit {type: done} must NOT produce exit_reason='parse_error'."""
        wf = SupervisedWorkflow(max_rounds=3)

        mock_agent = MagicMock()
        mock_runtime = MagicMock()
        mock_runtime.config = {"mas": {"entry_agent": "coordinator"}}
        mock_runtime.agents = {"coordinator": mock_agent}
        mock_runtime.bus.send.return_value = {
            "content": '{"type":"done","content":"Fixed."}'
        }

        result = wf.run(mock_runtime, {"prompt": "Fix it"})
        assert result.get("exit_reason") is None
        assert result["content"] == "Fixed."


# ---------------------------------------------------------------------------
# RoutingPlugin — no mutation, topology-aware filtering, cleanup on exit
# ---------------------------------------------------------------------------

class TestRoutingPluginInSupervised:
    def test_filter_does_not_mutate_original_data(self):
        """filter_delegation_tools must return a new list, not mutate the input."""
        from mas.library.standard.plugins.routing_plugin import RoutingPlugin
        # Supervised mode: entry agent gets empty edge set → strip all delegates
        filt = RoutingPlugin(edges={"coordinator": frozenset()}, agent_id="coordinator")
        original_tools = [
            {"name": "search_web"},
            {"name": "delegate_to_sre"},
        ]
        data = {"available_tools": original_tools, "other_key": "unchanged"}
        filtered = filt.filter_delegation_tools("coordinator", original_tools)
        # Original data dict and tool list must be untouched
        assert data["available_tools"] is original_tools
        assert len(data["available_tools"]) == 2
        # Filtered result must be a new list with the delegate removed
        assert filtered is not original_tools
        assert len(filtered) == 1
        assert filtered[0]["name"] == "search_web"

    def test_filter_deregistered_after_run(self):
        """The routing plugin must be deregistered when run() completes."""
        wf = SupervisedWorkflow(max_rounds=2)

        mock_agent = MagicMock()
        mock_agent.unregister_plugin = MagicMock(return_value=True)
        mock_runtime = MagicMock()
        mock_runtime.config = {"mas": {"entry_agent": "coordinator"}}
        mock_runtime.agents = {"coordinator": mock_agent}
        mock_runtime.bus.send.return_value = {
            "content": '{"type":"done","content":"ok"}'
        }

        wf.run(mock_runtime, {"prompt": "test"})
        mock_agent.unregister_plugin.assert_called_once_with(wf._FILTER_NAME)

    def test_filter_deregistered_on_exception(self):
        """The routing plugin must be deregistered even when run() raises."""
        wf = SupervisedWorkflow(max_rounds=1)

        mock_agent = MagicMock()
        mock_agent.unregister_plugin = MagicMock(return_value=True)
        mock_runtime = MagicMock()
        mock_runtime.config = {"mas": {"entry_agent": "coordinator"}}
        mock_runtime.agents = {"coordinator": mock_agent}
        # Make bus.send raise to simulate mid-loop crash
        mock_runtime.bus.send.side_effect = RuntimeError("network failure")

        with pytest.raises(RuntimeError, match="network failure"):
            wf.run(mock_runtime, {"prompt": "test"})
        mock_agent.unregister_plugin.assert_called_once_with(wf._FILTER_NAME)


# ---------------------------------------------------------------------------
# dp_factory cleanliness
# ---------------------------------------------------------------------------

class TestDPFactory:
    def test_supervisor_not_in_dp_registry(self):
        from mas.runtime.registry import get_registry
        registry = get_registry()
        assert registry.resolve("supervisor") is None, (
            "SupervisorDP should be removed from DPFactory — it is now a WorkflowContract"
        )


# ---------------------------------------------------------------------------
# _build_workflow (runtime integration, patched safely)
# ---------------------------------------------------------------------------

class TestBuildWorkflow:
    """Tests MasRuntime._build_workflow() via patch.object (safe fixture)."""

    @pytest.fixture
    def bare_runtime(self):
        """A MasRuntime instance with __init__ patched out safely via patch.object."""
        from mas.runtime.runtime import MasRuntime
        with patch.object(MasRuntime, "__init__", lambda self, *a, **kw: None):
            rt = MasRuntime.__new__(MasRuntime)
            yield rt

    def test_dynamic_workflow(self, bare_runtime):
        config = {
            "workflow": {"type": "dynamic"},
            "mas": {"entry_agent": "coordinator"},
            "agents": [],
        }
        bare_runtime.config = config
        wf = bare_runtime._build_workflow(config)
        assert isinstance(wf, DynamicWorkflow)

    def test_supervised_workflow_with_max_rounds(self, bare_runtime):
        config = {
            "workflow": {"type": "supervised"},
            "mas": {"workflow_config": {"max_rounds": 5}},
        }
        bare_runtime.config = config
        wf = bare_runtime._build_workflow(config)
        assert isinstance(wf, SupervisedWorkflow)
        assert wf._max_rounds == 5

    def test_default_is_dynamic(self, bare_runtime):
        """Absent workflow key → DynamicWorkflow."""
        config = {"mas": {}, "agents": []}
        bare_runtime.config = config
        wf = bare_runtime._build_workflow(config)
        assert isinstance(wf, DynamicWorkflow)

    def test_unknown_name_raises_value_error(self, bare_runtime):
        config = {"workflow": {"type": "nonexistent_xyz"}}
        bare_runtime.config = config
        with pytest.raises(ValueError, match="Unknown coordination"):
            bare_runtime._build_workflow(config)

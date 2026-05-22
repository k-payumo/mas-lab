"""Tests for GraphWorkflow — unified heterogeneous graph execution.

Run with:

    cd library-standard && ../.venv/bin/python -m pytest tests/test_workflow_graph.py -v
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from mas.runtime.contracts.coordination_contract import CoordinationContract
from mas.runtime.manifest.workflow import (
    DispatchMode,
    FlowType,
    WorkflowEdge,
    WorkflowNode,
    WorkflowSpec,
)
from mas.library.standard.plugins.workflow.graph import GraphWorkflow


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_runtime(agents: dict[str, dict], send_fn=None):
    """Build a minimal CoordinationRuntimeContext mock."""
    rt = MagicMock()
    rt.agents = agents

    if send_fn is None:
        def default_send(agent_id, task):
            return {"content": f"result-from-{agent_id}", "agent_id": agent_id}
        rt.bus.send = MagicMock(side_effect=default_send)
    else:
        rt.bus.send = MagicMock(side_effect=send_fn)

    # No send_async by default (sync fallback)
    if hasattr(rt.bus, "send_async"):
        del rt.bus.send_async

    return rt


def _spec_to_config(spec: WorkflowSpec) -> dict:
    """Wrap a WorkflowSpec into the config dict expected by GraphWorkflow."""
    return {
        "workflow": spec,
        "mas": {"workflow_config": {}},
    }


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

class TestRegistration:
    def test_graph_registered(self):
        assert CoordinationContract._REGISTRY.get("graph") is GraphWorkflow

    def test_build_graph(self):
        wf = CoordinationContract.build("graph")
        assert isinstance(wf, GraphWorkflow)

    def test_build_graph_with_kwargs(self):
        wf = CoordinationContract.build("graph", max_supervised_rounds=3)
        assert isinstance(wf, GraphWorkflow)
        assert wf._max_supervised_rounds == 3


# ---------------------------------------------------------------------------
# DispatchMode enum
# ---------------------------------------------------------------------------

class TestDispatchMode:
    def test_values(self):
        assert DispatchMode.SEQUENTIAL == "sequential"
        assert DispatchMode.PARALLEL == "parallel"
        assert DispatchMode.LLM == "llm"
        assert DispatchMode.SUPERVISED == "supervised"

    def test_default_on_node(self):
        node = WorkflowNode(id="a", agent_id="a")
        assert node.dispatch == DispatchMode.SEQUENTIAL

    def test_parse_from_dict(self):
        spec = WorkflowSpec.from_dict({
            "type": "graph",
            "entry": "a",
            "nodes": [
                {"id": "a", "agent": "a", "dispatch": "parallel"},
                {"id": "b", "agent": "b"},  # default = sequential
            ],
        })
        assert spec.flow_type == FlowType.GRAPH
        assert spec.get_node("a").dispatch == DispatchMode.PARALLEL
        assert spec.get_node("b").dispatch == DispatchMode.SEQUENTIAL


# ---------------------------------------------------------------------------
# Sequential dispatch (default)
# ---------------------------------------------------------------------------

class TestSequentialDispatch:
    def test_linear_pipeline(self):
        """A → B → C: all sequential, each gets context from predecessors."""
        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="a",
            nodes=[
                WorkflowNode(id="a", agent_id="a"),
                WorkflowNode(id="b", agent_id="b"),
                WorkflowNode(id="c", agent_id="c"),
            ],
            edges=[
                WorkflowEdge(from_node="a", to_node="b"),
                WorkflowEdge(from_node="b", to_node="c"),
            ],
        )
        agents = {"a": {}, "b": {}, "c": {}}
        rt = _make_runtime(agents)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "hello"})

        # All 3 agents should be called
        assert rt.bus.send.call_count == 3
        called_agents = [call.args[0] for call in rt.bus.send.call_args_list]
        assert called_agents == ["a", "b", "c"]
        assert result["content"] == "result-from-c"

    def test_conditional_edge_skips(self):
        """Edge condition that fails → child not executed."""
        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="a",
            nodes=[
                WorkflowNode(id="a", agent_id="a"),
                WorkflowNode(id="b", agent_id="b"),
            ],
            edges=[
                WorkflowEdge(
                    from_node="a", to_node="b",
                    condition="nodes.a.status == fail",
                ),
            ],
        )
        agents = {"a": {}, "b": {}}
        rt = _make_runtime(agents)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "go"})

        # Only A executed; B skipped because condition fails
        assert rt.bus.send.call_count == 1
        assert result["content"] == "result-from-a"

    def test_conditional_edge_passes(self):
        """Edge condition that passes → child IS executed."""
        def send_fn(agent_id, task):
            if agent_id == "a":
                return {"content": "ok", "status": "ok"}
            return {"content": f"result-from-{agent_id}"}

        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="a",
            nodes=[
                WorkflowNode(id="a", agent_id="a"),
                WorkflowNode(id="b", agent_id="b"),
            ],
            edges=[
                WorkflowEdge(
                    from_node="a", to_node="b",
                    condition="nodes.a.status == ok",
                ),
            ],
        )
        agents = {"a": {}, "b": {}}
        rt = _make_runtime(agents, send_fn)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "go"})

        assert rt.bus.send.call_count == 2
        assert result["content"] == "result-from-b"


# ---------------------------------------------------------------------------
# Parallel dispatch
# ---------------------------------------------------------------------------

class TestParallelDispatch:
    def test_parallel_fanout(self):
        """Node A (parallel) fans out to B and C."""
        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="a",
            nodes=[
                WorkflowNode(id="a", agent_id="a", dispatch=DispatchMode.PARALLEL),
                WorkflowNode(id="b", agent_id="b"),
                WorkflowNode(id="c", agent_id="c"),
            ],
            edges=[
                WorkflowEdge(from_node="a", to_node="b"),
                WorkflowEdge(from_node="a", to_node="c"),
            ],
        )
        agents = {"a": {}, "b": {}, "c": {}}
        rt = _make_runtime(agents)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "go"})

        # A + B + C all called (parallel falls back to sync without send_async)
        assert rt.bus.send.call_count == 3
        called = {call.args[0] for call in rt.bus.send.call_args_list}
        assert called == {"a", "b", "c"}


# ---------------------------------------------------------------------------
# LLM dispatch
# ---------------------------------------------------------------------------

class TestLLMDispatch:
    def test_llm_sends_once(self):
        """LLM dispatch: just sends to the node, DP handles routing internally."""
        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="broker",
            nodes=[
                WorkflowNode(
                    id="broker", agent_id="broker",
                    dispatch=DispatchMode.LLM,
                    delegates_to=["worker_a", "worker_b"],
                ),
                WorkflowNode(id="worker_a", agent_id="worker_a"),
                WorkflowNode(id="worker_b", agent_id="worker_b"),
            ],
            edges=[
                WorkflowEdge(from_node="broker", to_node="worker_a"),
                WorkflowEdge(from_node="broker", to_node="worker_b"),
            ],
        )
        agents = {"broker": {}, "worker_a": {}, "worker_b": {}}
        rt = _make_runtime(agents)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "decide"})

        # Only the broker is called by the workflow; workers are invoked
        # internally by the agent's DP via tool calls.
        assert rt.bus.send.call_count == 1
        assert rt.bus.send.call_args_list[0].args[0] == "broker"


# ---------------------------------------------------------------------------
# Supervised dispatch
# ---------------------------------------------------------------------------

class TestSupervisedDispatch:
    def test_supervised_routes_then_done(self):
        """Supervised node: routes to child, then signals done."""
        call_count = {"n": 0}

        def send_fn(agent_id, task):
            if agent_id == "supervisor":
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return {
                        "content": '{"type": "route", "next_agent": "worker", "task": "do it"}'
                    }
                else:
                    return {
                        "content": '{"type": "done", "content": "all done"}'
                    }
            return {"content": f"result-from-{agent_id}"}

        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="supervisor",
            nodes=[
                WorkflowNode(
                    id="supervisor", agent_id="supervisor",
                    dispatch=DispatchMode.SUPERVISED,
                ),
                WorkflowNode(id="worker", agent_id="worker"),
            ],
            edges=[
                WorkflowEdge(from_node="supervisor", to_node="worker"),
            ],
        )
        agents = {"supervisor": {}, "worker": {}}
        rt = _make_runtime(agents, send_fn)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "start"})

        assert result["content"] == "all done"
        # supervisor called twice + worker once = 3
        assert rt.bus.send.call_count == 3

    def test_supervised_max_rounds_exceeded(self):
        """Supervised node that never signals done → RuntimeError."""
        def send_fn(agent_id, task):
            if agent_id == "supervisor":
                return {
                    "content": '{"type": "route", "next_agent": "worker", "task": "more"}'
                }
            return {"content": "done"}

        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="supervisor",
            nodes=[
                WorkflowNode(
                    id="supervisor", agent_id="supervisor",
                    dispatch=DispatchMode.SUPERVISED,
                ),
                WorkflowNode(id="worker", agent_id="worker"),
            ],
            edges=[
                WorkflowEdge(from_node="supervisor", to_node="worker"),
            ],
        )
        agents = {"supervisor": {}, "worker": {}}
        rt = _make_runtime(agents, send_fn)
        rt.config = {
            "workflow": spec,
            "mas": {"workflow_config": {"max_supervised_rounds": 2}},
        }

        wf = GraphWorkflow()
        with pytest.raises(RuntimeError, match="max_supervised_rounds=2"):
            wf.run(rt, {"prompt": "start"})

    def test_supervised_parse_error(self):
        """Supervised node that returns garbage → exit_reason=parse_error."""
        def send_fn(agent_id, task):
            return {"content": "no json here at all"}

        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="sup",
            nodes=[
                WorkflowNode(
                    id="sup", agent_id="sup",
                    dispatch=DispatchMode.SUPERVISED,
                ),
            ],
            edges=[],
        )
        agents = {"sup": {}}
        rt = _make_runtime(agents, send_fn)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "go"})
        assert result["exit_reason"] == "parse_error"


# ---------------------------------------------------------------------------
# Mixed dispatch modes in one graph
# ---------------------------------------------------------------------------

class TestMixedGraph:
    def test_sequential_then_parallel(self):
        """A (sequential) → B (parallel) → {C, D}."""
        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="a",
            nodes=[
                WorkflowNode(id="a", agent_id="a"),  # sequential (default)
                WorkflowNode(id="b", agent_id="b", dispatch=DispatchMode.PARALLEL),
                WorkflowNode(id="c", agent_id="c"),
                WorkflowNode(id="d", agent_id="d"),
            ],
            edges=[
                WorkflowEdge(from_node="a", to_node="b"),
                WorkflowEdge(from_node="b", to_node="c"),
                WorkflowEdge(from_node="b", to_node="d"),
            ],
        )
        agents = {"a": {}, "b": {}, "c": {}, "d": {}}
        rt = _make_runtime(agents)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "go"})

        assert rt.bus.send.call_count == 4
        called = [call.args[0] for call in rt.bus.send.call_args_list]
        assert called[0] == "a"
        assert called[1] == "b"
        assert set(called[2:]) == {"c", "d"}

    def test_no_edges_leaf_node(self):
        """Entry node with no outgoing edges — just executes and returns."""
        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="solo",
            nodes=[WorkflowNode(id="solo", agent_id="solo")],
            edges=[],
        )
        agents = {"solo": {}}
        rt = _make_runtime(agents)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "hi"})

        assert rt.bus.send.call_count == 1
        assert result["content"] == "result-from-solo"

    def test_missing_agent_skipped(self):
        """Node whose agent is missing → skipped gracefully."""
        spec = WorkflowSpec(
            flow_type=FlowType.GRAPH,
            entry="a",
            nodes=[
                WorkflowNode(id="a", agent_id="a"),
                WorkflowNode(id="ghost", agent_id="ghost"),
            ],
            edges=[WorkflowEdge(from_node="a", to_node="ghost")],
        )
        agents = {"a": {}}  # ghost not in agents
        rt = _make_runtime(agents)
        rt.config = _spec_to_config(spec)

        wf = GraphWorkflow()
        result = wf.run(rt, {"prompt": "go"})

        assert rt.bus.send.call_count == 1
        assert result["content"] == "result-from-a"

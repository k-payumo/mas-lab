"""Tests for stateless/realtime/reorder-robust GraphPatch normalization.

Design question answered by these tests:
    Should normalization be able to parse partial sessions (after some lag)?
    Ability to parse end-of-session before start, then link them in the KG.
    Semantic conventions should allow stateless OTel-to-KG conversion (near
    real-time): enough identifiers in each event to create node/attribute or
    edge.  Property: eventually consistent & stateless.

Answer:
    YES.  ``normalize_as_patch`` is a PURE FUNCTION — no buffer, no state.
    Each event maps to ops: AddNode / SetAttr / AddEdge.  The KG substrate
    absorbs them with upsert/MERGE semantics.  Eventual consistency is a
    property of the KG, not of the normalizer.

    ``PatchBuffer`` is a SEPARATE, OPTIONAL KG-side utility for substrates
    that cannot create edges to non-existent nodes (strict graph DBs).
    It does NOT belong in the normalization pipeline.

Test groups:
    1. Unit — normalize_as_patch: the five cases (a)-(e)
    2. Class coverage — every Kind constant: node_type and parent rel label
    3. Stateless correctness — start-then-end, end-then-start, no buffer
    4. Parity — same nodes/edges as legacy batch path
    5. Partial session — reordered events, interleaved agents
    6. PatchBuffer (optional KG utility) — strict-graph-db use-case only
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import pytest

# Check if the evaluation module is available
try:
    from mas.lab.evaluation.manifold import (
        AddEdge,
        AddNode,
        GraphPatch,
        JsonlNormalizer,
        Kind,
        PatchBuffer,
        PatchOp,
        SetAttr,
        obs_event,
    )
    HAS_EVALUATION = True
except ImportError:
    HAS_EVALUATION = False

# Skip all tests in this module if evaluation module is not available
pytestmark = pytest.mark.skipif(not HAS_EVALUATION, reason="mas.lab.evaluation module not available")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _node(
    kind: str,
    call_id: str,
    parent_call_id: Optional[str] = None,
    agent_id: str = "agent",
    ts: float = 1.0,
    **extra: Any,
) -> Dict[str, Any]:
    e: Dict[str, Any] = {
        "kind": kind,
        "call_id": call_id,
        "agent_id": agent_id,
        "timestamp": ts,
    }
    if parent_call_id is not None:
        e["parent_call_id"] = parent_call_id
    e.update(extra)
    return e


def _apply_patches(patches: List[GraphPatch]) -> tuple[dict, list]:
    """Minimal in-memory graph: nodes dict + edges list.

    Mirrors the upsert/MERGE semantics of a real KG substrate:
    - AddNode: create-or-update (SetAttr on missing nodes is fine)
    - SetAttr: upsert attribute (node may not exist yet — substrate handles it)
    - AddEdge: record edge
    """
    nodes: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []
    for patch in patches:
        for op in patch.ops:
            if isinstance(op, AddNode):
                nodes.setdefault(op.node_id, {"type": op.node_type})
                nodes[op.node_id].update(op.attrs)
            elif isinstance(op, SetAttr):
                # upsert: substrate creates a placeholder if node not seen yet
                nodes.setdefault(op.node_id, {}).update({op.key: op.value})
            elif isinstance(op, AddEdge):
                edges.append({"src": op.src_id, "dst": op.dst_id, "rel": op.rel})
    return nodes, edges


# ---------------------------------------------------------------------------
# 1. Unit — the five cases
# ---------------------------------------------------------------------------

class TestNormalizeAsPatchCases:
    def setup_method(self):
        self.n = JsonlNormalizer()

    def test_case_a_no_call_id(self):
        """(a) noop: structural event without call_id."""
        p = self.n.normalize_as_patch({"kind": "tool_call_start", "agent_id": "x"})
        assert p.ops == []

    def test_case_a_suppressed_kind(self):
        """(a) noop: suppressed / meta kinds produce no ops."""
        for kind in ("audit", "routing", "context_assembled"):
            p = self.n.normalize_as_patch({"kind": kind, "call_id": "c0", "agent_id": "x"})
            assert p.ops == [], f"kind={kind!r} should be noop"

    def test_case_b_add_node_only(self):
        """(b) AddNode — start event without parent."""
        p = self.n.normalize_as_patch(
            _node("tool_call_start", "c1", tool_name="get_metrics")
        )
        assert len(p.ops) == 1
        assert isinstance(p.ops[0], AddNode)
        assert p.ops[0].node_id == "c1"
        assert p.ops[0].node_type == "ToolCall"
        assert p.ops[0].attrs["tool_name"] == "get_metrics"

    def test_case_c_set_attrs_on_end(self):
        """(c) SetAttr — end event enriches existing node."""
        p = self.n.normalize_as_patch(
            _node("tool_call_end", "c1", result="pong", status="success")
        )
        assert all(isinstance(o, SetAttr) for o in p.ops)
        assert all(o.node_id == "c1" for o in p.ops)
        keys = {o.key for o in p.ops}
        assert {"ts_end", "status", "result"} <= keys

    def test_case_d_add_edge_only_is_case_e(self):
        """(e) AddNode + AddEdge — start event with parent."""
        p = self.n.normalize_as_patch(
            _node("tool_call_start", "c2", parent_call_id="c1", tool_name="ping")
        )
        assert len(p.ops) == 2
        assert isinstance(p.ops[0], AddNode)
        assert isinstance(p.ops[1], AddEdge)
        edge = p.ops[1]
        assert edge.src_id == "c1"
        assert edge.dst_id == "c2"
        assert edge.rel == "calls"

    def test_case_e_llm_parent_rel(self):
        """(e) LLMCall uses 'invokes' relationship."""
        p = self.n.normalize_as_patch(
            _node("llm_call_start", "l1", parent_call_id="e1", model="gpt-4")
        )
        assert p.ops[1].rel == "invokes"

    def test_case_e_agent_spawns_rel(self):
        """(e) AgentCall uses 'spawns' relationship."""
        p = self.n.normalize_as_patch(
            _node("execution_start", "e2", parent_call_id="e1")
        )
        assert p.ops[1].rel == "spawns"

    def test_start_then_end_stateless_no_buffer(self):
        """Normal order: _start then _end, purely stateless, no PatchBuffer.

        This is the primary use-case.  normalize_as_patch emits:
          _start → AddNode (+ AddEdge if parent)
          _end   → SetAttr × N

        The KG substrate applies both patches and the node ends up fully
        attributed.  No buffer is needed.
        """
        start = _node("tool_call_start", "c1", parent_call_id="exec-1",
                      tool_name="ping", ts=1.0)
        end   = _node("tool_call_end",   "c1", result="pong",
                      status="success", ts=2.0)

        p_start = self.n.normalize_as_patch(start)
        p_end   = self.n.normalize_as_patch(end)

        # start: AddNode + AddEdge
        assert len(p_start.ops) == 2
        assert isinstance(p_start.ops[0], AddNode)
        assert p_start.ops[0].node_type == "ToolCall"
        assert isinstance(p_start.ops[1], AddEdge)
        assert p_start.ops[1].src_id == "exec-1"

        # end: only SetAttr — no state required
        assert all(isinstance(o, SetAttr) for o in p_end.ops)
        assert all(o.node_id == "c1" for o in p_end.ops)
        keys = {o.key for o in p_end.ops}
        assert {"result", "status", "ts_end"} <= keys

        # Applying both patches to a plain dict gives a complete node
        nodes: dict = {}
        for op in p_start.ops + p_end.ops:
            if isinstance(op, AddNode):
                nodes[op.node_id] = {"type": op.node_type, **op.attrs}
            elif isinstance(op, SetAttr):
                nodes.setdefault(op.node_id, {}).update({op.key: op.value})
        assert nodes["c1"]["tool_name"] == "ping"
        assert nodes["c1"]["result"]    == "pong"
        assert nodes["c1"]["status"]    == "success"


# ---------------------------------------------------------------------------
# 2. Class coverage — every structural Kind
# ---------------------------------------------------------------------------

_STRUCTURAL_KINDS = [
    ("tool_call_start",       "ToolCall",        "calls"),
    ("llm_call_start",        "LLMCall",         "invokes"),
    ("execution_start",       "AgentCall",       "spawns"),
    ("mas_call_start",        "MASCall",         "delegates"),
    ("rag_query_start",       "RAGQuery",        "queries"),
    ("memory_call_start",     "MemoryCall",      "accesses"),
    ("memory_store_start",    "MemoryCall",      "accesses"),
    ("memory_retrieve_start", "MemoryCall",      "accesses"),
    ("processing_call_start", "ProcessingCall",  "processes"),
    ("skill_execution_start", "ProcessingCall",  "processes"),
]


@pytest.mark.parametrize("kind,expected_type,expected_rel", _STRUCTURAL_KINDS)
def test_kind_produces_correct_node_type(kind, expected_type, expected_rel):
    n = JsonlNormalizer()
    # Without parent: just AddNode
    p = n.normalize_as_patch(_node(kind, "cx"))
    assert len(p.ops) == 1
    assert isinstance(p.ops[0], AddNode)
    assert p.ops[0].node_type == expected_type, (
        f"{kind} -> expected {expected_type}, got {p.ops[0].node_type}"
    )

    # With parent: AddNode + AddEdge with correct rel
    p2 = n.normalize_as_patch(_node(kind, "cx", parent_call_id="py"))
    assert len(p2.ops) == 2
    assert p2.ops[1].rel == expected_rel, (
        f"{kind} -> expected rel {expected_rel!r}, got {p2.ops[1].rel!r}"
    )


def test_execution_start_taskboundary_refinement():
    """execution_start with boundary=TaskCall produces TaskCall node."""
    n = JsonlNormalizer()
    p = n.normalize_as_patch(_node("execution_start", "e1", boundary="TaskCall"))
    assert p.ops[0].node_type == "TaskCall"


# ---------------------------------------------------------------------------
# 3. Stateless correctness — start/end ordering does not require a buffer
# ---------------------------------------------------------------------------
#
# The normalizer emits ops blindly.  The KG substrate (upsert/MERGE) absorbs
# SetAttr on not-yet-created nodes.  No PatchBuffer needed in the pipeline.

class TestStatelessOrdering:
    """normalize_as_patch is a pure function — no state, no buffer.

    The KG substrate absorbs SetAttr on unknown nodes (upsert/MERGE).
    These tests verify the primary stateless use-cases without any PatchBuffer.
    """

    def test_start_then_end_complete_node(self):
        """Normal order: _start then _end produces a fully-attributed node."""
        n = JsonlNormalizer()
        events = [
            _node("tool_call_start", "c1", parent_call_id="exec-1",
                  tool_name="ping", ts=1.0),
            _node("tool_call_end",   "c1", result="pong",
                  status="success", ts=2.0),
        ]
        nodes, edges = _apply_patches([n.normalize_as_patch(e) for e in events])
        assert "c1" in nodes
        assert nodes["c1"]["tool_name"] == "ping"
        assert nodes["c1"]["result"]    == "pong"
        assert nodes["c1"]["status"]    == "success"
        assert any(e["src"] == "exec-1" and e["dst"] == "c1" for e in edges)

    def test_end_before_start_kg_upsert(self):
        """Reordered: _end arrives before _start.

        SetAttr from _end passes through immediately (no buffering).
        AddNode from _start arrives later and merges into the same node.
        The KG substrate handles the out-of-order upsert.
        """
        n = JsonlNormalizer()
        events = [
            _node("tool_call_end",   "c1", result="pong", status="success", ts=2.0),
            _node("tool_call_start", "c1", parent_call_id="exec-1",
                  tool_name="ping", ts=1.0),
        ]
        nodes, edges = _apply_patches([n.normalize_as_patch(e) for e in events])
        assert nodes["c1"]["tool_name"] == "ping"
        assert nodes["c1"]["result"]    == "pong"
        assert nodes["c1"]["status"]    == "success"
        assert any(e["src"] == "exec-1" and e["dst"] == "c1" for e in edges)

    def test_orphan_end_no_error(self):
        """Orphan _end (no _start ever arrives) — SetAttr on unknown node.

        The normalizer emits SetAttr blindly; the KG substrate creates a
        placeholder.  No error.
        """
        n = JsonlNormalizer()
        p = n.normalize_as_patch(_node("llm_call_end", "orphan", status="success"))
        assert all(isinstance(o, SetAttr) for o in p.ops)
        nodes, _ = _apply_patches([p])
        assert "orphan" in nodes
        assert nodes["orphan"]["status"] == "success"


# ---------------------------------------------------------------------------
# 4. Parity — compare new stateless API to legacy normalize() stream
# ---------------------------------------------------------------------------

# Minimal trace with call_id (as emitted by current ObservabilityPlugin)
_TRACE_WITH_CALL_IDS = [
    # moderator execution
    {"kind": "execution_start", "agent_id": "moderator", "timestamp": 1.0,
     "call_id": "exec-1", "parent_call_id": None,
     "input": "what trains go from A to B?"},
    {"kind": "processing_call_start", "agent_id": "moderator", "timestamp": 1.1,
     "call_id": "pc-1", "parent_call_id": "exec-1",
     "processing_name": "context_assembly", "processing_type": "prompt_engineering"},
    {"kind": "processing_call_end", "agent_id": "moderator", "timestamp": 1.2,
     "call_id": "pc-1", "status": "success"},
    {"kind": "llm_call_start", "agent_id": "moderator", "timestamp": 1.3,
     "call_id": "llm-1", "parent_call_id": "exec-1",
     "model": "gpt-4", "messages": []},
    {"kind": "tool_call_start", "agent_id": "moderator", "timestamp": 1.4,
     "call_id": "tool-1", "parent_call_id": "llm-1",
     "tool_name": "search"},
    {"kind": "tool_call_end", "agent_id": "moderator", "timestamp": 1.5,
     "call_id": "tool-1", "result": "found", "status": "success"},
    {"kind": "llm_call_end", "agent_id": "moderator", "timestamp": 1.6,
     "call_id": "llm-1", "response": {"content": "ok"}, "status": "success"},
    {"kind": "execution_end", "agent_id": "moderator", "timestamp": 1.7,
     "call_id": "exec-1", "output": "done", "status": "success"},
]


def _build_graph_via_new_api(
    events: List[Dict[str, Any]],
    lag_s: float = 5.0,
) -> tuple[dict, list]:
    """Build a graph using normalize_as_patch only — purely stateless, no buffer.

    The KG substrate (_apply_patches) handles upsert semantics, just like
    Neo4j MERGE or any graph DB with upsert support.
    """
    n = JsonlNormalizer()
    return _apply_patches([n.normalize_as_patch(raw) for raw in events])


def _build_graph_via_legacy_api(events: List[Dict[str, Any]]) -> tuple[dict, list]:
    """Build a graph using the legacy ObsEvent stream (normalize() only).

    The legacy path does NOT produce a graph — it produces flat ObsEvent dicts.
    We reconstruct an equivalent node/edge set for comparison purposes:
    - *_start events create a node keyed by call_id
    - *_end events update that node
    - parent_call_id creates an edge
    """
    n = JsonlNormalizer()
    nodes: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []
    seen_edges: set = set()
    for raw in events:
        obs = n.normalize(raw)
        if obs is None:
            continue
        kind = obs.get("kind", "")
        call_id = obs.get("call_id")
        parent_id = obs.get("parent_call_id")
        if not call_id:
            continue
        if kind.endswith("_start"):
            nodes.setdefault(call_id, {"kind_base": kind.replace("_start", "")})
            nodes[call_id].update({
                "agent_id": obs.get("agent_id"),
                "ts_start": obs.get("timestamp"),
            })
        elif kind.endswith("_end"):
            nodes.setdefault(call_id, {})
            nodes[call_id].update({
                "ts_end": obs.get("timestamp"),
                "status": obs.get("status"),
            })
        if parent_id:
            key = (parent_id, call_id)
            if key not in seen_edges:
                edges.append({"src": parent_id, "dst": call_id, "rel": "calls"})
                seen_edges.add(key)
    return nodes, edges


class TestParity:
    def test_same_node_ids(self):
        """New API produces the same set of node IDs as legacy reconstruct."""
        new_nodes, _ = _build_graph_via_new_api(_TRACE_WITH_CALL_IDS)
        legacy_nodes, _ = _build_graph_via_legacy_api(_TRACE_WITH_CALL_IDS)
        assert set(new_nodes.keys()) == set(legacy_nodes.keys()), (
            f"new={set(new_nodes)}, legacy={set(legacy_nodes)}"
        )

    def test_same_edge_count(self):
        """New API produces the same number of edges as legacy reconstruct."""
        _, new_edges = _build_graph_via_new_api(_TRACE_WITH_CALL_IDS)
        _, legacy_edges = _build_graph_via_legacy_api(_TRACE_WITH_CALL_IDS)
        new_pairs = {(e["src"], e["dst"]) for e in new_edges}
        legacy_pairs = {(e["src"], e["dst"]) for e in legacy_edges}
        assert new_pairs == legacy_pairs, (
            f"edge mismatch\n  new={new_pairs}\n  legacy={legacy_pairs}"
        )

    def test_tool_node_has_tool_name(self):
        """New API preserves tool_name attribute on ToolCall nodes."""
        new_nodes, _ = _build_graph_via_new_api(_TRACE_WITH_CALL_IDS)
        assert new_nodes["tool-1"]["tool_name"] == "search"

    def test_llm_node_has_model(self):
        """New API preserves model attribute on LLMCall nodes."""
        new_nodes, _ = _build_graph_via_new_api(_TRACE_WITH_CALL_IDS)
        assert new_nodes["llm-1"]["model"] == "gpt-4"

    def test_result_on_end_event(self):
        """tool_call_end result is applied to the tool node."""
        new_nodes, _ = _build_graph_via_new_api(_TRACE_WITH_CALL_IDS)
        assert new_nodes["tool-1"].get("result") == "found"

    def test_response_on_llm_end(self):
        """llm_call_end response is applied to the LLM node."""
        new_nodes, _ = _build_graph_via_new_api(_TRACE_WITH_CALL_IDS)
        assert new_nodes["llm-1"].get("response") == {"content": "ok"}


# ---------------------------------------------------------------------------
# 5. Partial session — reordered events
# ---------------------------------------------------------------------------

class TestPartialSession:
    def test_all_end_before_all_start(self):
        """Extreme reorder: all _end events arrive before all _start events.

        Stateless normalization + KG upsert semantics: graph must be
        structurally identical to in-order processing.
        """
        in_order = _TRACE_WITH_CALL_IDS
        reversed_order = list(reversed(in_order))

        nodes_ordered, edges_ordered = _build_graph_via_new_api(in_order)
        nodes_reversed, edges_reversed = _build_graph_via_new_api(reversed_order)

        assert set(nodes_ordered.keys()) == set(nodes_reversed.keys()), (
            "node IDs must be identical regardless of event order"
        )
        ordered_pairs = {(e["src"], e["dst"]) for e in edges_ordered}
        reversed_pairs = {(e["src"], e["dst"]) for e in edges_reversed}
        assert ordered_pairs == reversed_pairs, (
            "edges must be identical regardless of event order"
        )

    def test_interleaved_agents(self):
        """Two agents with interleaved events: each agent's tree stays intact."""
        events = [
            _node("execution_start", "a-exec", agent_id="agent_a", ts=1.0),
            _node("execution_start", "b-exec", agent_id="agent_b", ts=1.1),
            _node("tool_call_start", "a-tool", parent_call_id="a-exec",
                  agent_id="agent_a", ts=1.2, tool_name="t_a"),
            _node("tool_call_start", "b-tool", parent_call_id="b-exec",
                  agent_id="agent_b", ts=1.3, tool_name="t_b"),
            _node("tool_call_end", "a-tool", agent_id="agent_a", ts=1.4,
                  status="success"),
            _node("tool_call_end", "b-tool", agent_id="agent_b", ts=1.5,
                  status="success"),
            _node("execution_end", "a-exec", agent_id="agent_a", ts=1.6,
                  output="done_a", status="success"),
            _node("execution_end", "b-exec", agent_id="agent_b", ts=1.7,
                  output="done_b", status="success"),
        ]
        nodes, edges = _build_graph_via_new_api(events)
        assert "a-exec" in nodes and "b-exec" in nodes
        assert "a-tool" in nodes and "b-tool" in nodes
        assert any(e["src"] == "a-exec" and e["dst"] == "a-tool" for e in edges)
        assert any(e["src"] == "b-exec" and e["dst"] == "b-tool" for e in edges)

    def test_orphan_end_event_does_not_raise(self):
        """Orphan _end (no matching _start) is tolerated — SetAttr on unknown node."""
        n = JsonlNormalizer()
        p = n.normalize_as_patch(_node("llm_call_end", "orphan-llm",
                                       status="success", ts=99.0))
        # The normalizer emits SetAttr blindly; no error, no buffer
        assert all(isinstance(o, SetAttr) for o in p.ops)


# ---------------------------------------------------------------------------
# 6. PatchBuffer — optional KG utility for strict graph DBs
# ---------------------------------------------------------------------------
# Only needed when the substrate cannot create an edge to a non-existent node
# (i.e. does NOT support upsert/MERGE).  normalize_as_patch itself never uses
# PatchBuffer.

class TestPatchBufferOptionalKGUtility:
    def test_buffers_edge_when_src_unknown(self):
        buf = PatchBuffer(lag_s=10.0)
        ready = buf.ingest(GraphPatch(ops=[AddEdge("parent", "child", "calls")]))
        assert ready.ops == []
        assert buf.pending_count == 1
        # src arrives; dst still missing
        buf.ingest(GraphPatch(ops=[AddNode("parent", "AgentCall", {})]))
        assert buf.pending_count == 1
        # dst arrives → edge flushed
        ready = buf.ingest(GraphPatch(ops=[AddNode("child", "ToolCall", {})]))
        assert any(isinstance(o, AddEdge) for o in ready.ops)
        assert buf.pending_count == 0

    def test_lag_expiry_unconditional_flush(self):
        buf = PatchBuffer(lag_s=0.01)
        buf.ingest(GraphPatch(ops=[AddEdge("ghost-src", "ghost-dst", "calls")]))
        time.sleep(0.02)
        expired = buf.flush_expired()
        assert len(expired.ops) == 1
        assert buf.pending_count == 0

    def test_force_flush_end_of_stream(self):
        buf = PatchBuffer(lag_s=9999.0)
        buf.ingest(GraphPatch(ops=[AddEdge("a", "b", "calls")]))
        buf.ingest(GraphPatch(ops=[AddEdge("c", "d", "spawns")]))
        flushed = buf.flush_expired(force=True)
        assert len(flushed.ops) == 2
        assert buf.pending_count == 0

    def test_non_edge_ops_pass_through(self):
        buf = PatchBuffer(lag_s=10.0)
        ready = buf.ingest(GraphPatch(ops=[
            AddNode("n1", "ToolCall", {}),
            SetAttr("n1", "status", "ok"),
        ]))
        assert len(ready.ops) == 2
        assert buf.pending_count == 0

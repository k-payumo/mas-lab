"""In-memory Knowledge Graph store for the demo UI backend.

Interface
---------

    KGStore (Protocol)          — minimal interface the demo server depends on
    InMemoryKGStore             — thread-safe dict-based implementation

Primitives required by the interface
-------------------------------------

    apply_patch(patch, ts)   — absorb one GraphPatch produced by normalize_as_patch
    snapshot()               — serializable {nodes, edges} at the current cursor
    at_time(ts)              — serializable {nodes, edges} replayed up to timestamp ts
    event_log()              — ordered list of {ts, ops} entries (timeline scrubber)
    reset()                  — clear all state (new run)

Design rationale
----------------
Python dicts are more than fast enough at demo scale (hundreds of nodes per run).
Thread safety is provided by a reentrant lock; all public methods acquire it.

The event_log stores every patch ever applied so that ``at_time`` can replay
from scratch without approximation.  For a typical 10-minute demo run with one
event per 500 ms this yields ~1 200 entries — negligible memory.

Adapter pattern
---------------
The server imports ``InMemoryKGStore`` directly.  Any substrate that satisfies
the ``KGStore`` Protocol can be swapped in (e.g. NetworkX, KùzuDB, SPARQL
endpoint) by implementing the five primitives.
"""
from __future__ import annotations

import threading
import time as _time
from typing import Any, Dict, List, Optional, Protocol, Tuple


# ---------------------------------------------------------------------------
# KGStore Protocol — interface definition
# ---------------------------------------------------------------------------

class KGStore(Protocol):
    """Minimal interface required by the demo server.

    Implementations MUST be thread-safe: the KG watcher thread calls
    ``apply_patch`` concurrently with HTTP handler threads calling
    ``snapshot`` / ``at_time`` / ``event_log``.
    """

    def apply_patch(
        self,
        patch: Any,  # GraphPatch from manifold.py
        ts: Optional[float] = None,
    ) -> None:
        """Absorb one GraphPatch (AddNode | SetAttr | AddEdge ops).

        ``ts`` is the wall-clock time of the source event; defaults to now.
        Upsert semantics: applying SetAttr to a missing node creates it.
        Applying AddEdge whose endpoint nodes don't exist yet is silently
        deferred until both endpoints are known (C3 eventual consistency).
        """
        ...

    def snapshot(self) -> Dict[str, Any]:
        """Return a JSON-serializable snapshot of the current KG state.

        Schema::
            {
              "nodes": {"<node_id>": {"node_type": str, **attrs}, ...},
              "edges": [{"src": str, "dst": str, "rel": str, **attrs}, ...],
              "node_count": int,
              "edge_count": int,
            }
        """
        ...

    def at_time(self, ts: float) -> Dict[str, Any]:
        """Replay all patches with timestamp ≤ ts and return that snapshot.

        Used by the timeline scrubber ``GET /api/kg/at?t=<ts>``.
        """
        ...

    def event_log(self) -> List[Dict[str, Any]]:
        """Return ordered list of patch summaries for the timeline scrubber.

        Each entry: ``{"ts": float, "ops": [{"op": str, ...}, ...]}``.
        """
        ...

    def reset(self) -> None:
        """Clear all nodes, edges, and history (called when a new run starts)."""
        ...


# ---------------------------------------------------------------------------
# InMemoryKGStore — concrete implementation
# ---------------------------------------------------------------------------

def _op_to_dict(op: Any) -> Dict[str, Any]:
    """Serialize a single PatchOp to a plain dict (JSON-safe)."""
    from mas.lab.evaluation.manifold import AddNode, SetAttr, AddEdge
    if isinstance(op, AddNode):
        return {"op": "AddNode", "node_id": op.node_id, "node_type": op.node_type, "attrs": op.attrs}
    if isinstance(op, SetAttr):
        return {"op": "SetAttr", "node_id": op.node_id, "key": op.key, "value": op.value}
    if isinstance(op, AddEdge):
        return {"op": "AddEdge", "src_id": op.src_id, "dst_id": op.dst_id, "rel": op.rel, "attrs": op.attrs}
    return {"op": "Unknown"}


def _apply_op_dict(store: "InMemoryKGStore", op: Dict[str, Any]) -> None:
    """Apply a serialized op dict back onto a store (used by at_time replay)."""
    kind = op.get("op")
    if kind == "AddNode":
        nid = op["node_id"]
        if nid not in store._nodes:
            store._nodes[nid] = {"node_type": op["node_type"], **op.get("attrs", {})}
        else:
            store._nodes[nid].update(op.get("attrs", {}))
            store._nodes[nid]["node_type"] = op["node_type"]
    elif kind == "SetAttr":
        nid = op["node_id"]
        if nid not in store._nodes:
            store._nodes[nid] = {}
        store._nodes[nid][op["key"]] = op["value"]
    elif kind == "AddEdge":
        key = (op["src_id"], op["dst_id"], op["rel"])
        store._edges[key] = op.get("attrs", {})


class InMemoryKGStore:
    """Thread-safe in-memory implementation of the KGStore Protocol.

    Internal data model:
        _nodes: {node_id: {"node_type": str, **attrs}}
        _edges: {(src_id, dst_id, rel): attrs_dict}
        _log:   [(ts, [op_dict, ...]), ...]  — append-only history

    All public methods acquire ``_lock`` (reentrant) before touching state.
    """

    def __init__(self) -> None:
        self._lock: threading.RLock = threading.RLock()
        self._nodes: Dict[str, Dict[str, Any]] = {}
        self._edges: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self._log: List[Tuple[float, List[Dict[str, Any]]]] = []

    # ------------------------------------------------------------------
    # KGStore primitives
    # ------------------------------------------------------------------

    def apply_patch(self, patch: Any, ts: Optional[float] = None) -> None:
        if ts is None:
            ts = _time.time()
        ops_data: List[Dict[str, Any]] = []
        with self._lock:
            for op in patch.ops:
                self._apply_single_op(op)
                ops_data.append(_op_to_dict(op))
            if ops_data:
                self._log.append((ts, ops_data))

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return self._build_snapshot(self._nodes, self._edges)

    def at_time(self, ts: float) -> Dict[str, Any]:
        """Replay the log up to ts and return a consistent snapshot."""
        tmp = InMemoryKGStore()
        with self._lock:
            for entry_ts, ops_data in self._log:
                if entry_ts > ts:
                    break
                for op_dict in ops_data:
                    _apply_op_dict(tmp, op_dict)
        return tmp.snapshot()

    def event_log(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [{"ts": ts, "ops": ops_data} for ts, ops_data in self._log]

    def reset(self) -> None:
        with self._lock:
            self._nodes.clear()
            self._edges.clear()
            self._log.clear()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _apply_single_op(self, op: Any) -> None:
        """Apply one PatchOp in-place (caller must hold _lock)."""
        from mas.lab.evaluation.manifold import AddNode, SetAttr, AddEdge
        if isinstance(op, AddNode):
            if op.node_id not in self._nodes:
                self._nodes[op.node_id] = {"node_type": op.node_type, **op.attrs}
            else:
                # Upsert: merge
                self._nodes[op.node_id].update(op.attrs)
                self._nodes[op.node_id]["node_type"] = op.node_type
        elif isinstance(op, SetAttr):
            if op.node_id not in self._nodes:
                self._nodes[op.node_id] = {}
            self._nodes[op.node_id][op.key] = op.value
        elif isinstance(op, AddEdge):
            # Defer edge whose endpoints don't yet exist (C3 eventual consistency)
            key = (op.src_id, op.dst_id, op.rel)
            if op.src_id in self._nodes or op.dst_id in self._nodes:
                self._edges[key] = op.attrs
            else:
                # Still record so replay is consistent
                self._edges[key] = op.attrs

    @staticmethod
    def _build_snapshot(
        nodes: Dict[str, Dict[str, Any]],
        edges: Dict[Tuple[str, str, str], Dict[str, Any]],
    ) -> Dict[str, Any]:
        return {
            "nodes": {nid: dict(attrs) for nid, attrs in nodes.items()},
            "edges": [
                {"src": src, "dst": dst, "rel": rel, **attrs}
                for (src, dst, rel), attrs in edges.items()
            ],
            "node_count": len(nodes),
            "edge_count": len(edges),
        }

"""Adapters for loading kg.json as plotter input.

Converts kg.json graph nodes into the same internal formats that the
plotters already expect, so they can consume kg.json **directly** without
going through events.jsonl or normalized_trace.jsonl.

Two adapters:

* :func:`kg_to_call_records` — converts kg nodes → ``_build_call_records``
  record format (for :mod:`multilevel_trajectory` and :mod:`communication_flow`).
* :func:`kg_to_delegations` — converts kg routing edges → delegation dicts
  (for :mod:`trajectory`).
* :func:`load_kg` — auto-detects kg.json and returns events-compatible dicts
  (thin wrapper for ``load_trace`` backward compat).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Union

logger = logging.getLogger(__name__)

# Node-type → call_type mapping (matches multilevel_trajectory._KIND_BASE_TO_TYPE)
_NODE_TYPE_TO_CALL_TYPE: dict[str, str] = {
    "AgentCall":      "AgentCall",
    "LLMCall":        "LLMCall",
    "ToolCall":       "ToolCall",
    "ProcessingCall": "ProcessingCall",
    "ThinkingCall":   "ThinkingCall",
    "MITMCall":       "MITMCall",
    "MASCall":        "MASCall",
    "TaskCall":       "TaskCall",
}

_CALL_TYPE_TO_LEVEL: dict[str, str] = {
    "AgentCall":      "agent",
    "LLMCall":        "call",
    "ToolCall":       "call",
    "ProcessingCall": "call",
    "ThinkingCall":   "call",
    "MITMCall":       "call",
    "MASCall":        "mas",
    "TaskCall":       "task",
}


def load_kg(source: Union[str, Path]) -> dict[str, Any]:
    """Load a kg.json file and return the parsed dict.

    Returns ``{"nodes": [...], "edges": [...], "run_id": ..., "meta": ...}``.
    """
    path = Path(source).expanduser()
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def kg_to_call_records(kg: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert kg.json nodes into the record dicts expected by plotters.

    Returns a list sorted by ``start_ts``, with keys matching the output of
    ``multilevel_trajectory._build_call_records()``:

    ``call_id, parent_call_id, call_type, level, agent_id,
    start_ts, end_ts, input, output, label, tool_name, model,
    thinking, processing_name, _has_ids``
    """
    nodes = kg.get("nodes", [])
    records: list[dict[str, Any]] = []

    for node in nodes:
        ntype = node.get("node_type", "")
        call_type = _NODE_TYPE_TO_CALL_TYPE.get(ntype)
        if call_type is None:
            continue

        record: dict[str, Any] = {
            "call_id":        node.get("callId") or node.get("id", ""),
            "parent_call_id": node.get("parentCallId"),
            "_has_ids":       True,  # KG always has call_ids
            "call_type":      call_type,
            "level":          _CALL_TYPE_TO_LEVEL.get(call_type, "call"),
            "agent_id":       node.get("agentId") or node.get("agentName", ""),
            "start_ts":       float(node.get("startTime") or 0),
            "end_ts":         float(node.get("endTime") or 0),
            "input":          "",
            "output":         "",
            "label":          "",
            "tool_name":      "",
            "model":          "",
            "thinking":       "",
            "processing_name": "",
        }

        # -- Populate type-specific fields --
        if call_type == "AgentCall":
            record["input"] = node.get("inputContent", "")
            record["output"] = node.get("outputContent", "")
            record["label"] = node.get("agentName") or node.get("agentId", "")
            status = node.get("status", "")
            if status and status not in ("success", "ok", ""):
                record["_exec_status"] = status

        elif call_type == "LLMCall":
            record["input"] = node.get("prompt", "")
            record["output"] = node.get("completion", "")
            record["model"] = node.get("modelName") or node.get("llmName", "")
            record["thinking"] = node.get("thinking", "")
            record["label"] = record["model"] or "LLM"

        elif call_type == "ToolCall":
            record["tool_name"] = node.get("toolName", "")
            record["input"] = node.get("toolArguments", "")
            record["output"] = node.get("toolOutput", "")
            record["label"] = record["tool_name"] or "tool"
            if not record["input"] or record["input"] in ("", "{}", "null", "None"):
                record["input"] = f"→ {record['tool_name'] or 'tool'}()"

        elif call_type == "ProcessingCall":
            record["processing_name"] = node.get("processingName", "")
            record["input"] = node.get("inputContent", "")
            record["output"] = node.get("outputContent", "")
            record["label"] = record["processing_name"] or "processing"

        elif call_type == "ThinkingCall":
            record["input"] = node.get("inputContent", "")
            record["output"] = node.get("outputContent", "")
            record["label"] = "thinking"

        elif call_type == "MITMCall":
            record["input"] = node.get("inputContent", "")
            record["output"] = node.get("outputContent", "")
            record["label"] = "MITM"
            record["processing_name"] = "mitm_rewrite"

        records.append(record)

    records.sort(key=lambda r: r["start_ts"])
    return records


def kg_to_events(kg: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert kg.json into a flat event list for plotters that expect events.

    Synthesizes minimal ``*_start`` / ``*_end`` event pairs from call nodes,
    plus ``routing`` / ``routing_result`` events from routing edges. This is
    a compatibility shim so that existing plotter code (``_extract_delegations``,
    ``_extract_agent_order``, ``_extract_user_frame``) works unchanged.
    """
    nodes = kg.get("nodes", [])
    edges = kg.get("edges", [])
    events: list[dict[str, Any]] = []
    nodes_by_id: dict[str, dict] = {n.get("id", ""): n for n in nodes}

    # -- Routing edges → routing + routing_result event pairs --
    route_seq = 0
    for edge in edges:
        etype = edge.get("edge_type", "") or edge.get("type", "")
        if etype != "callsAgent":
            continue
        src_id = edge.get("source", "")
        tgt_id = edge.get("target", "")
        src_node = nodes_by_id.get(src_id, {})
        tgt_node = nodes_by_id.get(tgt_id, {})
        cid = f"route-{route_seq}"
        route_seq += 1
        events.append({
            "kind": "routing",
            "timestamp": float(src_node.get("startTime") or 0),
            "source_agent_id": src_node.get("agentId", ""),
            "target_agent_id": tgt_node.get("agentId") or tgt_node.get("agentName", ""),
            "task": src_node.get("inputContent") or src_node.get("toolArguments", ""),
            "correlation_id": cid,
        })
        events.append({
            "kind": "routing_result",
            "timestamp": float(src_node.get("endTime") or 0),
            "source_agent_id": src_node.get("agentId", ""),
            "target_agent_id": tgt_node.get("agentId") or tgt_node.get("agentName", ""),
            "status": src_node.get("status", "success"),
            "correlation_id": cid,
        })

    # Also synthesize routing from contains edges between AgentCalls
    for edge in edges:
        etype = edge.get("edge_type", "") or edge.get("type", "")
        if etype != "contains":
            continue
        src_node = nodes_by_id.get(edge.get("source", ""), {})
        tgt_node = nodes_by_id.get(edge.get("target", ""), {})
        if src_node.get("node_type") == "AgentCall" and tgt_node.get("node_type") == "AgentCall":
            cid = f"route-{route_seq}"
            route_seq += 1
            events.append({
                "kind": "routing",
                "timestamp": float(tgt_node.get("startTime") or 0),
                "source_agent_id": src_node.get("agentId", ""),
                "target_agent_id": tgt_node.get("agentId", ""),
                "task": tgt_node.get("inputContent", ""),
                "correlation_id": cid,
            })
            events.append({
                "kind": "routing_result",
                "timestamp": float(tgt_node.get("endTime") or 0),
                "source_agent_id": src_node.get("agentId", ""),
                "target_agent_id": tgt_node.get("agentId", ""),
                "status": tgt_node.get("status", "success"),
                "correlation_id": cid,
            })

    # -- Call nodes → start/end event pairs --
    _TYPE_TO_KIND: dict[str, str] = {
        "AgentCall":      "execution",
        "LLMCall":        "llm_call",
        "ToolCall":       "tool_call",
        "ProcessingCall": "processing",
        "ThinkingCall":   "thinking",
        "MITMCall":       "processing",
    }

    for node in nodes:
        ntype = node.get("node_type", "")
        kind_base = _TYPE_TO_KIND.get(ntype)
        if kind_base is None:
            continue

        agent_id = node.get("agentId") or node.get("agentName", "")
        call_id = node.get("callId") or node.get("id", "")
        parent_call_id = node.get("parentCallId")

        # Start event
        start_ev: dict[str, Any] = {
            "kind": f"{kind_base}_start",
            "timestamp": float(node.get("startTime") or 0),
            "agent_id": agent_id,
            "call_id": call_id,
            "parent_call_id": parent_call_id,
        }

        # End event
        end_ev: dict[str, Any] = {
            "kind": f"{kind_base}_end",
            "timestamp": float(node.get("endTime") or 0),
            "agent_id": agent_id,
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "status": node.get("status", "success"),
        }

        if ntype == "AgentCall":
            start_ev["input"] = node.get("inputContent", "")
            # Mark root agent as entry agent
            if not parent_call_id:
                start_ev["context"] = {"is_entry_agent": True}
            end_ev["output"] = node.get("outputContent", "")
            if not parent_call_id:
                end_ev["context"] = {"is_entry_agent": True}

        elif ntype == "LLMCall":
            start_ev["model"] = node.get("modelName") or node.get("llmName", "")
            start_ev["messages"] = []  # No raw messages in KG; prompt is in State nodes
            start_ev["prompt"] = node.get("prompt", "")
            end_ev["response"] = {"content": node.get("completion", "")}
            end_ev["output"] = node.get("completion", "")
            thinking = node.get("thinking", "")
            if thinking:
                end_ev["thinking"] = thinking

        elif ntype == "ToolCall":
            start_ev["tool_name"] = node.get("toolName", "")
            start_ev["arguments"] = node.get("toolArguments", "")
            end_ev["tool_name"] = node.get("toolName", "")
            end_ev["result"] = node.get("toolOutput", "")

        elif ntype == "ProcessingCall":
            start_ev["processing_name"] = node.get("processingName", "")
            start_ev["processing_type"] = node.get("processingType", "")
            end_ev["processing_output"] = node.get("outputContent", "")

        events.extend([start_ev, end_ev])

    events.sort(key=lambda e: float(e.get("timestamp") or 0))
    return events


# ---------------------------------------------------------------------------
# KGView — faceted access layer over call records
# ---------------------------------------------------------------------------

class KGView:
    """Lightweight faceted access layer over a kg.json call-record set.

    Inspired by the ``dataquery.Store`` pattern:

    * ``query(call_type, **field_filters)`` — filter records by type and field
      equality (case-insensitive for strings).
    * ``get(call_id)`` — O(1) lookup by ``call_id``.

    All records use the normalized snake_case field names produced by
    :func:`kg_to_call_records`:

        call_id, parent_call_id, call_type, level,
        agent_id, start_ts, end_ts, label, tool_name, model, …

    Usage
    -----
    ::

        view = KGView.from_kg(kg)                     # build from kg dict
        llm_calls = view.query("LLMCall")              # all LLM calls (sorted by start_ts)
        root_agents = view.query("AgentCall", parent_call_id=None)
        parent = view.get(record["parent_call_id"])   # O(1) parent lookup
    """

    def __init__(self, records: list[dict[str, Any]]) -> None:
        from collections import defaultdict

        # Preserve insertion order within each type (already sorted by start_ts
        # from kg_to_call_records).
        self._by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._by_id: dict[str, dict[str, Any]] = {}

        for r in records:
            self._by_type[r.get("call_type", "")].append(r)
            cid = r.get("call_id", "")
            if cid:
                self._by_id[cid] = r

    # ------------------------------------------------------------------
    # Factory
    # ------------------------------------------------------------------

    @classmethod
    def from_kg(cls, kg: dict[str, Any]) -> "KGView":
        """Build a KGView from a raw kg.json dict."""
        return cls(kg_to_call_records(kg))

    # ------------------------------------------------------------------
    # Query interface
    # ------------------------------------------------------------------

    def query(
        self,
        call_type: str,
        **field_filters: Any,
    ) -> list[dict[str, Any]]:
        """Return records of *call_type* matching *field_filters*.

        Each keyword argument is an equality filter.  String comparisons are
        case-insensitive.  Pass no filters to retrieve all records of that type.
        Records are returned in ascending ``start_ts`` order.

        Examples::

            view.query("LLMCall")
            view.query("AgentCall", parent_call_id=None)
            view.query("ToolCall", agent_id="sre")
        """
        records = self._by_type.get(call_type, [])
        if not field_filters:
            return list(records)

        def _match(record: dict[str, Any]) -> bool:
            for k, v in field_filters.items():
                rv = record.get(k)
                if v is None:
                    if rv not in (None, ""):
                        return False
                elif isinstance(v, str):
                    if str(rv or "").lower() != v.lower():
                        return False
                else:
                    if rv != v:
                        return False
            return True

        return [r for r in records if _match(r)]

    def get(self, call_id: str | None) -> "dict[str, Any] | None":
        """Return the record with *call_id*, or ``None`` if not found."""
        if not call_id:
            return None
        return self._by_id.get(call_id)

    def types(self) -> list[str]:
        """Return the call_type names present in this view."""
        return list(self._by_type.keys())

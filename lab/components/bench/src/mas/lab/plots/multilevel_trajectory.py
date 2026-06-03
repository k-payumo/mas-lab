"""Multilevel trajectory plot.

Pipeline
--------
::

    events (list[dict])
        │
        ▼  _build_call_records
    records (list[dict])        ← typed execution records, paired start/end, call_id assigned
        │
        ▼  _build_call_tree
    children_of, parent_of      ← immediate parent–child by timestamp containment
        │
        ├─▶  _make_agent_sequence   ← DFS on agent subtree → flat ordered fragments
        └─▶  _make_call_sequence    ← direct call children of each agent fragment
        │
        ▼  _build_dag
    (state_reg, lanes)          ← StateNode registry + LaneDef sequences
        │
         ┌──────────┴──────────┐
         ▼                     ▼
      _render_svg         _build_chart_data + assets/multilevel.html

Public entry point: ``plot_multilevel_trajectory(trace, fmt, ...)``
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

from mas.lab.plots.palette import PALETTE
from mas.lab.plots.trajectory import load_trace
from mas.lab.plots._trajectory_validator import validate_trajectory_dag

__all__ = ["load_trace", "plot_multilevel_trajectory"]


# ---------------------------------------------------------------------------
# Kind → call type mapping
# ---------------------------------------------------------------------------

_KIND_BASE_TO_TYPE: dict[str, str] = {
    "mas_call":          "MASCall",
    "execution":         "AgentCall",
    "llm_call":          "LLMCall",
    "tool_call":         "ToolCall",
    "memory_call":       "MemoryCall",
    "memory_store":      "MemoryCall",
    "memory_retrieve":   "MemoryCall",
    "rag_query":         "RAGQuery",
    "processing_call":   "ProcessingCall",
    "skill_execution":   "ProcessingCall",
    "network_call":      "ToolCall",
    # Shorter aliases emitted by some runtime versions
    "processing":        "ProcessingCall",
    "skill_call":        "ProcessingCall",
    "skill":             "ProcessingCall",
}

_CALL_TYPE_TO_LEVEL: dict[str, str] = {
    "MASCall":          "mas",
    "AgentCall":        "agent",
    "LLMCall":          "call",
    "ToolCall":         "call",
    "MemoryCall":       "call",
    "RAGQuery":         "call",
    "ProcessingCall":   "call",
    "MITMCall":         "call",
    "ThinkingCall":     "thinking",
    "ThinkingEmit":     "thinking",
}

# Canonical visual properties of each call type — owned by the model so
# renderers never need to switch on call type names.
TYPE_COLOR: dict[str, str] = {
    "Session":        PALETTE["session"],
    "MASCall":        PALETTE["mas"],
    "HITL":           "#0284c7",
    "AgentCall":      PALETTE["agent"],
    "LLMCall":        PALETTE["llm"],
    "ToolCall":       PALETTE["tool"],
    "MemoryCall":     PALETTE["memory"],
    "RAGQuery":       PALETTE["rag"],
    "ProcessingCall": PALETTE["processing"],
    "MITMCall":       "#dc2626",   # red-600 — fault injection
    "ThinkingCall":   "#7c3aed",   # violet
    "ThinkingEmit":   "#4c1d95",   # indigo-900 — LLM output emission phase
}

TYPE_LABEL: dict[str, str] = {
    "Session":        "Session",
    "MASCall":        "MAS",
    "HITL":           "HITL",
    "AgentCall":      "Agent",
    "LLMCall":        "LLM",
    "ToolCall":       "Tool",
    "MemoryCall":     "Mem",
    "RAGQuery":       "RAG",
    "ProcessingCall": "Proc",
    "MITMCall":       "MITM",
    "ThinkingCall":   "Think",
    "ThinkingEmit":   "Emit",
}

# Tolerance used exclusively for tree-traversal containment comparisons
# (NOT for bucketing or merging timestamps).
_TS_TOL: float = 0.05

# Icons for instant (≈0-duration) call types — rendered on top of state boxes.
_INSTANT_ICON: dict[str, str] = {
    "ProcessingCall": "⚙",
    "MITMCall":       "⚠",
    "ToolCall":       "⚡",
}
_INSTANT_ICON_DEFAULT = "⊕"

# Short display labels for each processing_type (§3.20.3).
_PROC_TYPE_LABEL: dict[str, str] = {
    "prompt_engineering":     "⚙ prompt",
    "system_prompt":          "⚙ sys",
    "skill_catalog":          "⚙ skills",
    "memory":                 "⚙ mem↓",
    "memory_injection":       "⚙ mem↓",
    "knowledge_base":         "⚙ kb↓",
    "ontology_injection":     "⚙ onto↓",
    "agents":                 "⚙ agents",
    "tools":                  "⚙ tools",
    "context_injection":      "⚙ ctx↓",
    "context_compression":    "⚙ compr",
    "context_paging":         "⚙ page",
    "context_delegation_out": "⚙ ctx→",
    "context_delegation_in":  "⚙ ctx←",
    "content_propagation":    "⚙ prop",
    "mitm_rewrite":           "⚠ MITM",
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class StateNode:
    """A shared state node — one instance per distinct timestamp.

    States are shared across lanes: two lanes that both have an execution
    record boundary at the same timestamp reference the *same* ``StateNode``
    object.  The renderer draws a vertical dashed connector between lanes
    that share a state.

    ``hover`` is the global fallback content (highest-priority level wins).
    ``hover_by_lane`` stores per-lane overrides so each lane shows its own
    content — e.g. the Agent lane shows agent output while the Calls lane
    shows call input at the same shared state boundary.

    ``is_user_entry`` / ``is_user_exit`` mark the session boundary states.
    The renderer may draw them as stickman actor shapes.
    """
    ts:            float
    hover:         str  = ""
    hover_by_lane: dict = field(default_factory=dict)  # lane_id → hover text
    node_id:       str  = ""
    is_user_entry: bool = False
    is_user_exit:  bool = False
    label_override: str = ""  # e.g. "S2a" for thinking sub-states; overrides S{n} when non-empty
    is_lane_restart: bool = False  # thinking lane: breaks lifeline at agent boundary
    is_connector_only: bool = False  # injected for sharedBuckets — rendered as invisible dot (no box)
    is_interrupted: bool = False  # agent had no execution_end — trace was cut while running
    is_error:       bool = False  # execution_end.status was non-success
    is_fork:        bool = False  # parallel fork point (two agents branch here)
    is_join:        bool = False  # parallel join point (two branches merge here)
    parallel_group_id: str  = ""  # non-empty when this state is a fork/join boundary
    parallel_size:     int  = 0   # number of parallel branches at this fork/join
    cpr_data:  list = field(default_factory=list)  # CPR parts inherited from preceding ProcessingCall
    model:     str  = ""  # model name inherited from the LLM call record

    def __post_init__(self) -> None:
        if not self.node_id:
            self.node_id = f"s-{self.ts:.3f}"


@dataclass
class TransNode:
    """A transition node — one per execution record, belongs to exactly one lane."""
    node_id:   str
    call_type: str
    label:     str
    start_ts:  float
    end_ts:    float
    level:     str
    agent_id:  str
    seq:       int
    hover_in:   str  = ""
    hover_out:  str  = ""
    is_instant: bool = False  # True when call_type=="ProcessingCall" and duration ≈ 0
    cpr_data:  list = field(default_factory=list)  # structured CPR parts for rich JS rendering
    model:     str  = ""
    parallel_group_id: str = ""  # non-empty for transitions inside a parallel fork group
    parallel_rank:     int = 0   # 0-based branch index within the parallel group
    parallel_size:     int = 0   # total number of branches in the parallel group

    @property
    def color(self) -> str:
        return TYPE_COLOR.get(self.call_type, "#475569")


@dataclass
class LaneDef:
    """One horizontal swim lane.

    ``sequence`` is a strict alternating list  ``[StateNode, TransNode,
    StateNode, TransNode, …, StateNode]``.  Two consecutive ``StateNode``
    items never appear without a ``TransNode`` between them.
    """
    lane_id:  str
    level:    str
    label:    str
    sequence: list = field(default_factory=list)
    connector_only_ts: set = field(default_factory=set)
    parallel_spans: list = field(default_factory=list)  # [{startTs, endTs, size}, …]


# ---------------------------------------------------------------------------
# Stage 1 — Event parsing: events → typed execution records
# ---------------------------------------------------------------------------

def _build_call_records(events: list[dict]) -> list[dict]:
    """Pair ``*_start`` / ``*_end`` events into typed execution record dicts.

    Each record has the keys::

        call_id, parent_call_id, call_type, level, agent_id,
        start_ts, end_ts, input, output, label, tool_name, model

    When the runtime emits ``call_id`` / ``parent_call_id`` on the event
    (observability_plugin ≥ v2), those values are used verbatim.  Older
    traces that lack these fields fall back to synthetic ids so that
    ``_build_call_tree`` can still use its timestamp-containment path.
    """
    records: list[dict] = []
    open_calls: dict[tuple, list[dict]] = defaultdict(list)
    call_seq:   dict[tuple, int]        = defaultdict(int)

    for ev in sorted(events, key=lambda e: float(e.get("timestamp") or 0)):
        kind      = ev.get("kind", "")
        kind_base = kind.replace("_start", "").replace("_end", "")
        agent_id  = ev.get("agent_id", "")
        tool_name = ev.get("tool_name", "")
        call_type = _KIND_BASE_TO_TYPE.get(kind_base)
        if call_type is None:
            continue
        # Promote MITM processing calls to a dedicated visual type.
        if call_type == "ProcessingCall" and ev.get("processing_type") == "mitm_rewrite":
            call_type = "MITMCall"
        key = (agent_id, kind_base, tool_name)

        if kind.endswith("_start"):
            seq = call_seq[key]
            call_seq[key] += 1
            record: dict[str, Any] = {
                "call_id":        ev.get("call_id") or f"{kind_base}-{agent_id}-{seq}",
                "parent_call_id": ev.get("parent_call_id"),  # None for roots / old traces
                "_has_ids":  "call_id" in ev,  # True when runtime emitted the field
                "call_type": call_type,
                "level":     _CALL_TYPE_TO_LEVEL.get(call_type, "call"),
                "agent_id":  agent_id,
                "start_ts":  float(ev.get("timestamp") or 0),
                "end_ts":    0.0,
                "input":     ev.get("input") or ev.get("prompt") or "",
                "output":    "",
                "label":     _build_call_label(call_type, ev),
                "tool_name": tool_name,
                "model":     ev.get("model", ""),
                "thinking":  "",
                "processing_name": ev.get("processing_name", "") if call_type == "ProcessingCall" else "",
            }
            # Preserve per-actor context segments from ProcessingCall events
            # so the trajectory card can build CPR data directly.
            if call_type == "ProcessingCall" and ev.get("segments"):
                record["segments"] = ev["segments"]
            if call_type == "LLMCall" and ev.get("messages"):
                msgs = ev["messages"]
                if isinstance(msgs, list) and msgs:
                    lines: list[str] = []
                    for m in msgs:
                        role = m.get("role", "?")
                        if role == "tool":
                            continue
                        content = m.get("content") or ""
                        if isinstance(content, list):
                            content = " ".join(
                                p.get("text", "") for p in content if isinstance(p, dict)
                            )
                        if not content:
                            continue
                        lines.append(f"[{role.upper()}]\n{str(content)}")
                    record["input"] = "\n\n---\n\n".join(lines)
            if call_type == "ToolCall" and not record["input"]:
                # tool_call_start stores params in 'arguments', not 'input'
                raw_args = ev.get("arguments")
                if raw_args is not None and str(raw_args).strip() not in ("", "None", "null", "{}"):
                    record["input"] = str(raw_args)
                else:
                    # At minimum show which tool is being called
                    record["input"] = f"→ {ev.get('tool_name') or 'tool'}()"
            if call_type == "ProcessingCall" and not record["input"]:
                # Fallback: reconstruct a readable summary from the extra fields
                # emitted by the runtime (sections, evicted_sections, etc.).
                _pt = ev.get("processing_type", "")
                if _pt == "memory_injection":
                    _n = len(ev.get("sections") or [])
                    _t = ev.get("tokens") or 0
                    record["input"] = f"{_n} section{'s' if _n != 1 else ''} · {_t} tok"
                elif _pt == "ontology_injection":
                    _n = len(ev.get("sections") or [])
                    record["input"] = f"{_n} section{'s' if _n != 1 else ''}"
                elif _pt == "context_compression":
                    _n = len(ev.get("evicted_sections") or [])
                    _t = ev.get("evicted_tokens") or 0
                    record["input"] = f"{_n} evicted · {_t} tok"
                elif _pt == "context_paging":
                    _n = ev.get("summarized_turns") or 0
                    record["input"] = f"{_n} turn{'s' if _n != 1 else ''} summarized"
                elif _pt:
                    record["input"] = _pt
            open_calls[key].append(record)

        elif kind.endswith("_end") and open_calls[key]:
            # Match by call_id when the runtime emitted it on the end event
            # (avoids wrong pairing for nested same-type calls, e.g. a tool
            # wrapping sub-tool-calls that all share the same key).
            # Fallback: FIFO (older traces that omit call_id on _end events).
            _end_cid = ev.get("call_id")
            record = None
            if _end_cid:
                for _ix, _r in enumerate(open_calls[key]):
                    if _r.get("call_id") == _end_cid:
                        record = open_calls[key].pop(_ix)
                        break
            if record is None:
                record = open_calls[key].pop(0)
            record["end_ts"] = float(ev.get("timestamp") or 0)
            _ex_status = ev.get("status") or "success"
            if _ex_status not in ("success", "ok", ""):
                record["_exec_status"] = _ex_status
            out = ev.get("output") or ev.get("result") or ""
            if call_type == "LLMCall":
                _thinking = ev.get("thinking") or (ev.get("response") or {}).get("thinking") or ""
                if _thinking:
                    record["thinking"] = _thinking
                resp = ev.get("response") or {}
                if isinstance(resp, dict):
                    # Support both formats:
                    #   canonical OpenAI: choices[0].message.{content, tool_calls}
                    #   flat runtime:     {content, tool_calls, usage}
                    choices = resp.get("choices") or []
                    if choices:
                        msg        = choices[0].get("message") or {}
                        content    = msg.get("content") or ""
                        tool_calls = msg.get("tool_calls") or []
                    else:
                        content    = str(resp.get("content") or "")
                        tool_calls = resp.get("tool_calls") or []

                    parts: list[str] = []
                    if content:
                        parts.append(content)
                    if tool_calls:
                        tc_lines: list[str] = []
                        for tc in tool_calls:
                            fn   = tc.get("function") or {}
                            name = fn.get("name") or tc.get("name") or "?"
                            args = fn.get("arguments") or tc.get("arguments") or ""
                            if not isinstance(args, str):
                                args = json.dumps(args, ensure_ascii=False)
                            tc_lines.append(f"[Tool call] → {name}({args})")
                        parts.append("\n".join(tc_lines))
                    if parts:
                        out = "\n\n".join(parts)
            out_str = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            record["output"] = out_str
            # Fallback: ProcessingCall output from processing_output field (end event)
            if call_type == "ProcessingCall" and not record["output"]:
                record["output"] = ev.get("processing_output") or record.get("input", "")
            records.append(record)

    # Close any records whose _end event was missing.
    for pending_list in open_calls.values():
        for rec in pending_list:
            if rec.get("end_ts", 0) <= 0:
                rec["end_ts"] = rec["start_ts"] + 1.0
                rec["_end_missing"] = True
            # Ensure parent_call_id key is always present (may be None for roots).
            rec.setdefault("parent_call_id", None)
        records.extend(pending_list)

    # Fix synthetic end_ts for governance-orphaned LLMCalls.
    # When governance fires between two llm_call_start events, the first call
    # never receives an llm_call_end and gets the placeholder end_ts of
    # start_ts + 1.0.  Replace that with the start_ts of the chronologically
    # next sibling LLMCall so that the orphan's duration is accurate (≈ the
    # time until governance handed off to the next call) and child records
    # (e.g. memory_search ToolCalls nested under the orphan) don't get their
    # boundaries inflated by _align_record_boundaries Rule 3.
    _by_parent: dict[Any, list[dict]] = defaultdict(list)
    for r in records:
        if r.get("call_type") == "LLMCall":
            _by_parent[r.get("parent_call_id")].append(r)
    for _siblings in _by_parent.values():
        if len(_siblings) < 2:
            continue
        _llm_sorted = sorted(_siblings, key=lambda r: r["start_ts"])
        for _idx, _llm in enumerate(_llm_sorted):
            if not _llm.get("_end_missing"):
                continue
            # Find the next sibling that starts strictly after this one.
            # Use a 1 ms tolerance (not _TS_TOL=50 ms) so that even rapid
            # governance short-circuits (< 50 ms) get their end_ts fixed.
            for _j in range(_idx + 1, len(_llm_sorted)):
                _nxt = _llm_sorted[_j]
                if _nxt["start_ts"] > _llm["start_ts"] + 0.001:
                    _llm["end_ts"] = _nxt["start_ts"]
                    break

    # Agent records that never received an execution_end event were still
    # executing when the trace was cut.  Using start_ts + 1.0 as their end
    # would truncate their call window and cause call-lane children to be
    # silently dropped by the _collect window filter.  Instead, extend them
    # to t_final — the last known timestamp in the trace — which is the
    # structurally correct boundary: "running until end of observation".
    _t_final = max((r["end_ts"] for r in records), default=0.0)
    for rec in records:
        if rec.get("_end_missing") and rec.get("level") == "agent":
            rec["end_ts"] = _t_final

    return sorted(records, key=lambda r: r["start_ts"])


def _build_call_label(call_type: str, ev: dict) -> str:
    _fn: dict[str, Any] = {
        "MASCall":        lambda e: e.get("mas_name") or e.get("agent_id") or "MAS",
        "AgentCall":      lambda e: e.get("agent_id") or "agent",
        "LLMCall":        lambda e: e.get("model") or "LLM",
        "ToolCall":       lambda e: e.get("tool_name") or e.get("endpoint") or "tool",
        "MemoryCall":     lambda e: e.get("memory_type") or "memory",
        "RAGQuery":       lambda e: "RAG",
        "MITMCall":       lambda e: "⚠ MITM",
        "ProcessingCall": lambda e: (
            _PROC_TYPE_LABEL.get(e.get("processing_type", ""), "")
            or e.get("processing_name")
            or e.get("skill_name")
            or "proc"
        ),
    }
    return str(_fn.get(call_type, lambda e: call_type)(ev))[:22]


def _extract_user_input(events: list[dict]) -> str:
    for ev in sorted(events, key=lambda e: float(e.get("timestamp") or 0)):
        if ev.get("kind") == "execution_start":
            ctx = ev.get("context") or {}
            if isinstance(ctx, dict) and ctx.get("is_entry_agent") and ev.get("input"):
                return str(ev["input"])
    for ev in sorted(events, key=lambda e: float(e.get("timestamp") or 0)):
        if ev.get("kind") == "execution_start" and ev.get("input"):
            return str(ev["input"])
    return ""


def _extract_final_output(events: list[dict]) -> str:
    candidates = [
        e for e in events
        if e.get("kind") == "execution_end" and (e.get("output") or e.get("payload"))
    ]
    if not candidates:
        return ""
    last = max(candidates, key=lambda e: float(e.get("timestamp") or 0))
    return str(last.get("output") or last.get("payload") or "")


# ---------------------------------------------------------------------------
# Thinking records — synthesised from LLMCall records with thinking content
# ---------------------------------------------------------------------------

def _synthesize_thinking_records(records: list[dict]) -> list[dict]:
    """Create synthetic ThinkingCall records from LLMCall records that carry thinking text.

    Thinking occupies the first ~85 % of the LLM call wall-clock duration.
    The synthetic end timestamp is:  start + (end - start) * 0.85
    """
    result: list[dict] = []
    for rec in records:
        thinking_text = rec.get("thinking", "")
        if rec.get("call_type") != "LLMCall" or not thinking_text:
            continue
        duration = rec["end_ts"] - rec["start_ts"]
        thinking_end_ts = (
            rec["start_ts"] + duration * 0.85 if duration > 0.0
            else rec["end_ts"] - 0.1
        )
        result.append({
            "call_id":        rec["call_id"] + "-thinking",
            "parent_call_id": rec["call_id"],
            "_has_ids":       True,
            # Internal field — used to retrieve the LLM call end for the thinking lane.
            "_llm_end_ts":    rec["end_ts"],
            "call_type":      "ThinkingCall",
            "level":          "thinking",
            "agent_id":       rec["agent_id"],
            "start_ts":       rec["start_ts"],
            "end_ts":         thinking_end_ts,
            # Input = the LLM prompt that triggered the thinking
            "input":          rec.get("input", ""),
            "output":         thinking_text,
            # Carry the real LLM response for the ThinkingEmit hover_out
            "llm_output":     rec.get("output", ""),
            "label":          "Think",
            "tool_name":      "",
            "model":          rec.get("model", ""),
            "thinking":       "",
        })
    return result


# ---------------------------------------------------------------------------
# Stage 2 — Call tree: records → parent–child tree
# ---------------------------------------------------------------------------

def _build_call_tree(
    records: list[dict],
) -> tuple[dict[str, list[dict]], dict[str, Optional[str]]]:
    """Compute parent–child relationships between execution records.

    Uses ``parent_call_id`` exclusively for all record types — O(n), exact.
    This is possible because the runtime now propagates ``parent_exec_call_id``
    through the task payload for every delegation (Local, A2A, gRPC…), so
    ``execution_start`` events for sub-agents carry the correct parent link
    without any temporal containment heuristic.

    Returns
    -------
    children_of : {call_id: [child_record, …]} sorted by ``start_ts``
    parent_of   : {call_id: parent_call_id or None}
    """
    children_of: dict[str, list[dict]] = defaultdict(list)
    parent_of:   dict[str, Optional[str]] = {}

    for rec in records:
        pid = rec.get("parent_call_id")
        parent_of[rec["call_id"]] = pid
        if pid is not None:
            children_of[pid].append(rec)

    for cid in children_of:
        children_of[cid].sort(key=lambda r: r["start_ts"])

    return dict(children_of), parent_of


# ---------------------------------------------------------------------------
# Stage 2b — Structural boundary alignment
# ---------------------------------------------------------------------------

def _align_record_boundaries(
    records: list[dict],
    children_of: dict[str, list[dict]],
) -> None:
    """Align start/end timestamps between parents and children using the call
    tree topology.  No timestamp thresholds — purely structural.

    Rules applied for each parent's sorted children list:

    1. **First child** → ``child.start_ts = parent.start_ts``
       The first work item begins the instant the parent begins; the delta
       between ``execution_start`` and ``llm_call_start`` is Python overhead.

    2. **Consecutive siblings** → ``child_i.end_ts = child_{i+1}.start_ts``
       Adjacent work items share exactly one boundary state; no gap or overlap.

    3. **Last child** → ``child.end_ts = parent.end_ts``
       The last work item finishes when the parent finishes.

    Modifies records in-place through the shared dicts in ``children_of``.

    Note on processing gaps: when ``ProcessingCall`` records exist in the
    call tree (e.g. per-actor context injection spans), they participate in
    Rules 1–3 and naturally occupy the gap between the agent boundary and the first
    substantive call.  When no such record exists the gap is simply absorbed
    by Rule 1/3 — the absence is detectable by the caller via
    ``_make_call_sequence`` returning no ProcessingCall at fragment edges.
    """
    rec_by_id = {r["call_id"]: r for r in records}
    for pid, kids in children_of.items():
        parent = rec_by_id.get(pid)
        if parent is None or not kids:
            continue
        sk = sorted(kids, key=lambda r: r["start_ts"])
        # Rule 1 — snap the first work item (including ProcessingCall) to the
        # parent boundary.  The delta between execution_start and the first
        # child is pure Python/instrumentation overhead and must not appear
        # as a visible gap column.
        # Governance-orphaned LLM calls (no llm_call_end) have synthetic
        # boundaries; applying Rules 1 & 3 to their children (e.g. ToolCalls
        # for memory_search) would corrupt the children's real event
        # timestamps.  Skip both rules in that case so children keep their
        # accurate start/end from the emitted events.
        _orphan_llm_parent = (
            parent.get("_end_missing") and parent.get("call_type") == "LLMCall"
        )
        if not _orphan_llm_parent:
            # Rule 1 — snap the first work item (including ProcessingCall) to the
            # parent boundary.  The delta between execution_start and the first
            # child is pure Python/instrumentation overhead and must not appear
            # as a visible gap column.
            sk[0]["start_ts"] = parent["start_ts"]
        # Rule 3 — last child shares the parent's end boundary.
        if not _orphan_llm_parent:
            sk[-1]["end_ts"] = parent["end_ts"]
        # Rule 2 (consecutive siblings share boundaries — sequential only).
        # Skip when two children start at the same timestamp (parallel
        # execution, e.g. a moderator dispatching 3 agents concurrently):
        # naive closure would shrink the earlier record to zero-duration,
        # hiding its call-lane children entirely.
        for i in range(len(sk) - 1):
            if sk[i + 1]["start_ts"] > sk[i]["start_ts"] + _TS_TOL:
                sk[i]["end_ts"] = sk[i + 1]["start_ts"]


# ---------------------------------------------------------------------------
# Stage 3a — Agent lane sequence: DFS on agent subtree
# ---------------------------------------------------------------------------

def _make_agent_sequence(
    records:     list[dict],
    children_of: dict[str, list[dict]],
    parent_of:   dict[str, Optional[str]],
) -> list[dict]:
    """Return the ordered list of agent-level records for the Agent lane.

    Delegation (``moderator`` spawning ``scheduler``) is resolved by DFS:
    the parent record is split into *pre-child* fragments (output cleared,
    parent still running) and a *tail* fragment (parent has finished,
    output is known).  The children are interleaved between the fragments.

    Example::

        moderator(0→10) delegates scheduler(4→8) →

        moderator_pre (0→4, output="")   ← parent running, no output yet
        scheduler     (4→8)
        moderator_tail(8→10)             ← parent done, output available

    No heuristics — boundaries come exclusively from the call tree.
    """
    rec_by_id = {r["call_id"]: r for r in records}

    def _has_agent_ancestor(rec: dict) -> bool:
        pid = parent_of.get(rec["call_id"])
        while pid is not None:
            if rec_by_id.get(pid, {}).get("level") == "agent":
                return True
            pid = parent_of.get(pid)
        return False

    agent_roots = sorted(
        [r for r in records if r["level"] == "agent" and not _has_agent_ancestor(r)],
        key=lambda r: r["start_ts"],
    )

    result: list[dict] = []

    def dfs(rec: dict) -> None:
        agent_children = sorted(
            [c for c in children_of.get(rec["call_id"], []) if c["level"] == "agent"],
            key=lambda c: c["start_ts"],
        )
        if not agent_children:
            result.append(rec)
            return

        # Merge overlapping ranges of child agents.
        merged: list[tuple[float, float]] = []
        for ac in agent_children:
            if merged and ac["start_ts"] <= merged[-1][1] + _TS_TOL:
                merged[-1] = (merged[-1][0], max(merged[-1][1], ac["end_ts"]))
            else:
                merged.append((ac["start_ts"], ac["end_ts"]))

        pos = rec["start_ts"]
        for (cs, ce) in merged:
            if cs - pos > _TS_TOL:
                result.append({**rec, "start_ts": pos, "end_ts": cs,
                                "output": "", "_fragment": True})
            for ac in agent_children:
                if ac["start_ts"] >= cs - _TS_TOL and ac["end_ts"] <= ce + _TS_TOL:
                    dfs(ac)
            pos = ce

        if rec["end_ts"] - pos > _TS_TOL:
            result.append({**rec, "start_ts": pos, "end_ts": rec["end_ts"]})

    for root in agent_roots:
        dfs(root)

    result.sort(key=lambda r: r["start_ts"])
    return result


# ---------------------------------------------------------------------------
# Stage 3b — Call lane: direct call children of each agent fragment
# ---------------------------------------------------------------------------

def _make_call_sequence(
    agent_sequence: list[dict],
    children_of:    dict[str, list[dict]],
) -> list[dict]:
    """Return the ordered list of call-level records for the Call lane.

    For each agent record fragment we collect the *direct* call-level children
    (LLMCall, ToolCall, MemoryCall, RAGQuery, ProcessingCall) via the
    ``parent_call_id``-based call tree.

    **Delegation tool filtering** (structural, zero name heuristics):

    A ToolCall is a *delegation tool* when its children in the call tree
    include at least one AgentCall record (``children_of[tool_id]`` contains
    a record with ``level == "agent"``).  Such tools are skipped because the
    agent lane already represents the delegated execution.
    """
    def _is_delegation_tool(rec: dict) -> bool:
        if rec["call_type"] != "ToolCall":
            return False
        # A delegation tool wraps a sub-agent execution: its children in the
        # call tree include at least one AgentCall record.
        return any(c["level"] == "agent" for c in children_of.get(rec["call_id"], []))

    result:   list[dict] = []
    seen_ids: set[str]   = set()

    def _collect(call_id: str, ts_start: float, ts_end: float) -> None:
        """Collect direct call-level children of ``call_id`` that fall within
        the fragment window ``[ts_start, ts_end]``.

        The window filter is needed when the same agent execution is split into
        multiple fragments by ``_make_agent_sequence`` (DFS interleaving):
        all fragments share the same ``call_id``, but each fragment must only
        claim calls that start within its time slice.
        """
        for child in children_of.get(call_id, []):
            if child["level"] != "call":
                continue
            if child["start_ts"] < ts_start - _TS_TOL:
                continue
            if child["start_ts"] > ts_end + _TS_TOL:
                continue
            if child["call_id"] in seen_ids:
                continue
            # Delegation tools are covered by the agent lane — skip them.
            if _is_delegation_tool(child):
                continue
            # Governance-orphaned LLM calls are implementation artifacts:
            # governance intercepted the call before it completed and no
            # llm_call_end was emitted.  Showing them would produce two
            # consecutive LLM-call bars with no state node between them,
            # which is semantically invalid.  We still recurse so that any
            # ToolCall / non-LLM descendants (e.g. memory_search whose
            # parent_call_id points to the orphaned call) are promoted to
            # the call lane.
            is_orphan_llm = (
                child.get("_end_missing") and child["call_type"] == "LLMCall"
            )
            if not is_orphan_llm:
                result.append(child)
                seen_ids.add(child["call_id"])
            # Recurse for calls nested under non-LLM parents (e.g. ToolCall
            # wrapping sub-calls).  LLMCalls are leaves in new traces; but in
            # older traces a governance short-circuit leaves a stale LLM
            # call_id on the stack causing the next step's calls to be parented
            # under it — recurse in that case too so those calls are visible.
            if child["call_type"] != "LLMCall" or children_of.get(child["call_id"]):
                _collect(child["call_id"], child["start_ts"], child["end_ts"])

    for arec in agent_sequence:
        _collect(arec["call_id"], arec["start_ts"], arec["end_ts"])

    # Sort chronologically.  The tree-recursion order can put a child (e.g.
    # a ToolCall nested under a governance-orphaned LLMCall) before its
    # sibling that starts earlier in wall-clock time, causing xr_nat < xl
    # in the JS renderer and making calls invisible.  Sorting by start_ts
    # restores the natural time ordering; LLM calls always precede their
    # own ToolCall children so parent-before-child order is preserved.
    result.sort(key=lambda r: r["start_ts"])
    return result


# ---------------------------------------------------------------------------
# Stage 4 — DAG assembly: sequences → StateNode registry + LaneDef list
# ---------------------------------------------------------------------------

# State hover priority: the most specific (deepest) level's output wins when
# multiple transitions end at the same timestamp.
# ``agent_end`` (=4) is used at agent-result boundaries so the agent's
# authoritative output takes precedence over call-layer bookkeeping values
# (e.g. ``next_inp`` of the next call that happens to share the same ts).
_HOVER_PRIORITY: dict[str, int] = {
    "session":   0,
    "mas":       1,
    "agent":     2,
    "call":      3,
    "agent_end": 4,
}


# ---------------------------------------------------------------------------
# Annotation collection — L2/L3 XAI context attached to hover text
# ---------------------------------------------------------------------------

_ANNOTATION_KINDS: frozenset[str] = frozenset({
    "routing",
    "routing_result",
    "context_assembled",
    "state_update_start",
    "state_update_end",
    "agent_communication_start",
    "agent_communication_end",
})

_ANNOTATION_LABEL: dict[str, str] = {
    "routing":                   "→ routing",
    "routing_result":            "→ routed",
    "context_assembled":         "ctx",
    "state_update_start":        "state↑",
    "state_update_end":          "state↓",
    "agent_communication_start": "a2a↑",
    "agent_communication_end":   "a2a↓",
}


def _collect_annotations(
    events:  list[dict],
    records: list[dict],
) -> dict[str, list[str]]:
    """Return ``call_id \u2192 [annotation_summary_line, ...]`` for L2/L3 XAI hover enrichment.

    Annotation events (routing, context_assembled, …) are matched to the
    *narrowest* enclosing call record by ``agent_id`` + timestamp containment.
    Events without a matching record are silently skipped.
    """
    ann_events = [e for e in events if e.get("kind") in _ANNOTATION_KINDS]
    if not ann_events:
        return {}

    result: dict[str, list[str]] = defaultdict(list)

    for ann in ann_events:
        ann_ts    = float(ann.get("timestamp") or 0)
        ann_agent = ann.get("agent_id", "")
        kind      = ann.get("kind", "")

        best_rec: Optional[dict] = None
        best_dur  = float("inf")
        for rec in records:
            if rec.get("agent_id") != ann_agent:
                continue
            s = float(rec.get("start_ts") or 0)
            e = float(rec.get("end_ts")   or 0)
            if s <= ann_ts <= e and (e - s) < best_dur:
                best_dur = e - s
                best_rec = rec

        if best_rec is None:
            continue

        label = _ANNOTATION_LABEL.get(kind, kind)
        parts = [label]
        # Extract the most meaningful payload field for the short summary
        for _f in ("target_agent_id", "target", "to", "task"):
            val = ann.get(_f)
            if val:
                parts.append(str(val))
                break
        if kind == "context_assembled":
            segs   = ann.get("segments")
            tokens = ann.get("total_tokens")
            if segs   is not None:
                parts.append(f"{segs} seg")
            if tokens is not None:
                parts.append(f"{tokens} tok")
        result[best_rec["call_id"]].append(" ".join(parts))

    return dict(result)


# ── Mechanism colour badges ──────────────────────────────────────────────

_MECH_BADGE: dict[str, str] = {
    "inject":    "🔵",
    "rag":       "🟣",
    "tool_call": "🟠",
}

_CAUSE_BADGE_MAP: dict[str, str] = {
    "deterministic": "⚙",
    "stochastic":    "🎲",
    "explicit":      "👤",
}


def _source_category(source: str, mechanism: str = "inject") -> str:
    """Derive a human-readable category from a CPR source name.

    Category is determined by the **source** (where the data comes from),
    not the mechanism (how it was retrieved).  RAG is a mechanism, not a source.
    """
    sl = source.lower()
    if sl.startswith("memory:") or sl.startswith("mem:"):
        return "MEMORY"
    if "skill" in sl or sl.startswith("facet:skill"):
        return "SKILL"
    if sl.startswith("context/role"):
        return "SYSTEM"
    if sl.startswith("context/intent"):
        return "SYSTEM"
    if sl.startswith("context/"):
        return "SYSTEM"
    if sl.startswith("tool:") or sl.startswith("tool_result"):
        return "TOOL"
    if mechanism == "tool_call":
        return "TOOL"
    return "CONTEXT"


def _collect_context_provenance(
    events:  list[dict],
    records: list[dict],
) -> dict[str, list[dict]]:
    """Return ``call_id → [cpr_event, …]`` for L4 context provenance hover enrichment.

    ``context_part_contributed`` events are matched to LLM call records either
    by explicit ``llm_call_id`` or by timestamp containment.
    """
    cpr_events = [e for e in events if e.get("kind") == "context_part_contributed"]
    if not cpr_events:
        return {}

    result: dict[str, list[dict]] = defaultdict(list)

    for ev in cpr_events:
        cid = ev.get("llm_call_id")
        if cid:
            result[cid].append(ev)
            continue
        # Fallback: timestamp containment — find narrowest LLMCall record
        ev_ts = float(ev.get("timestamp") or 0)
        ev_agent = ev.get("agent_id", "")
        best_rec: Optional[dict] = None
        best_dur = float("inf")
        for rec in records:
            if rec.get("call_type") != "LLMCall":
                continue
            if rec.get("agent_id") != ev_agent:
                continue
            s = float(rec.get("start_ts") or 0)
            e = float(rec.get("end_ts") or 0)
            if s - _TS_TOL <= ev_ts <= e + _TS_TOL and (e - s) < best_dur:
                best_dur = e - s
                best_rec = rec
        if best_rec:
            result[best_rec["call_id"]].append(ev)

    return dict(result)


def _format_cpr_hover(cpr_parts: list[dict]) -> str:
    """Format context provenance parts into a readable hover-text block.

    Shows each context part with its source, mechanism badge, and the actual
    content text (up to 300 chars per part).
    """
    if not cpr_parts:
        return ""

    lines: list[str] = ["\n\n📦 Context Assembly:"]
    total_tokens = 0
    for part in cpr_parts:
        source = part.get("source", "?")
        mechanism = part.get("access_mechanism", "inject")
        cause_type = part.get("cause_type", "deterministic")
        tokens = part.get("token_estimate", 0)
        retained = part.get("retained", True)
        content = part.get("content", "")
        placement = part.get("placement", "")
        mech_badge = _MECH_BADGE.get(mechanism, "⚪")
        cause_badge = _CAUSE_BADGE_MAP.get(cause_type, "")

        # Source category for clearer labeling
        cat = _source_category(source, mechanism)
        status = "" if retained else " ❌evicted"

        lines.append(f"\n  {mech_badge} [{cat}] {source} {cause_badge} {tokens}tok{status}")
        if placement:
            lines.append(f"     placement: {placement}")

        # Show actual content — up to 300 chars
        if content:
            preview = content[:300].replace("\n", "\n     ")
            if len(content) > 300:
                preview += "…"
            lines.append(f"     ───\n     {preview}")
        else:
            lines.append("     (no content captured)")

        total_tokens += tokens

    lines.append(f"\n  ── {len(cpr_parts)} parts · {total_tokens} tokens total")
    return "\n".join(lines)


def _stagger_coinc_processing_calls(seq: list[dict]) -> list[dict]:
    """Stagger coincident point-in-time ProcessingCall records with small offsets.

    When the runtime emits multiple per-actor ProcessingCall spans at the same
    wall-clock instant (start_ts == end_ts == ts_now), they would share the
    same StateNode boundaries and render as overlapping bars.  This helper
    gives each coincident ProcessingCall a tiny sequential offset so that each
    occupies its own visual slot in the Calls lane:

        PC1: (ts, ts+δ), PC2: (ts+δ, ts+2δ), …

    The stagger increment (1ms) is well below human perception but large
    enough to create distinct StateNode keys.
    """
    _STAGGER_DUR = 0.001  # 1ms per processing call
    if not seq:
        return seq
    result: list[dict] = []
    i = 0
    while i < len(seq):
        crec = seq[i]
        # Only stagger point-in-time ProcessingCalls (start ≈ end).
        if (
            crec.get("call_type") == "ProcessingCall"
            and abs(crec["end_ts"] - crec["start_ts"]) <= _TS_TOL
        ):
            ts    = crec["start_ts"]
            group: list[dict] = [crec]
            j     = i + 1
            while j < len(seq):
                nxt = seq[j]
                if (
                    nxt.get("call_type") == "ProcessingCall"
                    and abs(nxt["start_ts"] - ts) <= _TS_TOL
                    and abs(nxt["end_ts"]   - ts) <= _TS_TOL
                ):
                    group.append(nxt)
                    j += 1
                else:
                    break
            # Stagger each member with a small time offset.
            for idx, rec in enumerate(group):
                staggered = dict(rec)
                staggered["start_ts"] = ts + idx * _STAGGER_DUR
                staggered["end_ts"]   = ts + (idx + 1) * _STAGGER_DUR
                result.append(staggered)
            # Snap the next record's start_ts so it doesn't overlap the
            # staggered group (the original was aligned to the pre-stagger ts).
            _group_end = ts + len(group) * _STAGGER_DUR
            if j < len(seq):
                nxt_copy = dict(seq[j])
                nxt_copy["start_ts"] = _group_end
                result.append(nxt_copy)
                i = j + 1
            else:
                i = j
        else:
            result.append(crec)
            i += 1
    return result


# ---------------------------------------------------------------------------
# Stage 1b — Infer synthetic tool calls from untraced LLM-to-LLM gaps
# ---------------------------------------------------------------------------

def _build_dag(
    records: list[dict],
    events:  list[dict],
    show_provenance: bool = True,
) -> tuple[dict[float, StateNode], list[LaneDef]]:
    """Assemble the DAG from the call tree.

    Returns
    -------
    state_reg : {ts: StateNode}     — shared state registry
    lanes     : [LaneDef, …]       — ordered swim-lane sequences

    Each lane's ``sequence`` is a strict alternation::

        [StateNode, TransNode, StateNode, TransNode, …, StateNode]

    States at the same ``ts`` in different lanes are the same object
    (shared reference), which the renderer uses to draw multi-lane connectors.
    """
    all_ts = [float(e.get("timestamp") or 0) for e in events if e.get("timestamp")]
    # Use record start/end times as the authoritative bounds — they include
    # synthetic end_ts (+1 s) for calls whose *_end event was missing,
    # which is always the correct diagram extent.  Raw event timestamps are
    # only a fallback when no records were produced.
    if records:
        t_min = min(r["start_ts"] for r in records)
        t_max = max(r["end_ts"]   for r in records)
    else:
        t_min = min(all_ts) if all_ts else 0.0
        t_max = max(all_ts) if all_ts else 1.0
    if t_max <= t_min:
        t_max = t_min + 1.0

    state_reg: dict[float, StateNode] = {}
    hover_pri: dict[float, int]       = {}

    # L2/L3 XAI annotation map: call_id → list of short summary strings
    ann_map: dict[str, list[str]] = _collect_annotations(events, records)

    # L4 context provenance: context_part_contributed → per-call_id summary
    cpr_map: dict[str, list[dict]] = (
        _collect_context_provenance(events, records) if show_provenance else {}
    )

    def state(ts: float, hover: str = "", level: str = "") -> StateNode:
        """Fetch or create the StateNode at *ts* (exact timestamp key).

        Hover text is overwritten only by a level with equal or higher
        priority (call > agent > mas > session).
        """
        pri = _HOVER_PRIORITY.get(level, -1)
        if ts not in state_reg:
            state_reg[ts] = StateNode(ts=ts, hover=hover)
            hover_pri[ts] = pri if hover else -1
        elif hover and pri >= hover_pri.get(ts, -1):
            state_reg[ts].hover = hover
            hover_pri[ts]       = pri
        return state_reg[ts]

    s_in  = _extract_user_input(events)
    s_out = _extract_final_output(events)
    entry = state(t_min, s_in,  "session")
    exit_ = state(t_max, s_out, "session")
    entry.is_user_entry = True
    exit_.is_user_exit  = True

    # Build call tree, align boundaries structurally, then derive sequences.
    children_of, parent_of = _build_call_tree(records)
    _align_record_boundaries(records, children_of)
    rec_by_id: dict[str, dict] = {r["call_id"]: r for r in records}
    mas_records    = sorted([r for r in records if r["level"] == "mas"],
                            key=lambda r: r["start_ts"])
    agent_sequence = _make_agent_sequence(records, children_of, parent_of)
    call_sequence  = _stagger_coinc_processing_calls(
        _make_call_sequence(agent_sequence, children_of)
    )

    seq_ctr = [0]

    def next_seq() -> int:
        seq_ctr[0] += 1
        return seq_ctr[0]

    def _provenance_block(rec: dict, ct: str) -> str:
        """Build a provenance triplet block for hover enrichment.

        Returns a compact multi-line string of ``(subject, predicate, object)``
        triplets that describe the structural graph context of the call.
        Empty string when nothing meaningful can be derived (e.g. Session).
        """
        lines: list[str] = []
        _cid = rec.get("call_id", "")
        _aid = rec.get("agent_id", "")

        # (call, type, CallType)
        lines.append(f"(call, type, {ct})")

        # (call, executedBy, agent)
        if _aid:
            lines.append(f"(call, executedBy, {_aid})")

        # (call, containedIn, parent)
        _pid = parent_of.get(_cid)
        if _pid:
            _prec = rec_by_id.get(_pid)
            if _prec:
                _pt = _prec.get("call_type", "?")
                _pa = _prec.get("agent_id") or _prec.get("label") or _pid[:12]
                lines.append(f"(call, containedIn, {_pa} [{_pt}])")

        # (call, usedModel, model) — LLMCall only
        _model = rec.get("model", "")
        if _model and ct in ("LLMCall", "MITMCall"):
            lines.append(f"(call, usedModel, {_model})")

        # (call, invoked, tool) — ToolCall only
        _tool = rec.get("tool_name", "")
        if _tool:
            lines.append(f"(call, invoked, {_tool})")

        # (call, children, N) — non-leaf calls
        _kids = children_of.get(_cid, [])
        if _kids:
            _child_types = defaultdict(int)
            for k in _kids:
                _child_types[k.get("call_type", "?")] += 1
            _parts = [f"{cnt}×{ctype}" for ctype, cnt in _child_types.items()]
            lines.append(f"(call, contains, {' '.join(_parts)})")

        if len(lines) <= 1:
            return ""
        return "\n\n🔗 Provenance:\n" + "\n".join(f"  {l}" for l in lines)

    def trans(
        rec: dict, *,
        lane_level: str,
        node_id: str,
        call_type: Optional[str] = None,
        label: Optional[str] = None,
        start_ts: Optional[float] = None,
        end_ts: Optional[float] = None,
    ) -> TransNode:
        ct  = call_type or rec.get("call_type", "AgentCall")
        lbl = label or rec.get("label") or TYPE_LABEL.get(ct, ct[:12])
        s   = start_ts if start_ts is not None else rec["start_ts"]
        e   = end_ts   if end_ts   is not None else (rec["end_ts"] or t_max)
        # Enrich hover_in with L2/L3 annotation summary (XAI)
        base_in  = rec.get("input", "")
        ann_lines = ann_map.get(rec.get("call_id", ""), [])
        hint     = ("\n\n[" + " | ".join(ann_lines) + "]") if ann_lines else ""
        # For LLMCall, prepend the call_id so it's visible in the hover panel.
        _cid = rec.get("call_id", "")
        _model = rec.get("model", "")
        call_id_prefix = ""
        if ct == "LLMCall" and _cid:
            _meta_parts = [f"call_id: {_cid}"]
            if _model:
                _meta_parts.append(f"model: {_model}")
            call_id_prefix = "📋 " + "  ·  ".join(_meta_parts) + "\n\n"
        _raw_out = rec.get("output", "")
        _thinking_txt = rec.get("thinking", "") if ct == "LLMCall" else ""
        if _thinking_txt:
            _hover_out = f"🧠 Thinking:\n\n{_thinking_txt}\n\n---\n\n{_raw_out}".strip()
        else:
            _hover_out = _raw_out
        # ProcessingCall: enrich hoverIn with the operation name header and
        # mark hoverOut as sentinel so JS can hide the useless "assembled" line.
        if ct == "ProcessingCall":
            _proc_name = rec.get("processing_name", "")
            # Detect fallback case: input == raw processing_type name (not real task)
            _is_type_name_fallback = base_in in _PROC_TYPE_LABEL
            _task_in = "(task content not captured in this trace)" if _is_type_name_fallback else base_in
            _op_header = f"[{_proc_name}]\n" if _proc_name else ""
            base_in    = (_op_header + _task_in).strip()
            # Clear output if it's just a status marker or a processing type name
            if _hover_out in ("", "assembled") or _hover_out in _PROC_TYPE_LABEL:
                _hover_out = ""
        # Build structured CPR data for rich JS rendering.
        # For ProcessingCall records that carry their own ``segments`` (per-actor
        # spans emitted by ObservabilityPlugin), build CPR from those segments
        # directly instead of from the cpr_map (which maps LLMCall call_ids).
        _rec_segments = rec.get("segments") if (show_provenance and ct == "ProcessingCall") else None
        if _rec_segments:
            _cpr_structured: list[dict] = []
            for _s in _rec_segments:
                _prov = _s.get("provenance") or {}
                _psrc = _s.get("source", "?")
                _pmech = _prov.get("mechanism", "inject")
                _entry: dict = {
                    "source": _psrc,
                    "category": _source_category(_psrc, _pmech),
                    "mechanism": _pmech,
                    "retrieval": _prov.get("retrieval", ""),
                    "decision": _prov.get("decision", ""),
                    "causeType": _prov.get("cause_type", "deterministic"),
                    "cause": _prov.get("cause", "?"),
                    "tokens": _s.get("tokens") or 0,
                    "retained": True,
                    "placement": _s.get("placement", ""),
                    "content": _s.get("content", ""),
                    "sourceType": _prov.get("source_type", ""),
                    "sourceId": _prov.get("source_id", ""),
                    "trigger": _prov.get("trigger", ""),
                    "actor": _prov.get("actor", ""),
                    "via": _prov.get("via", ""),
                }
                _ann = _prov.get("annotations")
                if _ann:
                    _entry["annotations"] = _ann
                _meta = _s.get("metadata")
                if _meta:
                    _entry["metadata"] = _meta
                _enrich = _prov.get("enrichments")
                if _enrich:
                    _entry["enrichments"] = _enrich
                _chain = _prov.get("chain")
                if _chain:
                    _entry["chain"] = _chain
                _cpr_structured.append(_entry)
            _cpr_raw = []  # no legacy CPR hover for per-actor spans
        else:
            _cpr_raw = cpr_map.get(_cid, [])
            _cpr_structured = []
            for _p in _cpr_raw:
                _psrc = _p.get("source", "?")
                _pmech = _p.get("access_mechanism", "inject")
                _entry: dict = {
                    "source": _psrc,
                    "category": _source_category(_psrc, _pmech),
                    "mechanism": _pmech,
                    "retrieval": _p.get("retrieval", ""),
                    "decision": _p.get("decision", ""),
                    "causeType": _p.get("cause_type", "deterministic"),
                    "cause": _p.get("cause", "?"),
                    "tokens": _p.get("token_estimate", 0),
                    "retained": _p.get("retained", True),
                    "placement": _p.get("placement", ""),
                    "content": _p.get("content", ""),
                    "sourceType": _p.get("source_type", ""),
                    "sourceId": _p.get("source_id", ""),
                    "trigger": _p.get("trigger", ""),
                    "actor": _p.get("actor", ""),
                    "via": _p.get("via", ""),
                }
                _ann = _p.get("annotations")
                if _ann:
                    _entry["annotations"] = _ann
                _meta = _p.get("metadata")
                if _meta:
                    _entry["metadata"] = _meta
                _enrich = _p.get("enrichments")
                if _enrich:
                    _entry["enrichments"] = _enrich
                _chain = _p.get("chain")
                if _chain:
                    _entry["chain"] = _chain
                _cpr_structured.append(_entry)
        return TransNode(
            node_id=node_id,
            call_type=ct,
            label=lbl,
            start_ts=s,
            end_ts=e,
            level=lane_level,
            agent_id=rec.get("agent_id", ""),
            seq=next_seq(),
            hover_in=(call_id_prefix + base_in + hint
                      + _format_cpr_hover(_cpr_raw)
                      + _provenance_block(rec, ct)).strip(),
            hover_out=_hover_out,
            is_instant=(ct not in ("AgentCall", "Session", "MASCall", "ProcessingCall") and abs(e - s) <= _TS_TOL),
            cpr_data=_cpr_structured,
            model=_model,
        )

    lanes: list[LaneDef] = []

    # ── Session lane: one wide transition covering the full session ──────────
    s0 = state(t_min, s_in,  "session")
    s1 = state(t_max, s_out, "session")
    sess_lane = LaneDef("session", "session", "Session")
    sess_lane.sequence = [
        s0,
        TransNode(
            node_id="tr-session",
            call_type="Session",
            label="Session",
            start_ts=s0.ts,
            end_ts=s1.ts,
            level="session",
            agent_id="",
            seq=next_seq(),
            hover_in=s_in,
            hover_out=s_out,
        ),
        s1,
    ]
    lanes.append(sess_lane)

    # ── MAS lane: one transition per MAS invocation, HITL gaps between them ──
    mas_lane = LaneDef("mas", "mas", "MAS")
    if mas_records:
        elems: list = [state(t_min, s_in, "session")]
        for i, mrec in enumerate(mas_records):
            end_ts = mrec["end_ts"] if mrec.get("end_ts", 0) > 0 else t_max
            elems.append(trans(mrec, lane_level="mas", node_id=f"tr-mas-{i}",
                               call_type="MASCall", label="MAS",
                               end_ts=end_ts))
            elems.append(state(end_ts, mrec.get("output", ""), "mas"))
            if i + 1 < len(mas_records):
                nxt = mas_records[i + 1]
                hitl_rec: dict = {"input": "", "output": "", "agent_id": ""}
                elems.append(trans(hitl_rec, lane_level="mas", node_id=f"tr-hitl-{i}",
                                   call_type="HITL", label="HITL",
                                   start_ts=end_ts, end_ts=nxt["start_ts"]))
                elems.append(state(nxt["start_ts"], "", "mas"))
        if not (isinstance(elems[-1], StateNode)
                and abs(elems[-1].ts - t_max) <= _TS_TOL):
            elems.append(state(t_max, s_out, "session"))
        mas_lane.sequence = elems
    else:
        empty: dict = {"input": s_in, "output": s_out, "agent_id": ""}
        mas_lane.sequence = [
            state(t_min),
            trans(empty, lane_level="mas", node_id="tr-mas-0",
                  call_type="MASCall", label="MAS",
                  start_ts=t_min, end_ts=t_max),
            state(t_max),
        ]
    lanes.append(mas_lane)

    # ── Agent lane: DFS-derived sequence, delegation splits included ─────────

    # Detect parallel agent groups: non-fragment records whose start_ts values
    # overlap (within _TS_TOL) share the same parallel fork/join span.  We
    # collect them into groups and assign a stable group id so the JS renderer
    # can display them side-by-side instead of sequentially.
    _parallel_info: dict[str, tuple[str, int, int]] = {}  # cid → (group_id, rank, size)
    _parallel_group_spans: list[dict] = []   # [{startTs, endTs, size}, …] for lane JSON
    _pg_counter = 0
    _active_pg: list[dict] = []             # accumulator for the current group
    _active_pg_end: float  = -1.0

    def _flush_parallel_group() -> None:
        nonlocal _pg_counter
        if len(_active_pg) > 1:
            _pg_counter += 1
            _gid = f"pg-{_pg_counter}"
            for _rank, _r in enumerate(_active_pg):
                _parallel_info[_r["call_id"]] = (_gid, _rank, len(_active_pg))
            _parallel_group_spans.append({
                "startTs": min(_r["start_ts"] for _r in _active_pg),
                "endTs":   max(_r["end_ts"]   for _r in _active_pg),
                "size":    len(_active_pg),
            })

    for _arec in agent_sequence:
        if _arec.get("_fragment"):
            _flush_parallel_group()
            _active_pg = []
            _active_pg_end = -1.0
            continue
        if not _active_pg:
            _active_pg     = [_arec]
            _active_pg_end = _arec["end_ts"]
        elif abs(_arec["start_ts"] - _active_pg[0]["start_ts"]) <= _TS_TOL:
            # Same-time start → parallel branch
            _active_pg.append(_arec)
            _active_pg_end = max(_active_pg_end, _arec["end_ts"])
        else:
            _flush_parallel_group()
            _active_pg     = [_arec]
            _active_pg_end = _arec["end_ts"]
    _flush_parallel_group()

    if agent_sequence:
        agent_lane = LaneDef("agents", "agent", "Agents")
        agent_lane.parallel_spans = _parallel_group_spans
        elems = [state(t_min, s_in, "session")]
        for i, arec in enumerate(agent_sequence):
            short  = arec["agent_id"].split(".")[-1][:18]
            end_ts = arec["end_ts"] if arec.get("end_ts", 0) > 0 else t_max
            _par   = _parallel_info.get(arec["call_id"])  # (group_id, rank, size) or None

            # Populate the START state of each agent fragment with its input so
            # delegation handoff boundaries show the task being passed in.
            # We do NOT append st_start: the previous fragment's st_end already
            # placed this state in the sequence (it's the same StateNode object).
            # For the first fragment, state(t_min) is pre-appended above.
            # Exception: for parallel agents with rank > 0, the previous element
            # in elems is the first branch's join state (at a later ts), so we
            # MUST explicitly insert the fork state to maintain sequence validity.
            st_start = state(arec["start_ts"], arec.get("input", ""), "agent")
            st_start.hover_by_lane["agents"] = arec.get("input", "")
            if _par:
                _gid, _rank, _size = _par
                if _rank == 0:
                    # Fork state: mark the boundary where parallel branches split.
                    # For rank 0 the fork state is already the previous iteration's
                    # st_end — just annotate it; never insert it again.
                    st_start.is_fork           = True
                    st_start.parallel_group_id = _gid
                    st_start.parallel_size     = _size
                # rank > 0: do NOT insert st_start into elems.
                # The JS parallel-slot renderer uses TransNode.startTs directly
                # (via agentParallelSlot) to position the bar — it does not need
                # a preceding StateNode anchor in the sequence.  Inserting one
                # for rank > 0 produces two consecutive StateNodes at slightly
                # different timestamps (the branches may start 1 ms apart),
                # causing the "S8 → S9" with no transition between them bug.

            _tr = trans(arec, lane_level="agent", node_id=f"tr-agent-{i}",
                        label=short, end_ts=end_ts)
            if _par:
                _gid, _rank, _size = _par
                _tr.parallel_group_id = _gid
                _tr.parallel_rank     = _rank
                _tr.parallel_size     = _size
            elems.append(_tr)
            _agent_output = arec.get("output", "")
            # Suppress bookkeeping strings that carry no semantic content.
            if _agent_output.startswith("Completed tool calls"):
                _agent_output = ""
            # Use "agent_end" level (priority 4 > call=3) so the agent's
            # returned output is the authoritative content for the state box
            # at this boundary — not a call-layer own_out/next_inp value.
            _end_level = "agent_end" if _agent_output else "agent"
            st_end = state(end_ts, _agent_output, _end_level)
            st_end.hover_by_lane["agents"] = _agent_output
            # Mark the state as interrupted only when the agent genuinely ran to
            # the trace cut-off (end_ts ≈ t_max).  Pre-delegation fragments of
            # the same parent record also carry _end_missing=True but have their
            # own explicit end_ts (child start), so they must NOT be flagged.
            if arec.get("_end_missing") and abs(end_ts - t_max) <= _TS_TOL:
                st_end.is_interrupted = True
            elif arec.get("_exec_status"):
                st_end.is_error = True
            if _par:
                _gid, _rank, _size = _par
                if _rank == _size - 1:
                    # Join state: last branch ends at the fork/join boundary
                    st_end.is_join           = True
                    st_end.parallel_group_id = _gid
                    st_end.parallel_size     = _size
            elems.append(st_end)
        if not (isinstance(elems[-1], StateNode)
                and abs(elems[-1].ts - t_max) <= _TS_TOL):
            elems.append(state(t_max, s_out, "session"))
        agent_lane.sequence = elems
        lanes.append(agent_lane)

    # ── Call lane: direct call children of each agent fragment ───────────────
    if call_sequence:
        call_lane = LaneDef("calls", "call", "Calls")
        elems = [state(t_min, s_in, "session")]
        for j, crec in enumerate(call_sequence):
            ct_j   = crec.get("call_type", "")
            end_ts = crec["end_ts"] if crec.get("end_ts", 0) > 0 else t_max
            # Every call type (including ProcessingCall) gets its own state pair.
            # ProcessingCall is now a real bar so the prompt-assembly step is
            # visible as a distinct chain node (S_k → ⚙prompt → S_{k+1} → llm → …).
            # Truly instant calls (ToolCall/MemoryCall/RAGQuery with duration≈0)
            # use is_instant=True and are rendered as icon badges by the HTML renderer.
            st_start = state(crec["start_ts"], crec.get("input", ""), "call")
            st_start.hover_by_lane["calls"] = crec.get("input", "")
            elems.append(trans(crec, lane_level="call", node_id=f"tr-call-{j}",
                               end_ts=end_ts))
            own_out  = crec.get("output", "")
            # ProcessingCall outputs are operation summaries ("3 injections · 51
            # tok") — they belong on the transition bar, not on the following
            # state.  Clear them so the state can show cumulative context instead.
            if ct_j == "ProcessingCall":
                own_out = ""
            next_inp = call_sequence[j + 1].get("input", "") if j + 1 < len(call_sequence) else ""
            end_hover = own_out or next_inp
            st_end = state(end_ts, end_hover, "call")
            st_end.hover_by_lane["calls"] = end_hover
            elems.append(st_end)

        # ── Forward-accumulate CPR data on intermediate states ──────────
        # Each state after a ProcessingCall shows the *cumulative* context
        # assembled up to that point (all parts from preceding PCs).  The
        # LLMCall's CPR data is the full set; we use it for the last state
        # and build partial sets for earlier ones.
        _accum_cpr: list[dict] = []
        # Find the model from the first LLMCall in this sequence (needed for
        # context window % display on all states).
        _model_for_states: str = ""
        for el in elems:
            if isinstance(el, TransNode) and el.call_type == "LLMCall" and el.model:
                _model_for_states = el.model
                break
        for el in elems:
            if isinstance(el, TransNode):
                if el.call_type == "ProcessingCall" and el.cpr_data:
                    _accum_cpr = _accum_cpr + el.cpr_data
                elif el.call_type == "LLMCall":
                    _model_for_states = el.model
            elif isinstance(el, StateNode) and _accum_cpr and not el.cpr_data:
                el.cpr_data = list(_accum_cpr)
                el.model = _model_for_states

        call_lane.sequence = elems
        lanes.append(call_lane)

        # Inject agent-boundary timestamps that are not yet present in the call
        # lane.  This ensures delegation splits and fragment boundaries are
        # visible in the Calls lane and that cross-lane connector lines appear
        # at every shared state (not just call-end timestamps).
        call_ts: set[float] = {el.ts for el in elems if isinstance(el, StateNode)}
        for arec in agent_sequence:
            for bts in (arec["start_ts"], arec["end_ts"]):
                if bts not in call_ts:
                    injected = state(bts)
                    call_lane.connector_only_ts.add(bts)
                    call_lane.sequence.append(injected)
                    call_ts.add(bts)

    # ── Thinking lane: one ThinkingCall per LLM call that has thinking content
    thinking_records = _synthesize_thinking_records(records)
    thinking_sub_tss: list[float] = []   # intermediate state ts values (for letter labels)

    # Build a map from LLM call_id → staggered start_ts so the thinking lane
    # anchors at the correct (post-stagger) timestamp.
    _staggered_llm_starts: dict[str, float] = {
        r["call_id"]: r["start_ts"]
        for r in call_sequence
        if r.get("call_type") == "LLMCall"
    }

    if thinking_records:
        thinking_lane = LaneDef("thinking", "thinking", "Thinking")
        telems: list = []
        prev_ts: float | None = None
        prev_agent_id: str | None = None

        for k, trec in enumerate(sorted(thinking_records, key=lambda r: r["start_ts"])):
            # Use staggered LLM call start_ts (parent_call_id points to the
            # LLMCall) so the thinking lane aligns with the call lane visually.
            _parent_cid = trec.get("parent_call_id", "")
            ts_start = _staggered_llm_starts.get(_parent_cid, trec["start_ts"])
            # Adjust thinking end proportionally to the staggered start.
            _orig_start = trec["start_ts"]
            _offset = ts_start - _orig_start
            ts_think_end = (trec["end_ts"] if trec.get("end_ts", 0) > 0 else t_max) + _offset
            ts_llm_end   = (trec.get("_llm_end_ts") or t_max)

            if prev_ts is None:
                # First thinking record — lane anchors at the LLM call (ts_start)
                _st_anchor = state(ts_start, trec.get("input", ""), "call")
                _st_anchor.hover_by_lane["thinking"] = trec.get("input", "")
                telems.append(_st_anchor)
            elif ts_start > prev_ts + _TS_TOL:
                _is_inter_agent = (prev_agent_id is not None and prev_agent_id != trec["agent_id"])
                # Add the anchor state; mark as laneRestart when agents differ
                # (breaks lifeline — thinking is per-agent, not continuous).
                # For same-agent gaps the lifeline connects them naturally.
                _st_gap_end = state(ts_start, trec.get("input", ""), "call")
                _st_gap_end.hover_by_lane["thinking"] = trec.get("input", "")
                if _is_inter_agent:
                    _st_gap_end.is_lane_restart = True
                telems.append(_st_gap_end)
            else:
                # The boundary state at ts_start already exists in state_reg
                # (registered by the call lane). Update its thinking hover and
                # append it to telems so the thinking lane renders a box there.
                _anch = state(ts_start)
                _anch.hover_by_lane["thinking"] = trec.get("input", "")
                telems.append(_anch)

            # ThinkingCall transition: from LLM call start → thinking end (85%)
            telems.append(trans(trec, lane_level="thinking",
                                node_id=f"tr-think-{k}",
                                call_type="ThinkingCall", label="Think",
                                start_ts=ts_start, end_ts=ts_think_end))
            think_st = state(ts_think_end, trec.get("output", ""), "thinking")
            think_st.hover_by_lane["thinking"] = trec.get("output", "")
            telems.append(think_st)
            thinking_sub_tss.append(ts_think_end)   # mark as letter-suffix candidate

            # Output passthrough: thinking end → LLM call end (remaining 15%)
            # Rendered as ThinkingEmit (indigo-900, label "Emit") so users can
            # distinguish it from the idle gap before thinking starts.
            if ts_llm_end > ts_think_end + _TS_TOL:
                emit_rec: dict = {"input": trec.get("output", ""), "output": trec.get("llm_output", ""), "agent_id": trec["agent_id"]}
                telems.append(trans(emit_rec, lane_level="thinking",
                                    node_id=f"tr-think-out-{k}",
                                    call_type="ThinkingEmit", label="Emit",
                                    start_ts=ts_think_end, end_ts=ts_llm_end))
                telems.append(state(ts_llm_end))
                prev_ts = ts_llm_end
            else:
                prev_ts = ts_think_end
            prev_agent_id = trec["agent_id"]

        # Lane ends at the state after the last Emit — no leading gap from t_min,
        # no trailing gap to t_max.

        thinking_lane.sequence = telems
        lanes.append(thinking_lane)

    # ── Assign letter-suffix labels to thinking sub-states (S2 → S2a, S2b …)
    if thinking_sub_tss:
        from collections import defaultdict as _defdict
        all_bkts_tmp = sorted(state_reg.keys())
        _state_num_tmp = {b: i + 1 for i, b in enumerate(all_bkts_tmp)}
        # Group sub-states by their preceding numbered state
        _pred_to_subs: dict[int, list[float]] = _defdict(list)
        for _ts in sorted(thinking_sub_tss):
            _preds = [b for b in all_bkts_tmp if b < _ts - _TS_TOL]
            if _preds:
                _pn = _state_num_tmp[max(_preds)]
                _pred_to_subs[_pn].append(_ts)
        for _pn, _subs in _pred_to_subs.items():
            for _idx, _ts in enumerate(sorted(_subs)):
                state_reg[_ts].label_override = f"S{_pn}{chr(ord('a') + _idx)}"

    # ── Reassign sequential IDs globally (chronological, level as tiebreaker)
    _LEVEL_ORDER = {"session": 0, "mas": 1, "agent": 2, "call": 3, "thinking": 4}
    all_trans = [el for lane in lanes for el in lane.sequence
                 if isinstance(el, TransNode)]
    all_trans.sort(key=lambda t: (t.start_ts, _LEVEL_ORDER.get(t.level, 9)))
    for i, t in enumerate(all_trans):
        t.seq = i + 1

    # ── Structural sanity check ──────────────────────────────────────────
    validate_trajectory_dag(state_reg, lanes)

    return state_reg, lanes


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

# Valid values for the width_mode parameter
_WIDTH_MODES = ("fixed", "proportional", "log")


def _compute_x_positions(
    buckets_sorted: list[float],
    label_w: float,
    pad_l: float,
    min_col: float = 150.0,
    width_mode: str = "fixed",
    instant_pairs: frozenset[tuple[float, float]] = frozenset(),
) -> dict[float, float]:
    """Assign a centre-x pixel coordinate to every bucket timestamp.

    width_mode
    ----------
    ``"fixed"``         Equal column width regardless of duration (default).
    ``"proportional"``  Column width proportional to wall-clock duration.
    ``"log"``           Log-scaled duration — compresses very long calls
                        while keeping short ones readable.
    """
    if not buckets_sorted:
        return {}
    if len(buckets_sorted) == 1:
        return {buckets_sorted[0]: label_w + pad_l}

    n  = len(buckets_sorted)
    t0 = buckets_sorted[0]

    if width_mode == "fixed":
        raw_steps = [1.0] * (n - 1)
    elif width_mode == "proportional":
        raw_steps = [
            max(1e-9, buckets_sorted[i] - buckets_sorted[i - 1])
            for i in range(1, n)
        ]
    elif width_mode == "log":
        raw_steps = [
            math.log1p(max(0.0, buckets_sorted[i] - buckets_sorted[i - 1])) ** 0.5
            for i in range(1, n)
        ]
    else:
        raise ValueError(f"width_mode must be one of {_WIDTH_MODES}, got '{width_mode}'")

    # Classify each interval: only genuine instant-call columns (ToolCall,
    # MemoryCall, RAGQuery with is_instant=True) get a fixed narrow width.
    # Do NOT rely on timestamp proximity — a LLMCall that starts a few ms after
    # the previous state would be misclassified as instant by a TS_TOL check.
    _INSTANT_COL_W = 130.0  # px — SW/2 + 48px arrow + SW(icon) + 48px arrow + SW/2
    is_inst = [
        (buckets_sorted[i], buckets_sorted[i + 1]) in instant_pairs
        for i in range(n - 1)
    ]
    n_instant = sum(is_inst)
    n_normal  = (n - 1) - n_instant

    # Total canvas for normal columns only
    normal_total = max(1400.0, n_normal * 160.0) if n_normal else 0.0
    normal_raw_steps = [r for r, inst in zip(raw_steps, is_inst) if not inst]
    normal_raw_total = sum(normal_raw_steps) or 1.0

    x = label_w + pad_l
    positions: dict[float, float] = {t0: x}
    for i, raw in enumerate(raw_steps):
        if is_inst[i]:
            step = _INSTANT_COL_W
        else:
            step = max(min_col, raw / normal_raw_total * normal_total)
        x += step
        positions[buckets_sorted[i + 1]] = x
    return positions


# ---------------------------------------------------------------------------
# SVG helpers
# ---------------------------------------------------------------------------

def _esc(t: str) -> str:
    """Escape for SVG text/title content."""
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _ea(t: str) -> str:
    """Escape for use inside a double-quoted HTML/SVG attribute value."""
    return (
        t.replace("&", "&amp;").replace("<", "&lt;")
         .replace(">", "&gt;").replace('"', "&quot;")
         .replace("\n", "&#10;").replace("\r", "")
    )


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_BG        = "#0f172a"
_LANE_BG   = "#1e293b"
_LANE_ALT  = "#172032"
_SEP       = "#334155"
_LABEL_C   = "#94a3b8"
_TITLE_C   = "#f1f5f9"
_STATE_F      = "#ffffff"
_STATE_S      = "#475569"
_STATE_T      = "#1e293b"
_BADGE_F      = "#f87171"
_CONN_C       = "#475569"
_ARROW_C      = "#64748b"
_USER_ACTOR_C    = "#eab308"   # yellow-500: user actor (distinct from LLM orange #ea580c)
_USER_ACTOR_OFFSET = 60          # px from boundary state centre to user box centre

_LABEL_W  = 108
_PAD_L    = 80   # must fit user box left edge: UA_OFFSET + STATE_W/2 + margin past label col
_PAD_R    = 80   # must fit user box right edge: UA_OFFSET + STATE_W/2 + margin
_TITLE_H  = 48
_LEGEND_H = 34
_LANE_H   = 68
_LANE_MID = 34
_PAD_BOT  = 20
_STATE_W    = 34
_STATE_H    = 26
_TRANS_H    = 26
_BADGE_R    = 10
_ARR_GAP    = 10
_MIN_TRANS_W = 80

_LEVEL_ACCENT: dict[str, str] = {
    "session": PALETTE["session"],
    "mas":     PALETTE["mas"],
    "agent":   PALETTE["agent"],
    "call":    PALETTE["processing"],
}


# ---------------------------------------------------------------------------
# SVG renderer
# ---------------------------------------------------------------------------

def _render_svg(
    state_reg: dict[float, StateNode],
    lanes: list[LaneDef],
    title: str,
    width_mode: str = "fixed",
    show_user_actors: bool = True,
) -> str:
    all_buckets = sorted(state_reg.keys())
    # Sub-states (e.g. S2a) have label_override and must NOT consume a numeric
    # slot — otherwise the next plain state (S3) would be numbered S4.
    _numbered_buckets = [b for b in all_buckets if not state_reg[b].label_override]
    _numbered_seq     = {b: i + 1 for i, b in enumerate(_numbered_buckets)}
    # state_num maps every bucket to its display number (sub-states keep the
    # parent number so positional lookups still work; the label_override takes
    # precedence when rendering).
    state_num: dict[float, int] = {
        b: _numbered_seq.get(b, _numbered_seq.get(
            max((nb for nb in _numbered_buckets if nb < b), default=_numbered_buckets[0])
            if _numbered_buckets else b, 1
        ))
        for b in all_buckets
    }
    if not all_buckets:
        return "<svg xmlns='http://www.w3.org/2000/svg'><text fill='white' y='20'>No data</text></svg>"

    # Build set of genuine instant-call column intervals (ToolCall/MemoryCall/RAGQuery,
    # not ProcessingCall which overlays its own state bucket).
    instant_pairs: frozenset[tuple[float, float]] = frozenset(
        (tr.start_ts, tr.end_ts)
        for lane in lanes
        for tr in lane.sequence
        if isinstance(tr, TransNode) and tr.is_instant and tr.call_type != "ProcessingCall"
    )

    xpos = _compute_x_positions(all_buckets, _LABEL_W, _PAD_L, min_col=150.0, width_mode=width_mode, instant_pairs=instant_pairs)

    total_w = max(xpos.values()) + _PAD_R
    total_h = _TITLE_H + _LEGEND_H + len(lanes) * _LANE_H + _PAD_BOT

    def cx(ts: float) -> float:
        snapped = min(all_buckets, key=lambda b: abs(b - ts))
        return xpos.get(snapped, _LABEL_W + _PAD_L)

    def lane_y(li: int) -> float:
        return float(_TITLE_H + _LEGEND_H + li * _LANE_H)

    def lane_cy(li: int) -> float:
        return lane_y(li) + _LANE_MID

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg"',
        f' width="{total_w:.0f}" height="{total_h:.0f}"',
        f' viewBox="0 0 {total_w:.0f} {total_h:.0f}"',
        f' font-family="ui-monospace,SFMono-Regular,Consolas,monospace"',
        f' font-size="11">',
        f'<rect width="{total_w:.0f}" height="{total_h:.0f}" fill="{_BG}"/>',
        '<defs>',
        f'<marker id="arr" markerWidth="6" markerHeight="5" refX="5" refY="2.5" orient="auto">',
        f'<path d="M0,0 L6,2.5 L0,5 Z" fill="{_ARROW_C}"/></marker>',
        '</defs>',
    ]

    # Title
    parts.append(
        f'<text x="{_LABEL_W + _PAD_L:.0f}" y="{_TITLE_H - 12}"',
    )
    parts.append(
        f' font-size="16" font-weight="bold" fill="{_TITLE_C}">{_esc(title)}</text>',
    )

    # Legend
    leg_top = _TITLE_H
    parts.append(f'<rect x="0" y="{leg_top}" width="{total_w:.0f}" height="{_LEGEND_H}" fill="{_LANE_ALT}"/>')
    parts.append(f'<text x="8" y="{leg_top + 22}" font-size="10" font-weight="bold" fill="{_LABEL_C}">LEVEL</text>')
    swatches = [
        ("session",    PALETTE["session"]),
        ("mas",        PALETTE["mas"]),
        ("agent",      PALETTE["agent"]),
        ("llm",        PALETTE["llm"]),
        ("tool",       PALETTE["tool"]),
        ("memory",     PALETTE["memory"]),
        ("rag",        PALETTE["rag"]),
        ("processing", PALETTE["processing"]),
        ("user",       _USER_ACTOR_C),
    ]
    sx = float(_LABEL_W + 16)
    for slabel, scol in swatches:
        parts.append(f'<rect x="{sx:.0f}" y="{leg_top + 11}" width="12" height="12" fill="{scol}" rx="2"/>')
        parts.append(f'<text x="{sx + 16:.0f}" y="{leg_top + 22}" font-size="10" fill="{_LABEL_C}">{slabel}</text>')
        sx += 16 + len(slabel) * 6.8 + 12

    # Lane backgrounds + labels
    for li, lane in enumerate(lanes):
        lt  = lane_y(li)
        bg  = _LANE_BG if li % 2 == 0 else _LANE_ALT
        acc = _LEVEL_ACCENT.get(lane.level, _SEP)
        parts += [
            f'<rect x="0" y="{lt:.0f}" width="{total_w:.0f}" height="{_LANE_H}" fill="{bg}"/>',
            f'<rect x="0" y="{lt:.0f}" width="4" height="{_LANE_H}" fill="{acc}"/>',
            f'<line x1="0" y1="{lt:.0f}" x2="{total_w:.0f}" y2="{lt:.0f}" stroke="{_SEP}" stroke-width="0.5"/>',
            f'<text x="{_LABEL_W - 8}" y="{lt + _LANE_MID + 4:.0f}" text-anchor="end" font-size="11" fill="{_LABEL_C}">{_esc(lane.label)}</text>',
        ]

    bot = lane_y(len(lanes))
    parts.append(f'<line x1="0" y1="{bot:.0f}" x2="{total_w:.0f}" y2="{bot:.0f}" stroke="{_SEP}" stroke-width="0.5"/>')

    # ── Phase 1: lifelines + transitions (all lanes, drawn first) ───────────
    for li, lane in enumerate(lanes):
        cy  = lane_cy(li)
        seq = lane.sequence
        if not seq:
            continue

        # Lifeline
        state_xs = [cx(el.ts) for el in seq if isinstance(el, StateNode)]
        if len(state_xs) >= 2:
            parts.append(
                f'<line x1="{state_xs[0]:.1f}" y1="{cy:.1f}"'
                f' x2="{state_xs[-1]:.1f}" y2="{cy:.1f}"'
                f' stroke="{_SEP}" stroke-width="0.8" stroke-dasharray="3,4" opacity="0.4"/>'
            )

        # Transitions (instant calls deferred to Phase 4)
        for el in seq:
            if not isinstance(el, TransNode):
                continue
            if el.is_instant:
                continue

            # If the lane has an instant-call icon at start_ts, push the bar
            # right to start after the icon (avoids overlap).
            _has_instant_here = any(
                isinstance(e, TransNode) and e.is_instant
                and abs(e.start_ts - el.start_ts) <= 1e-6
                for e in seq
            )
            if _has_instant_here:
                x_left = cx(el.start_ts) + _STATE_W // 2 + 4 + _STATE_W + _ARR_GAP
            else:
                x_left = cx(el.start_ts) + _STATE_W // 2 + _ARR_GAP
            x_right = cx(el.end_ts)   - _STATE_W // 2 - _ARR_GAP
            x_right = max(x_right, x_left + _MIN_TRANS_W)
            tw    = x_right - x_left
            mid   = (x_left + x_right) / 2
            ty    = cy - _TRANS_H // 2
            color = el.color

            # Transition tooltip: input → output
            raw_content = (
                (el.hover_in or "(no input)")
                + "\n\n→\n\n"
                + (el.hover_out or "(no output)")
            )
            content = _ea(raw_content[:1200])

            parts.append(
                f'<rect x="{x_left:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{_TRANS_H}"'
                f' rx="4" fill="{color}"'
                f' data-label="{_esc(el.label)}"'
                f' data-content="{content}"'
                f' style="cursor:pointer"/>'
            )
            max_chars = max(3, int(tw / 7))
            parts.append(
                f'<text x="{mid:.1f}" y="{cy + 4:.1f}"'
                f' text-anchor="middle" font-size="10" font-weight="bold"'
                f' fill="#ffffff" pointer-events="none">{_esc(el.label[:max_chars])}</text>'
            )
            bx = min(x_left + tw * 0.82, x_right - _BADGE_R - 1)
            by = ty + _BADGE_R + 1
            parts += [
                f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{_BADGE_R}" fill="{_BADGE_F}"/>',
                f'<text x="{bx:.1f}" y="{by + 4:.1f}" text-anchor="middle"'
                f' font-size="9" font-weight="bold" fill="#ffffff">{el.seq}</text>',
            ]
            # Skip left arrow when an instant-call icon fills that space.
            if not _has_instant_here:
                arr_x0 = cx(el.start_ts) + _STATE_W // 2
                if x_left - arr_x0 > 2:
                    parts.append(
                        f'<line x1="{arr_x0:.1f}" y1="{cy:.1f}" x2="{x_left:.1f}" y2="{cy:.1f}"'
                        f' stroke="{_ARROW_C}" stroke-width="1.5" marker-end="url(#arr)"/>'
                    )
            arr_x2 = cx(el.end_ts) - _STATE_W // 2
            if arr_x2 - x_right > 2:
                parts.append(
                    f'<line x1="{x_right:.1f}" y1="{cy:.1f}" x2="{arr_x2:.1f}" y2="{cy:.1f}"'
                    f' stroke="{_ARROW_C}" stroke-width="1.5" marker-end="url(#arr)"/>'
                )

    # ── Phase 2: vertical shared-state connectors (between lane centers) ────
    # Drawn after transitions but before state boxes so they appear behind states.
    bucket_to_lane_indices: dict[float, list[int]] = defaultdict(list)
    for li, lane in enumerate(lanes):
        seen_b: set[float] = set()
        for el in lane.sequence:
            if isinstance(el, StateNode) and el.ts not in seen_b:
                bucket_to_lane_indices[el.ts].append(li)
                seen_b.add(el.ts)

    for ts, lane_indices in sorted(bucket_to_lane_indices.items()):
        unique = sorted(set(lane_indices))
        if len(unique) < 2:
            continue
        xc = cx(ts)
        # Draw segment between each consecutive pair of contributing lanes so
        # the line only appears in the gap (not through the state boxes).
        for a, b in zip(unique, unique[1:]):
            y1 = lane_cy(a) + _STATE_H // 2 + 2
            y2 = lane_cy(b) - _STATE_H // 2 - 2
            if y2 > y1:
                parts.append(
                    f'<line x1="{xc:.1f}" y1="{y1:.1f}" x2="{xc:.1f}" y2="{y2:.1f}"'
                    f' stroke="{_CONN_C}" stroke-width="1.5" stroke-dasharray="4,3" opacity="0.85"/>'
                )

    def _svg_user_actor(scx: float, cy: float, is_entry: bool, hover: str) -> None:
        """Draw a box-shaped user node adjacent to the boundary state.

        Same size as a state box (SW×SH), filled with user colour, with a
        small person silhouette drawn in dark ink inside.  The direction
        (entry / exit) is implicit from position — no text label needed.
        """
        ux      = scx - _USER_ACTOR_OFFSET if is_entry else scx + _USER_ACTOR_OFFSET
        caption = "User: input" if is_entry else "User: output"
        content = _ea(hover[:1200])

        # Arrow: from user-box edge to state-box edge (entry) or reverse (exit)
        _hw = _STATE_W // 2
        ax0 = ux  + _hw + _ARR_GAP if is_entry else scx + _hw + _ARR_GAP
        ax1 = scx - _hw - _ARR_GAP if is_entry else ux  - _hw - _ARR_GAP
        if ax1 > ax0 + 2:
            parts.append(
                f'<line x1="{ax0:.1f}" y1="{cy:.1f}" x2="{ax1:.1f}" y2="{cy:.1f}"'
                f' stroke="{_USER_ACTOR_C}" stroke-width="1.5" marker-end="url(#arr)"/>'
            )

        # Box (same dimensions as state boxes, user colour fill)
        bx2 = ux - _hw
        by2 = cy - _STATE_H // 2
        parts.append(
            f'<rect x="{bx2:.1f}" y="{by2:.1f}" width="{_STATE_W}" height="{_STATE_H}"'
            f' rx="3" fill="{_USER_ACTOR_C}" stroke="{_USER_ACTOR_C}"'
            f' data-label="{caption}" data-content="{content}" style="cursor:pointer"/>'
        )
        # Person silhouette in dark ink, scaled to fit inside the box
        head_cy = cy - 5
        parts.extend([
            f'<circle cx="{ux:.1f}" cy="{head_cy:.1f}" r="4"'
            f' fill="#0f172a" pointer-events="none"/>',
            f'<path d="M {ux - 6:.1f},{cy + 4:.1f} A 6,6 0 0 1 {ux + 6:.1f},{cy + 4:.1f} Z"'
            f' fill="#0f172a" pointer-events="none"/>',
        ])

    # ── Phase 3: state boxes (drawn last — on top of everything) ────────────
    for li, lane in enumerate(lanes):
        cy  = lane_cy(li)
        seen_buckets: set[float] = set()
        for el in lane.sequence:
            if not isinstance(el, StateNode):
                continue
            if el.ts in seen_buckets:
                continue
            seen_buckets.add(el.ts)
            scx = cx(el.ts)
            sx2 = scx - _STATE_W // 2
            sy2 = cy  - _STATE_H // 2
            # Use per-lane hover when available; fall back to global hover.
            lane_hover = el.hover_by_lane.get(lane.lane_id, el.hover)
            content  = _ea(lane_hover[:1200])
            sn       = state_num.get(el.ts, "?")
            slabel   = el.label_override or f"S{sn}"
            if el.is_interrupted:
                _sfill   = "#2d1a00"
                _sstroke = "#f59e0b"
                _sdash   = ' stroke-dasharray="4,3"'
                _badge   = '\u26a0'  # ⚠
                _btcolor = "#f59e0b"
            elif el.is_error:
                _sfill   = "#2d0000"
                _sstroke = "#ef4444"
                _sdash   = ' stroke-dasharray="4,3"'
                _badge   = '\u2717'  # ✗
                _btcolor = "#ef4444"
            else:
                _sfill   = _STATE_F
                _sstroke = _STATE_S
                _sdash   = ''
                _badge   = ''
                _btcolor = _STATE_T
            parts += [
                f'<rect x="{sx2:.1f}" y="{sy2:.1f}" width="{_STATE_W}" height="{_STATE_H}"'
                f' rx="3" fill="{_sfill}" stroke="{_sstroke}" stroke-width="1.5"{_sdash}'
                f' data-label="{slabel}" data-content="{content}"'
                f' style="cursor:pointer"/>',
                f'<text x="{scx:.1f}" y="{cy + 4:.1f}" text-anchor="middle"'
                f' font-size="9" font-weight="bold" fill="{_btcolor}"'
                f' pointer-events="none">{slabel}</text>',
            ]
            if _badge:
                # Small badge icon in top-right corner of the state box
                parts.append(
                    f'<text x="{sx2 + _STATE_W - 2:.1f}" y="{sy2 + 7:.1f}"'
                    f' text-anchor="end" font-size="7" fill="{_btcolor}"'
                    f' pointer-events="none">{_badge}</text>'
                )
            # Person-icon user node adjacent to the boundary state (session lane only)
            if show_user_actors and lane.level == "session" and (el.is_user_entry or el.is_user_exit):
                _svg_user_actor(scx, cy, el.is_user_entry, lane_hover)

    # ── Phase 4: instant call icons (on top of state boxes) ─────────────────
    for li, lane in enumerate(lanes):
        cy  = lane_cy(li)
        seen_instant: set[str] = set()
        for el in lane.sequence:
            if not isinstance(el, TransNode) or not el.is_instant:
                continue
            if el.node_id in seen_instant:
                continue
            seen_instant.add(el.node_id)
            gcx  = cx(el.start_ts)
            gw   = _STATE_W
            gh   = _STATE_H
            # Position icon immediately to the right of the state box: state right edge + 4px gap + half icon
            gcx_icon = gcx + _STATE_W // 2 + 4 + _STATE_W // 2
            gx   = gcx_icon - gw // 2
            ty   = cy - gh // 2
            icon = _INSTANT_ICON.get(el.call_type, _INSTANT_ICON_DEFAULT)
            content = _ea((el.hover_in or "(no input)")[:1200])
            parts += [
                f'<rect x="{gx:.1f}" y="{ty:.1f}" width="{gw}" height="{gh}"'
                f' rx="3" fill="{el.color}" stroke="#475569" stroke-width="1.5"'
                f' data-label="{_esc(el.label)}"'
                f' data-content="{content}"'
                f' style="cursor:pointer"/>',
                f'<text x="{gcx_icon:.1f}" y="{cy + 4:.1f}"'
                f' text-anchor="middle" font-size="12"'
                f' fill="#ffffff" pointer-events="none">{icon}</text>',
            ]

    parts.append('</svg>')
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# D3 interactive HTML renderer
# ---------------------------------------------------------------------------

def _build_chart_data(
    state_reg: dict[float, StateNode],
    lanes: list[LaneDef],
    title: str,
    width_mode: str,
    show_user_actors: bool = True,
    show_time_axis: bool = True,
    annotations: dict | None = None,
    records: list[dict] | None = None,
) -> dict:
    """Serialize the DAG to a JSON-serialisable dict for the D3 renderer.

    Boundaries are already structurally aligned by ``_align_record_boundaries``
    before the DAG is assembled, so every lane uses the exact same timestamp
    set — no heuristic timestamp merging needed here.
    """
    all_buckets = sorted(state_reg.keys())
    _numbered_buckets2 = [b for b in all_buckets if not state_reg[b].label_override]
    _numbered_seq2     = {b: i + 1 for i, b in enumerate(_numbered_buckets2)}
    state_num   = {
        b: _numbered_seq2.get(b, _numbered_seq2.get(
            max((nb for nb in _numbered_buckets2 if nb < b), default=_numbered_buckets2[0])
            if _numbered_buckets2 else b, 1
        ))
        for b in all_buckets
    }

    bucket_to_lanes: dict[float, list[int]] = defaultdict(list)
    for li, lane in enumerate(lanes):
        seen: set[float] = set()
        for el in lane.sequence:
            if isinstance(el, StateNode) and el.ts not in seen:
                bucket_to_lanes[el.ts].append(li)
                seen.add(el.ts)

    shared_buckets = [
        {"ts": b, "laneIndices": sorted(set(ls))}
        for b, ls in sorted(bucket_to_lanes.items())
        if len(set(ls)) >= 2
    ]

    ann = annotations or {}
    hl_agents = {str(a).lower() for a in (ann.get("highlight_agents") or [])}

    # gap_ts_set: timestamps where at least one pin was resolved.
    # ALL lanes sharing that timestamp get gapMarker=true (visible ring).
    # pin_map: (lane_id, ts) → {note, excerpt}  — only the matching agent lane
    # carries the annotation text; other lanes get the ring only.
    gap_ts_set: set[float] = set()
    pin_map: dict[tuple[str, float], dict] = {}
    pins = ann.get("pins") or []
    if pins and records:
        cid_to_rec = {r["call_id"]: r for r in records if r.get("call_id")}
        for pin in pins:
            cid = str(pin.get("call_id", "")).strip()
            if not cid:
                continue
            matched = cid_to_rec.get(cid)
            if matched is None:
                # prefix match
                for rec_id, rec in cid_to_rec.items():
                    if rec_id.startswith(cid) or cid.startswith(rec_id):
                        matched = rec
                        break
            if matched:
                end_ts = matched.get("end_ts") or matched.get("start_ts")
                if end_ts:
                    gap_ts_set.add(end_ts)   # ring on every lane at this ts
                    for lane in lanes:
                        if (lane.lane_id == "agents"
                                or lane.lane_id.lower() == matched.get("agent_id", "").lower()):
                            pin_map[(lane.lane_id, end_ts)] = {
                                "note":    str(pin.get("note", "") or ""),
                                "excerpt": str(pin.get("excerpt", "") or ""),
                            }
                            break

    lanes_json = []
    for lane in lanes:
        seq: list[dict] = []
        for el in lane.sequence:
            if isinstance(el, StateNode):
                _pin = pin_map.get((lane.lane_id, el.ts), {})
                seq.append({
                    "type":          "state",
                    "ts":            el.ts,
                    "num":           state_num.get(el.ts, 0),
                    "nodeId":        el.node_id,
                    "labelOverride": el.label_override,
                    "hover":         el.hover,
                    "hoverByLane":   el.hover_by_lane,
                    "userEntry":     el.is_user_entry,
                    "userExit":      el.is_user_exit,
                    "laneRestart":   el.is_lane_restart,
                    "connectorOnly": el.ts in lane.connector_only_ts,
                    "interrupted":   el.is_interrupted,
                    "isError":       el.is_error,
                    "gapMarker":     el.ts in gap_ts_set,
                    "pinNote":       _pin.get("note")    or None,
                    "pinExcerpt":    _pin.get("excerpt") or None,
                    **({"isFork": True, "parallelGroupId": el.parallel_group_id,
                        "parallelSize": el.parallel_size} if el.is_fork else {}),
                    **({"isJoin": True, "parallelGroupId": el.parallel_group_id,
                        "parallelSize": el.parallel_size} if el.is_join else {}),
                    **({
                        "cprData": el.cpr_data,
                        "model":   el.model,
                    } if el.cpr_data else {}),
                })
            elif isinstance(el, TransNode):
                _td: dict[str, Any] = {
                    "type":     "trans",
                    "callType": el.call_type,
                    "label":    el.label,
                    "startTs":  el.start_ts,
                    "endTs":    el.end_ts,
                    "seq":      el.seq,
                    "color":    el.color,
                    "hoverIn":  el.hover_in,
                    "hoverOut": el.hover_out,
                    "isInstant": el.is_instant,
                }
                if el.cpr_data:
                    _td["cprData"] = el.cpr_data
                if el.model:
                    _td["model"] = el.model
                if el.parallel_group_id:
                    _td["parallelGroupId"] = el.parallel_group_id
                    _td["parallelRank"]    = el.parallel_rank
                    _td["parallelSize"]    = el.parallel_size
                seq.append(_td)
        _lane_d: dict[str, Any] = {
            "laneId":   lane.lane_id,
            "level":    lane.level,
            "label":    lane.label,
            "sequence": seq,
        }
        if lane.parallel_spans:
            _lane_d["parallelSpans"] = lane.parallel_spans
        lanes_json.append(_lane_d)

    t_min_chart = all_buckets[0]  if all_buckets else 0.0
    t_max_chart = all_buckets[-1] if all_buckets else 0.0
    return {
        "title":            title,
        "widthMode":        width_mode,
        "buckets":          all_buckets,
        "sharedBuckets":    shared_buckets,
        "lanes":            lanes_json,
        "showUserActors":   show_user_actors,
        "tMin":             t_min_chart,
        "tMax":             t_max_chart,
        "showTimeAxis":     show_time_axis,
        "highlightAgents":  ann.get("highlight_agents") or [],
    }




_D3_TEMPLATE = Path(__file__).parent / "assets" / "multilevel.html"


def _fmt_d3_html(data: dict) -> str:
    chart_json = json.dumps(data, ensure_ascii=False, default=str)
    tmpl = _D3_TEMPLATE.read_text(encoding="utf-8")
    return (
        tmpl
        .replace("{title}", _esc(data["title"]))
        .replace("{chart_json}", chart_json)
    )


def build_trajectory_chart_data(
    trace: "Union[str, Path, list[dict]]",
    title: str = "MAS Multilevel Trajectory",
    width_mode: str = "log",
    show_user_actors: bool = True,
    show_time_axis: bool = True,
    show_provenance: bool = True,
    annotations: dict | None = None,
) -> dict:
    """Build the chart data dict for the D3 multilevel renderer.

    This is the **data-preparation stage** of the pipeline — equivalent to
    the server side when the UI path is used.  The browser renders the chart
    via the D3 renderer already loaded in the ``<iframe>`` by calling
    ``iframe.contentWindow.masUpdateChart(data)`` or via ``postMessage``.

    Returns
    -------
    dict
        JSON-serialisable dict that the ``multilevel.html`` D3 renderer
        expects as ``const CHART = {...}``.  Pass it to :func:`_fmt_d3_html`
        to get a self-contained HTML page (pipeline / static path), or send
        it over WebSocket as ``{type: "viz_data", data: <this dict>}`` for
        the live UI path.

    Examples
    --------
    Pipeline (static)::

        data = build_trajectory_chart_data(events, title="My Trace")
        html = _fmt_d3_html(data)   # → self-contained HTML artifact

    UI / WebSocket (live)::

        # Server
        data = build_trajectory_chart_data(events_list, title="My Trace")
        await ws.send_json({"type": "viz_data", "pane_id": "trace-traj", "data": data})

        # Browser (multilevel.html postMessage listener)
        iframe.contentWindow.postMessage({type: "mas_chart_update", data: data}, "*")
        # → masUpdateChart(data) re-renders the chart in-place
    """
    if not isinstance(trace, list):
        trace = load_trace(trace)
    if not trace:
        return {}
    records = _build_call_records(trace)
    if not records:
        return {}
    state_reg, lanes = _build_dag(records, trace, show_provenance=show_provenance)
    if not lanes:
        return {}
    return _build_chart_data(
        state_reg, lanes,
        title=title,
        width_mode=width_mode,
        show_user_actors=show_user_actors,
        show_time_axis=show_time_axis,
        annotations=annotations,
        records=records,
    )


def build_trajectory_chart_data_from_kg(
    source: "Any",
    query: "Any | None" = None,
    title: str = "MAS Multilevel Trajectory",
    width_mode: str = "log",
    show_user_actors: bool = True,
    show_time_axis: bool = True,
    show_provenance: bool = True,
) -> dict:
    """KG-backed variant of :func:`build_trajectory_chart_data`.

    Used by the WebSocket handler ``_handle_kg_viz`` to compute the chart
    data dict that is sent to the browser as ``{type: "viz_data", data: ...}``.
    The browser's ``masUpdateChart(data)`` re-renders the D3 chart in-place
    without reloading D3 from CDN.

    Parameters
    ----------
    source:
        :class:`~mas.lab.plots.kg_adapter.KGSource` instance, ``dict`` (raw
        KG), or ``str``/``Path`` (kg.json file path).
    query:
        Optional :class:`~mas.lab.plots.kg_adapter.FacetQuery`.
    """
    from mas.lab.plots.kg_adapter import KGSource, FacetQuery as _FQ

    if isinstance(source, (str, Path, dict)):
        src = KGSource(source) if isinstance(source, dict) else KGSource.from_file(source)
    else:
        src = source

    q = FacetQuery.from_dict(query) if isinstance(query, dict) else query  # type: ignore[assignment]
    records, events = src.load(q)
    if not records:
        return {}
    state_reg, lanes = _build_dag(records, events, show_provenance=show_provenance)
    if not lanes:
        return {}
    return _build_chart_data(
        state_reg, lanes,
        title=title,
        width_mode=width_mode,
        show_user_actors=show_user_actors,
        show_time_axis=show_time_axis,
        records=records,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def plot_multilevel_trajectory(
    trace: Union[str, Path, list[dict]],
    fmt: str = "html",
    title: str = "MAS Multilevel Trajectory",
    width_mode: str = "log",
    show_user_actors: bool = True,
    show_time_axis: bool = True,
    show_provenance: bool = True,
    annotations: dict | None = None,
) -> str:
    """Generate a multilevel trajectory DAG diagram.

    Parameters
    ----------
    trace:
        Event list, JSONL file path, or run_id string.
    fmt:
        ``"html"`` (default) — self-contained dark HTML with JS tooltips.
        ``"svg"``  — raw SVG string.
    title:
        Diagram title.
    width_mode:
        Column-width scaling for transitions.

        ``"fixed"``         Equal width for every column (default).
        ``"proportional"``  Width proportional to wall-clock duration.
                            Long LLM calls get wide columns; tool calls may
                            be very narrow.
        ``"log"``           Logarithmic scaling — compresses very long calls
                            while keeping short calls readable.
    show_user_actors:
        When ``True`` (default) the first and last states are rendered as amber
        stickman actor shapes in the Session lane, with a ``W`` (write/input)
        badge on the entry node and an ``R`` (read/output) badge on the exit
        node.  Set to ``False`` to render those states as ordinary boxes.
    show_time_axis:
        When ``True`` (default, HTML only) a time ruler is drawn below the
        diagram showing relative timestamps (+Xs) at each state boundary.
        Hover tooltips also always include the call start/end times and type.
    show_provenance:
        When ``True`` (default) each LLM call and processing call that carries
        L4 context-provenance data (``context_part_contributed`` events, or
        per-actor ``segments``) renders a rich CPR card on click/hover — a
        pie chart of source categories, token counts, and a per-part chain.
        Set to ``False`` to omit all CPR data from the output (lighter HTML,
        useful for sharing / publishing).
    """
    if not isinstance(trace, list):
        trace = load_trace(trace)
    if not trace:
        return "(empty trace)"

    records = _build_call_records(trace)
    if not records:
        return "(no timed execution records found in trace)"

    state_reg, lanes = _build_dag(records, trace, show_provenance=show_provenance)
    if not lanes:
        return "(empty DAG)"

    fmt = fmt.lower()
    if fmt == "svg":
        return _render_svg(state_reg, lanes, title=title, width_mode=width_mode,
                           show_user_actors=show_user_actors)
    if fmt == "html":
        data = _build_chart_data(state_reg, lanes, title=title, width_mode=width_mode,
                                 show_user_actors=show_user_actors,
                                 show_time_axis=show_time_axis,
                                 annotations=annotations,
                                 records=records)
        return _fmt_d3_html(data)
    raise ValueError(f"Unknown format '{fmt}'. Use: html, svg")


def plot_multilevel_trajectory_from_kg(
    source: "Union[dict, Path, str, Any]",
    query: "Any | None" = None,
    fmt: str = "html",
    title: str = "MAS Multilevel Trajectory",
    width_mode: str = "log",
    show_user_actors: bool = True,
    show_time_axis: bool = True,
    show_provenance: bool = True,
    annotations: dict | None = None,
) -> str:
    """Generate a multilevel trajectory diagram from a KG (kg.json).

    This is the KG-backed counterpart of :func:`plot_multilevel_trajectory`.
    Instead of consuming raw ``events.jsonl`` (start/end pairs), it reads the
    already-collapsed call records from a Knowledge Graph and applies an
    optional :class:`~mas.lab.plots.kg_adapter.FacetQuery` filter before
    rendering.

    Parameters
    ----------
    source:
        One of:

        * A ``KGSource`` instance (most flexible — supports live Neo4j sources).
        * A ``dict`` — raw ``{"nodes": [...], "edges": [...]}`` KG payload.
        * A ``str`` or ``Path`` — path to a ``kg.json`` file.
    query:
        Optional :class:`~mas.lab.plots.kg_adapter.FacetQuery` instance (or
        ``None`` for the full KG).  Filters by ``session_id``, ``run_id``,
        ``agent_ids``, ``call_types``, and/or ``time_range``.
    fmt:
        ``"html"`` (default) or ``"svg"`` — same as
        :func:`plot_multilevel_trajectory`.
    title, width_mode, show_user_actors, show_time_axis, show_provenance, annotations:
        Same semantics as :func:`plot_multilevel_trajectory`.

        .. note::
            KG-backed traces do not carry ``context_part_contributed`` events,
            so ``show_provenance=True`` will simply produce no CPR cards when
            the source KG was generated without an L4 observability plugin.
            The parameter is honoured for forward-compatibility (when future
            KG exporters include per-segment provenance fields).

    Returns
    -------
    str
        SVG string or self-contained HTML page.

    Examples
    --------
    ::

        from mas.lab.plots.multilevel_trajectory import plot_multilevel_trajectory_from_kg
        from mas.lab.plots.kg_adapter import FacetQuery, KGSource

        # From a kg.json file
        html = plot_multilevel_trajectory_from_kg("path/to/kg.json")

        # Filter to two agents
        html = plot_multilevel_trajectory_from_kg(
            "path/to/kg.json",
            query=FacetQuery(agent_ids=["orchestrator", "analyst"]),
        )

        # From a live Neo4j source (cisco-eti — KGQuerySource extends KGSource)
        source = KGQuerySource(session_id="abc-123")
        html = plot_multilevel_trajectory_from_kg(source)

    Pipeline step usage (cisco-eti ``PlotMultilevelTrajectoryKGStep``)::

        - name: plot-trajectory
          type: plot_multilevel_trajectory_kg
          depends_on: [normalize-native]
          config:
            agent_ids: [orchestrator, analyst]
            fmt: html
    """
    from mas.lab.plots.kg_adapter import KGSource, FacetQuery as _FQ

    # Normalise source
    if isinstance(source, (str, Path, dict)):
        if isinstance(source, dict):
            src = KGSource(source)
        else:
            src = KGSource.from_file(source)
    else:
        # Assume KGSource or compatible (duck typing: must have .load())
        src = source

    # Normalise query
    q: "_FQ | None" = None
    if query is not None:
        if isinstance(query, dict):
            q = _FQ.from_dict(query)
        else:
            q = query

    records, events = src.load(q)
    if not records:
        return "(no call records after applying query)"

    state_reg, lanes = _build_dag(records, events, show_provenance=show_provenance)
    if not lanes:
        return "(empty DAG)"

    fmt = fmt.lower()
    if fmt == "svg":
        return _render_svg(state_reg, lanes, title=title, width_mode=width_mode,
                           show_user_actors=show_user_actors)
    if fmt == "html":
        data = _build_chart_data(state_reg, lanes, title=title, width_mode=width_mode,
                                 show_user_actors=show_user_actors,
                                 show_time_axis=show_time_axis,
                                 annotations=annotations,
                                 records=records)
        return _fmt_d3_html(data)
    raise ValueError(f"Unknown format '{fmt}'. Use: html, svg")

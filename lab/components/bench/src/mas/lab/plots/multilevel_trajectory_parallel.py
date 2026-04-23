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
    "ThinkingCall":   "Think",
    "ThinkingEmit":   "Emit",
}

# Tolerance used exclusively for tree-traversal containment comparisons
# (NOT for bucketing or merging timestamps).
_TS_TOL: float = 0.05

# Icons for instant (≈0-duration) call types — rendered on top of state boxes.
_INSTANT_ICON: dict[str, str] = {
    "ProcessingCall": "⚙",
    "ToolCall":       "⚡",
}
_INSTANT_ICON_DEFAULT = "⊕"

# Short display labels for each processing_type (§3.20.3).
_PROC_TYPE_LABEL: dict[str, str] = {
    "prompt_engineering":     "⚙ prompt",
    "memory_injection":       "⚙ mem↓",
    "ontology_injection":     "⚙ onto↓",
    "context_compression":    "⚙ compr",
    "context_paging":         "⚙ page",
    "context_delegation_out": "⚙ ctx→",
    "context_delegation_in":  "⚙ ctx←",
    "content_propagation":    "⚙ prop",
}

# Human-readable operation names shown in the hover header.
_PROC_TYPE_OP_NAME: dict[str, str] = {
    "prompt_engineering":     "Prompt assembly",
    "memory_injection":       "Memory injection",
    "ontology_injection":     "Ontology injection",
    "context_compression":    "Context compression",
    "context_paging":         "Context paging",
    "context_delegation_out": "Context propagation → downstream",
    "context_delegation_in":  "Context propagation ← upstream",
    "content_propagation":    "Content propagation",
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
    # Parallel-agent fork / join markers (agent lane only).
    # is_fork: the moderator dispatched ≥2 agents simultaneously from this state.
    # is_join: all agents in the group have finished at this state.
    # parallel_group_id links the fork and join of the same group.
    is_fork:          bool = False
    is_join:          bool = False
    parallel_group_id: str = ""
    parallel_size:     int = 0   # N agents dispatched (set on is_fork states)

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
    # Parallel agent group info (set on agent-lane TransNodes only).
    parallel_group_id: str = ""   # non-empty → this bar is part of a parallel dispatch group
    parallel_rank:     int = 0    # 0-based position within the group
    parallel_size:     int = 1    # total N agents in the group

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


@dataclass
class ParallelGroup:
    """N TransNode items dispatched simultaneously (same start_ts, same parent).

    Placed inside a lane sequence in lieu of individual TransNode items when
    ``_detect_parallel_groups`` finds a fork/join batch.  The SVG renderer
    draws them as stacked bars bracketed by fork/join dashed verticals.
    """
    calls:    list   # list[TransNode]  — N parallel bars
    start_ts: float  # fork moment (shared dispatch timestamp)
    end_ts:   float  # join moment (max end_ts across all calls)

    @property
    def is_instant(self) -> bool:
        return False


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
        key = (agent_id, kind_base, tool_name)

        if kind.endswith("_start"):
            seq = call_seq[key]
            call_seq[key] += 1
            record: dict[str, Any] = {
                "call_id":        ev.get("call_id") or f"{kind_base}-{agent_id}-{seq}",
                "parent_call_id": ev.get("parent_call_id"),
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
                # barrier_id: set by the runtime when N>1 tool calls are co-dispatched
                # in a single LLM response.  Non-None means this record belongs to a
                # parallel group — the renderer reads this field directly without
                # inferring parallelism from timestamps.
                "barrier_id": ev.get("barrier_id"),
            }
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
        records.extend(pending_list)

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

    Uses ``parent_call_id`` exclusively — O(n), exact.  The runtime propagates
    ``parent_exec_call_id`` through the task payload for every delegation
    (Local, A2A, gRPC…), so ``execution_start`` events for sub-agents carry
    the correct parent link.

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

    Note on processing gaps: when a ``ProcessingCall`` record exists in the
    call tree (e.g. ``prompt_engineering``), it participates in Rules 1–3 and
    naturally occupies the gap between the agent boundary and the first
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
        sk[0]["start_ts"] = parent["start_ts"]
        # Rule 3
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
    _par_group_ctr: list[int] = [0]  # parallel group ID counter (closure, shared across DFS calls)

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
            # Collect all children whose window overlaps this merged range.
            group_kids = [
                ac for ac in agent_children
                if ac["start_ts"] >= cs - _TS_TOL and ac["end_ts"] <= ce + _TS_TOL
            ]
            # Tag as a parallel group when multiple children share the same dispatch window
            # (i.e. moderator fan-out: all children received start_ts ≈ cs).
            if len(group_kids) > 1:
                _par_group_ctr[0] += 1
                _g_id = f"par-{_par_group_ctr[0]}"
                for _rank, ac in enumerate(group_kids):
                    ac["_par_group_id"] = _g_id
                    ac["_par_rank"]     = _rank
                    ac["_par_size"]     = len(group_kids)
            for ac in group_kids:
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
            result.append(child)
            seen_ids.add(child["call_id"])
            # Recurse for calls nested under non-LLM parents (e.g. ToolCall
            # wrapping sub-calls).  LLMCalls are leaves in new traces.
            if child["call_type"] != "LLMCall":
                _collect(child["call_id"], child["start_ts"], child["end_ts"])

    for arec in agent_sequence:
        _collect(arec["call_id"], arec["start_ts"], arec["end_ts"])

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
            segs   = ann.get("segments") or []
            tokens = ann.get("total_tokens")
            seg_count = len(segs) if isinstance(segs, list) else (segs or 0)
            if seg_count:
                parts.append(f"{seg_count} seg")
            if tokens is not None:
                parts.append(f"{tokens} tok")
        result[best_rec["call_id"]].append(" ".join(parts))

    return dict(result)


def _merge_coinc_processing_calls(seq: list[dict]) -> list[dict]:
    """Collapse coincident point-in-time ProcessingCall records into one.

    When the runtime emits multiple sibling ProcessingCall spans at the same
    wall-clock instant (start_ts == end_ts == ts_now), each would produce a
    separate TransNode anchored between the exact same pair of StateNodes and
    rendered as perfectly overlapping bars.  This helper groups consecutive
    ProcessingCalls whose (start_ts, end_ts) pair is within ``_TS_TOL`` of
    each other into a single synthetic record with a combined label, so each
    coincident cluster occupies exactly one visual slot in the Calls lane.
    """
    if not seq:
        return seq
    result: list[dict] = []
    i = 0
    while i < len(seq):
        crec = seq[i]
        # Only merge point-in-time ProcessingCalls (start ≈ end).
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
            if len(group) == 1:
                result.append(crec)
            else:
                merged         = dict(crec)
                labels         = [r.get("label", "") for r in group]
                merged["label"] = " · ".join(l for l in labels if l)
                merged["input"]  = "\n---\n".join(r.get("input",  "") for r in group if r.get("input"))
                merged["output"] = "\n---\n".join(r.get("output", "") for r in group if r.get("output"))
                result.append(merged)
            i = j
        else:
            result.append(crec)
            i += 1
    return result


# ---------------------------------------------------------------------------
# Stage 3a — Detect parallel-dispatch groups in a flat call_sequence
# ---------------------------------------------------------------------------

def _detect_parallel_groups(call_sequence: list[dict]) -> list:
    """Group records that belong to the same parallel barrier.

    Returns a list of items, each being either:
      - a single ``dict``   (sequential call, unchanged)
      - a ``list[dict]``    (parallel batch)

    Records sharing the same non-None ``barrier_id`` form a parallel batch.
    Records with ``barrier_id=None`` are kept as individual items.
    """
    if not call_sequence:
        return []

    seen_barrier: dict[str, list[dict]] = {}
    order: list = []
    for rec in call_sequence:
        bid = rec.get("barrier_id")
        if bid:
            if bid not in seen_barrier:
                seen_barrier[bid] = []
                order.append(("barrier", bid))
            seen_barrier[bid].append(rec)
        else:
            order.append(("single", rec))

    groups: list = []
    for kind, val in order:
        if kind == "barrier":
            batch = seen_barrier[val]
            groups.append(batch[0] if len(batch) == 1 else batch)
        else:
            groups.append(val)
    return groups


# ---------------------------------------------------------------------------
# Stage 1b — Infer synthetic tool calls from untraced LLM-to-LLM gaps
# ---------------------------------------------------------------------------

def _build_dag(
    records: list[dict],
    events:  list[dict],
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

    # context_assembled events keyed by the narrowest enclosing call_id
    # (used to enrich prompt_engineering ProcessingCall hover with segment content)
    _ctx_assembled_for: dict[str, dict] = {}
    for _ev in events:
        if _ev.get("kind") != "context_assembled":
            continue
        _ev_agent = _ev.get("agent_id", "")
        _ev_ts    = float(_ev.get("timestamp") or 0)
        _best_ca: Optional[dict] = None
        _best_dur_ca = float("inf")
        for _rec in records:
            if _rec.get("agent_id") != _ev_agent:
                continue
            _rs = float(_rec.get("start_ts") or 0)
            _re = float(_rec.get("end_ts")   or 0)
            if _rs <= _ev_ts <= _re and (_re - _rs) < _best_dur_ca:
                _best_dur_ca = _re - _rs
                _best_ca = _rec
        if _best_ca is not None:
            _ctx_assembled_for[_best_ca["call_id"]] = _ev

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
    mas_records    = sorted([r for r in records if r["level"] == "mas"],
                            key=lambda r: r["start_ts"])
    agent_sequence = _make_agent_sequence(records, children_of, parent_of)
    call_sequence  = _merge_coinc_processing_calls(
        _make_call_sequence(agent_sequence, children_of)
    )

    seq_ctr = [0]

    def next_seq() -> int:
        seq_ctr[0] += 1
        return seq_ctr[0]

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
        # show assembled prompt structure (system prompt + task) in hoverOut.
        if ct == "ProcessingCall":
            _proc_name = rec.get("processing_name", "")
            _proc_type = rec.get("processing_type", "")
            _op_label  = _PROC_TYPE_OP_NAME.get(_proc_type, "") or _proc_name or "Processing"
            # Detect fallback case: input == raw processing_type name (not real task)
            _is_type_name_fallback = base_in in _PROC_TYPE_LABEL
            _task_in = "(task content not captured in this trace)" if _is_type_name_fallback else base_in
            # Build hover_in: operation name + input task
            base_in = f"Operation: {_op_label}\n\nInput:\n{_task_in}".strip()
            # For prompt_engineering, enrich hover_out with assembled segment content
            if _proc_type == "prompt_engineering":
                _ctx_ev   = _ctx_assembled_for.get(rec.get("call_id", ""), {})
                _segments = _ctx_ev.get("segments") or []
                _tok_total = _ctx_ev.get("total_tokens") or 0
                if _segments:
                    _seg_lines: list[str] = []
                    _ROLE_ICON = {"system": "[SYSTEM]", "user": "[USER]",
                                  "assistant": "[ASSISTANT]", "tool": "[TOOL]"}
                    for _seg in _segments:
                        _role    = _seg.get("role", "?").lower()
                        _content = str(_seg.get("content") or "").strip()
                        _tokens  = _seg.get("tokens") or 0
                        _icon    = _ROLE_ICON.get(_role, f"[{_role.upper()}]")
                        # Truncate long segments to keep hover readable
                        _preview = (_content[:300] + "…") if len(_content) > 300 else _content
                        _seg_lines.append(
                            f"{_icon}  ({_tokens} tok)\n{_preview}"
                        )
                    _n_seg = len(_segments)
                    _hover_out = (
                        f"Assembled — {_n_seg} segment{'s' if _n_seg != 1 else ''}"
                        f" · {_tok_total} tok\n\n"
                        + "\n\n---\n\n".join(_seg_lines)
                    )
                elif _hover_out and _hover_out not in ("assembled",) and _hover_out not in _PROC_TYPE_LABEL:
                    pass  # keep existing output (e.g. "3 segments · 500 tok")
                else:
                    _hover_out = ""
            elif _hover_out in ("", "assembled") or _hover_out in _PROC_TYPE_LABEL:
                # Clear meaningless status markers for non-prompt processing types
                _hover_out = ""
        return TransNode(
            node_id=node_id,
            call_type=ct,
            label=lbl,
            start_ts=s,
            end_ts=e,
            level=lane_level,
            agent_id=rec.get("agent_id", ""),
            seq=next_seq(),
            hover_in=(call_id_prefix + base_in + hint).strip(),
            hover_out=_hover_out,
            # ProcessingCall is a real bar in the chain (own state pair) — not instant.
            # Only calls whose start≈end AND whose type is not ProcessingCall are instant.
            is_instant=(ct not in ("AgentCall", "Session", "MASCall", "ProcessingCall") and abs(e - s) <= _TS_TOL),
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
    if agent_sequence:
        agent_lane = LaneDef("agents", "agent", "Agents")
        elems = [state(t_min, s_in, "session")]
        for i, arec in enumerate(agent_sequence):
            short  = arec["agent_id"].split(".")[-1][:18]
            end_ts = arec["end_ts"] if arec.get("end_ts", 0) > 0 else t_max
            # Populate the START state of each agent fragment with its input so
            # delegation handoff boundaries show the task being passed in.
            # Appending it ensures the lane has a visible state box at the
            # delegation boundary (no phantom bucket / spurious gap in the layout).
            # The JS renderer deduplicates when start_ts == previous end_ts.
            st_start = state(arec["start_ts"], arec.get("input", ""), "agent")
            st_start.hover_by_lane["agents"] = arec.get("input", "")
            elems.append(st_start)
            _tn_agent = trans(arec, lane_level="agent", node_id=f"tr-agent-{i}",
                              label=short, end_ts=end_ts)
            # Propagate parallel group tags from the record to the TransNode so
            # the renderer can draw fork/join markers and band backgrounds.
            _tn_agent.parallel_group_id = arec.get("_par_group_id", "")
            _tn_agent.parallel_rank     = arec.get("_par_rank", 0)
            _tn_agent.parallel_size     = arec.get("_par_size", 1)
            elems.append(_tn_agent)
            _agent_output = arec.get("output", "")
            # Use "agent_end" level (priority 4 > call=3) so the agent's
            # returned output is the authoritative content for the state box
            # at this boundary — not a call-layer own_out/next_inp value.
            _end_level = "agent_end" if _agent_output else "agent"
            st_end = state(end_ts, _agent_output, _end_level)
            st_end.hover_by_lane["agents"] = _agent_output
            elems.append(st_end)
        if not (isinstance(elems[-1], StateNode)
                and abs(elems[-1].ts - t_max) <= _TS_TOL):
            elems.append(state(t_max, s_out, "session"))
        # ── Mark fork / join StateNodes for parallel groups ───────────────────
        # Scan elems for consecutive agent TransNodes sharing a parallel_group_id,
        # then mark the StateNode immediately before the first as is_fork and the
        # one immediately after the last as is_join.  Only groups with ≥2 actors
        # (N >= 2) receive markers so single-agent delegation is not affected.
        _pg_tn_idx: dict[str, list[int]] = defaultdict(list)
        for _idx, _el in enumerate(elems):
            if isinstance(_el, TransNode) and _el.parallel_group_id:
                _pg_tn_idx[_el.parallel_group_id].append(_idx)
        for _g_id, _tn_idxs in _pg_tn_idx.items():
            if len(_tn_idxs) < 2:
                continue
            _fi = min(_tn_idxs) - 1
            _li = max(_tn_idxs) + 1
            if _fi >= 0 and isinstance(elems[_fi], StateNode):
                elems[_fi].is_fork           = True
                elems[_fi].parallel_group_id = _g_id
                elems[_fi].parallel_size     = len(_tn_idxs)
            if _li < len(elems) and isinstance(elems[_li], StateNode):
                elems[_li].is_join           = True
                elems[_li].parallel_group_id = _g_id
            # Hide intermediate end states of the parallel children in the Agent lane.
            # The group is rendered as a reconciled sequential block between fork and
            # join, so only the fork and final join states should remain visible here.
            _g_end_ts = sorted({
                _el.end_ts for _el in elems
                if isinstance(_el, TransNode) and _el.parallel_group_id == _g_id
            })
            for _ts in _g_end_ts[:-1]:
                agent_lane.connector_only_ts.add(_ts)
        agent_lane.sequence = elems
        lanes.append(agent_lane)

    # ── Call lane: direct call children of each agent fragment ───────────────
    if call_sequence:
        call_lane = LaneDef("calls", "call", "Calls")
        elems = [state(t_min, s_in, "session")]
        call_groups = _detect_parallel_groups(call_sequence)
        j = 0  # absolute index into call_sequence (for node_id stability)
        for g_idx, group in enumerate(call_groups):
            if isinstance(group, list):
                # ── Parallel batch: N tools dispatched simultaneously ─────────
                g_min = min(r["start_ts"] for r in group)
                g_max = max(r["end_ts"] if r.get("end_ts", 0) > 0 else t_max
                            for r in group)
                # Update the fork state's hover (same pattern as st_start: do NOT append —
                # the previous st_end at this timestamp is already in elems).
                st_fork = state(g_min, "", "call")
                st_fork.hover_by_lane["calls"] = (
                    "\u27eb parallel dispatch:\n"
                    + "\n".join(
                        f"  \u2022 {r.get('label') or r.get('call_type', '?')}: "
                        f"{r.get('input', '')[:60]}"
                        for r in group
                    )
                )
                par_nodes = [
                    trans(r, lane_level="call",
                          node_id=f"tr-par-{j + k}",
                          end_ts=r["end_ts"] if r.get("end_ts", 0) > 0 else t_max)
                    for k, r in enumerate(group)
                ]
                pg = ParallelGroup(calls=par_nodes, start_ts=g_min, end_ts=g_max)
                elems.append(pg)
                # Join state
                next_group = call_groups[g_idx + 1] if g_idx + 1 < len(call_groups) else None
                if next_group is not None:
                    _nrec = next_group[0] if isinstance(next_group, list) else next_group
                    join_hover = _nrec.get("input", "")
                else:
                    join_hover = group[-1].get("output", "")
                st_join = state(g_max, join_hover, "call")
                st_join.hover_by_lane["calls"] = join_hover
                elems.append(st_join)
                j += len(group)
            else:
                # ── Sequential single call ────────────────────────────────────
                crec   = group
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
                # ProcessingCall outputs are often just the processing-type name (e.g.
                # "prompt_engineering") or "assembled" — not real content.  Strip them
                # so they don't pollute the global state hover (which falls back from
                # the agents lane when hoverByLane["agents"] is empty).
                if ct_j == "ProcessingCall" and (
                    own_out in _PROC_TYPE_LABEL or own_out in ("", "assembled")
                ):
                    own_out = ""
                next_group = call_groups[g_idx + 1] if g_idx + 1 < len(call_groups) else None
                if next_group is not None:
                    _nrec = next_group[0] if isinstance(next_group, list) else next_group
                    next_inp = _nrec.get("input", "")
                else:
                    next_inp = ""
                end_hover = own_out or next_inp
                st_end = state(end_ts, end_hover, "call")
                st_end.hover_by_lane["calls"] = end_hover
                elems.append(st_end)
                j += 1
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

    if thinking_records:
        thinking_lane = LaneDef("thinking", "thinking", "Thinking")
        telems: list = []
        prev_ts: float | None = None
        prev_agent_id: str | None = None

        for k, trec in enumerate(sorted(thinking_records, key=lambda r: r["start_ts"])):
            ts_start = trec["start_ts"]
            ts_think_end = trec["end_ts"] if trec.get("end_ts", 0) > 0 else t_max
            ts_llm_end   = trec.get("_llm_end_ts") or t_max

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
    # Include TransNode items nested inside ParallelGroup.calls as well.
    _LEVEL_ORDER = {"session": 0, "mas": 1, "agent": 2, "call": 3, "thinking": 4}
    all_trans: list[TransNode] = []
    for lane in lanes:
        for el in lane.sequence:
            if isinstance(el, TransNode):
                all_trans.append(el)
            elif isinstance(el, ParallelGroup):
                all_trans.extend(el.calls)
    all_trans.sort(key=lambda t: (t.start_ts, _LEVEL_ORDER.get(t.level, 9)))
    for i, t in enumerate(all_trans):
        t.seq = i + 1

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

    def _svg_diamond_marker(x: float, y: float, label: str,
                            fill: str, stroke: str,
                            title: str, content: str,
                            count_label: str | None = None) -> list[str]:
        size = 8.0
        pts = f"{x:.1f},{y - size:.1f} {x + size:.1f},{y:.1f} {x:.1f},{y + size:.1f} {x - size:.1f},{y:.1f}"
        items = [
            f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="1.6"'
            f' data-label="{_esc(title)}" data-content="{_ea(content[:1200])}" style="cursor:pointer"/>',
            f'<text x="{x:.1f}" y="{y + 3:.1f}" text-anchor="middle" font-size="8"'
            f' font-weight="bold" fill="#e0f2fe" pointer-events="none">{_esc(label)}</text>',
        ]
        if count_label:
            items.append(
                f'<text x="{x:.1f}" y="{y - 12:.1f}" text-anchor="middle" font-size="8"'
                f' font-weight="bold" fill="{stroke}" pointer-events="none">{_esc(count_label)}</text>'
            )
        return items

    def _svg_branch_marker(x: float, y: float, label: str,
                           title: str, content: str,
                           fill: str = "#1f2937",
                           stroke: str = "#f59e0b",
                           text_fill: str = "#fef3c7") -> list[str]:
        bw, bh, cut = 28.0, 16.0, 5.0
        pts = " ".join([
            f"{x - bw / 2 + cut:.1f},{y - bh / 2:.1f}",
            f"{x + bw / 2 - cut:.1f},{y - bh / 2:.1f}",
            f"{x + bw / 2:.1f},{y:.1f}",
            f"{x + bw / 2 - cut:.1f},{y + bh / 2:.1f}",
            f"{x - bw / 2 + cut:.1f},{y + bh / 2:.1f}",
            f"{x - bw / 2:.1f},{y:.1f}",
        ])
        return [
            f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"'
            f' data-label="{_esc(title)}" data-content="{_ea(content[:1200])}" style="cursor:pointer"/>',
            f'<text x="{x:.1f}" y="{y + 3:.1f}" text-anchor="middle" font-size="8"'
            f' font-weight="bold" fill="{text_fill}" pointer-events="none">{_esc(label)}</text>',
        ]

    def _svg_repeat_state_token(x: float, y: float, label: str,
                                title: str, content: str) -> list[str]:
        w, h = 24.0, 12.0
        return [
            f'<rect x="{x - w / 2:.1f}" y="{y - h / 2:.1f}" width="{w:.1f}" height="{h:.1f}"'
            f' rx="3" fill="#111827" stroke="#93c5fd" stroke-width="1.2" stroke-dasharray="3,2"'
            f' data-label="{_esc(title)}" data-content="{_ea(content[:1200])}" style="cursor:pointer"/>',
            f'<text x="{x:.1f}" y="{y + 3:.1f}" text-anchor="middle" font-size="7"'
            f' font-weight="bold" fill="#dbeafe" pointer-events="none">{_esc(label)}</text>',
        ]

    def _branch_list_label(size: int) -> str:
        return " ".join(f"B{i + 1}" for i in range(max(0, size)))

    _parallel_group_order = {
        _gid: _idx + 1
        for _idx, (_gid, _ts) in enumerate(sorted(
            {
                _el.parallel_group_id: (_el.start_ts if isinstance(_el, TransNode) else _el.ts)
                for _lane in lanes
                for _el in _lane.sequence
                if ((isinstance(_el, TransNode) and _el.parallel_group_id)
                    or (isinstance(_el, StateNode) and _el.parallel_group_id))
            }.items(),
            key=lambda kv: kv[1]
        ))
    }

    def _render_parallel_group(pg: ParallelGroup, li: int, parts: list) -> None:
        """Draw N stacked bars for a parallel-dispatch group in one lane."""
        cy_pg  = lane_cy(li)
        lt     = cy_pg - _LANE_H // 2   # top pixel of this lane
        N      = len(pg.calls)
        if N == 0:
            return
        avail_h = _LANE_H - 6           # 3 px top+bottom margins
        gap     = 3
        bar_h   = max(6, int((avail_h - gap * (N - 1)) / N))
        fork_x  = cx(pg.start_ts)
        join_x  = cx(pg.end_ts)
        x_left_base  = fork_x + _STATE_W // 2 + _ARR_GAP
        x_right_base = max(join_x - _STATE_W // 2 - _ARR_GAP,
                           x_left_base + _MIN_TRANS_W)

        # Fork/join dashed verticals
        for vx in (fork_x, join_x):
            parts.append(
                f'<line x1="{vx:.1f}" y1="{lt:.1f}"'
                f' x2="{vx:.1f}" y2="{lt + _LANE_H:.1f}"'
                f' stroke="#94a3b8" stroke-width="1.5" stroke-dasharray="4,3" opacity="0.7"/>'
            )

        for k, tn in enumerate(pg.calls):
            ty_k  = lt + 3 + k * (bar_h + gap)
            by_k  = ty_k + bar_h / 2
            tw    = x_right_base - x_left_base
            mid   = (x_left_base + x_right_base) / 2
            color = tn.color
            raw_content = (
                (tn.hover_in or "(no input)")
                + "\n\n\u2192\n\n"
                + (tn.hover_out or "(no output)")
            )
            content = _ea(raw_content[:1200])
            _bar_left = x_left_base
            _bar_right = x_right_base
            _close_left = None
            _close_right = None
            if tw >= 86:
                _bar_left = min(x_right_base - 34.0, x_left_base + 32.0)
                _close_left = x_right_base - 30.0
                _close_right = x_right_base - 2.0
                _bar_right = max(_bar_left + 14.0, _close_left - 6.0)
            parts.append(
                f'<rect x="{_bar_left:.1f}" y="{ty_k:.1f}"'
                f' width="{max(2.0, _bar_right - _bar_left):.1f}" height="{bar_h}"'
                f' rx="3" fill="{color}"'
                f' data-label="{_esc(tn.label)}"'
                f' data-content="{content}"'
                f' style="cursor:pointer"/>'
            )
            if bar_h >= 10:
                max_chars = max(2, int(max(2.0, _bar_right - _bar_left) / 7))
                parts.append(
                    f'<text x="{(_bar_left + _bar_right) / 2:.1f}" y="{by_k + 3.5:.1f}"'
                    f' text-anchor="middle" font-size="9" font-weight="bold"'
                    f' fill="#ffffff" pointer-events="none">{_esc(tn.label[:max_chars])}</text>'
                )
            if bar_h >= 14:
                bx = min(_bar_left + max(2.0, _bar_right - _bar_left) * 0.85, _bar_right - _BADGE_R - 1)
                parts += [
                    f'<circle cx="{bx:.1f}" cy="{ty_k + _BADGE_R + 1:.1f}"'
                    f' r="{_BADGE_R}" fill="{_BADGE_F}"/>',
                    f'<text x="{bx:.1f}" y="{ty_k + _BADGE_R + 5:.1f}"'
                    f' text-anchor="middle" font-size="9" font-weight="bold"'
                    f' fill="#ffffff">{tn.seq}</text>',
                ]
            # Branch marker + arrows: fork → branch → bar, then bar → join
            arr_x0 = fork_x + _STATE_W // 2
            _branch_label = f"B{k + 1}"
            _marker_x = min(x_left_base - 18.0, max(arr_x0 + 18.0, x_left_base - 22.0))
            _branch_left = _marker_x - 14.0
            _branch_right = _marker_x + 14.0
            if _branch_left - arr_x0 > 2:
                parts.append(
                    f'<line x1="{arr_x0:.1f}" y1="{by_k:.1f}"'
                    f' x2="{_branch_left:.1f}" y2="{by_k:.1f}"'
                    f' stroke="#f59e0b" stroke-width="1.6" opacity="0.95"/>'
                )
            parts.extend(_svg_branch_marker(
                _marker_x, by_k, _branch_label,
                f"{_branch_label} branch",
                f"{_branch_label} in {_branch_list_label(N)}"
            ))
            _repeat_x = min(x_right_base - 40.0, x_left_base + 14.0)
            _repeat_left = _repeat_x - 12.0
            _repeat_right = _repeat_x + 12.0
            if _repeat_left - _branch_right > 2:
                parts.append(
                    f'<line x1="{_branch_right:.1f}" y1="{by_k:.1f}"'
                    f' x2="{_repeat_left:.1f}" y2="{by_k:.1f}"'
                    f' stroke="#f59e0b" stroke-width="1.6" marker-end="url(#arr)" opacity="0.95"/>'
                )
            _repeat_token = f"S{state_num.get(pg.start_ts, '?')}↺"
            parts.extend(_svg_repeat_state_token(
                _repeat_x, by_k, _repeat_token,
                f"{_branch_label} repeated state",
                f"Repeated entry state {_repeat_token} for {_branch_label}"
            ))
            if _bar_left - _repeat_right > 2:
                parts.append(
                    f'<line x1="{_repeat_right:.1f}" y1="{by_k:.1f}"'
                    f' x2="{_bar_left:.1f}" y2="{by_k:.1f}"'
                    f' stroke="#93c5fd" stroke-width="1.4" opacity="0.9"/>'
                )
            _branch_frame_left = _branch_left - 4.0
            _branch_frame_right = (_close_right if _close_right is not None else x_right_base) + 4.0
            if _branch_frame_right - _branch_frame_left > 24:
                parts.append(
                    f'<rect x="{_branch_frame_left:.1f}" y="{ty_k - 4:.1f}"'
                    f' width="{_branch_frame_right - _branch_frame_left:.1f}" height="{bar_h + 8:.1f}"'
                    f' rx="6" fill="none" stroke="#fbbf24" stroke-width="1"'
                    f' stroke-dasharray="4,3" opacity="0.45"/>'
                )
            if _close_left is not None and _close_right is not None:
                if _close_left - _bar_right > 2:
                    parts.append(
                        f'<line x1="{_bar_right:.1f}" y1="{by_k:.1f}"'
                        f' x2="{_close_left:.1f}" y2="{by_k:.1f}"'
                        f' stroke="#fcd34d" stroke-width="1.4" opacity="0.9"/>'
                    )
                parts.extend(_svg_branch_marker(
                    (_close_left + _close_right) / 2.0, by_k, f"/{_branch_label}",
                    f"{_branch_label} end",
                    f"End of {_branch_label}",
                    "#3f2a12", "#fcd34d", "#fef3c7"
                ))
            arr_x2 = join_x - _STATE_W // 2
            _right_start = _close_right if _close_right is not None else _bar_right
            if arr_x2 - _right_start > 2:
                parts.append(
                    f'<line x1="{_right_start:.1f}" y1="{by_k:.1f}"'
                    f' x2="{arr_x2:.1f}" y2="{by_k:.1f}"'
                    f' stroke="{_ARROW_C}" stroke-width="1" marker-end="url(#arr)" opacity="0.7"/>'
                )

    def _agent_parallel_slot(lane: LaneDef, tr: TransNode) -> tuple[float, float] | None:
        """Return reconciled sequential x-span for a parallel agent bar.

        Parallel agents are displayed sequentially between the fork and join
        barriers, even though their true timestamps overlap.  The true timing is
        preserved in the tooltip and by the fork/join markers; the lane itself is
        reconciled into N sequential slots to avoid unreadable overlaps.
        """
        if lane.level != "agent" or not tr.parallel_group_id or tr.parallel_size <= 1:
            return None
        _group = [
            _el for _el in lane.sequence
            if isinstance(_el, TransNode) and _el.parallel_group_id == tr.parallel_group_id
        ]
        if len(_group) < 2:
            return None
        _gx1 = cx(min(t.start_ts for t in _group)) + _STATE_W // 2 + _ARR_GAP
        _gx2 = cx(max(t.end_ts   for t in _group)) - _STATE_W // 2 - _ARR_GAP
        _avail = max(_gx2 - _gx1, float(_MIN_TRANS_W) * len(_group))
        _gap = 10.0
        _slot_w = max(float(_MIN_TRANS_W), (_avail - _gap * (len(_group) - 1)) / len(_group))
        _x1 = _gx1 + tr.parallel_rank * (_slot_w + _gap)
        _x2 = _x1 + _slot_w
        return _x1, _x2

    # ── Phase 0: parallel-group background bands (agent lane) ─────────────────
    # Drawn before lifelines so they appear behind all other elements.
    # For each parallel dispatch group (N ≥2 agents), draw:
    #   • a tinted background rectangle spanning fork → join in the agent lane
    #   • dashed left (fork) and right (join) vertical border lines
    for li, lane in enumerate(lanes):
        if lane.level != "agent":
            continue
        cy0 = lane_cy(li)
        lt0 = cy0 - _LANE_H // 2 + 1
        _par_tns0: dict[str, list[TransNode]] = defaultdict(list)
        for _el0 in lane.sequence:
            if isinstance(_el0, TransNode) and _el0.parallel_group_id:
                _par_tns0[_el0.parallel_group_id].append(_el0)
        for _gid0, _gtns0 in _par_tns0.items():
            if len(_gtns0) < 2:
                continue
            _gx1 = cx(min(t.start_ts for t in _gtns0)) - _STATE_W // 2 - 4
            _gx2 = cx(max(t.end_ts   for t in _gtns0)) + _STATE_W // 2 + 4
            _gh0 = _LANE_H - 2
            parts.append(
                f'<rect x="{_gx1:.1f}" y="{lt0:.1f}"'
                f' width="{max(_gx2 - _gx1, 10):.1f}" height="{_gh0}"'
                f' rx="3" fill="#0c2a4a" opacity="0.6" pointer-events="none"/>'
            )
            for _vx0 in (_gx1, _gx2):
                parts.append(
                    f'<line x1="{_vx0:.1f}" y1="{lt0:.1f}"'
                    f' x2="{_vx0:.1f}" y2="{lt0 + _gh0:.1f}"'
                    f' stroke="#7dd3fc" stroke-width="1.5"'
                    f' stroke-dasharray="4,3" opacity="0.7"/>'
                )

    # ── Phase 1: lifelines + transitions (all lanes, drawn first) ───────────
    for li, lane in enumerate(lanes):
        cy  = lane_cy(li)
        seq = lane.sequence
        if not seq:
            continue

        # Lifeline
        state_xs = [
            cx(el.ts) for el in seq
            if isinstance(el, StateNode) and el.ts not in lane.connector_only_ts
        ]
        if len(state_xs) >= 2:
            parts.append(
                f'<line x1="{state_xs[0]:.1f}" y1="{cy:.1f}"'
                f' x2="{state_xs[-1]:.1f}" y2="{cy:.1f}"'
                f' stroke="{_SEP}" stroke-width="0.8" stroke-dasharray="3,4" opacity="0.4"/>'
            )

        # Transitions (instant calls deferred to Phase 4)
        for el in seq:
            if isinstance(el, ParallelGroup):
                _render_parallel_group(el, li, parts)
                continue
            if not isinstance(el, TransNode):
                continue
            if el.is_instant:
                continue

            _slot = _agent_parallel_slot(lane, el)
            if _slot is not None:
                x_left, x_right = _slot
                _has_instant_here = False
            else:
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
            ty    = cy - _TRANS_H // 2
            color = el.color

            # Transition tooltip: input → output
            raw_content = (
                (el.hover_in or "(no input)")
                + "\n\n→\n\n"
                + (el.hover_out or "(no output)")
            )
            content = _ea(raw_content[:1200])

            _prev_state = seq[max(0, seq.index(el) - 1)] if seq.index(el) > 0 else None
            _rep_label = (
                _prev_state.label_override or f"S{state_num.get(_prev_state.ts, '?')}"
                if isinstance(_prev_state, StateNode) else "S?"
            )
            _rep_token = f"{_rep_label}↺"
            _bar_left = x_left
            _bar_right = x_right
            _close_left = None
            _close_right = None
            if el.parallel_group_id and tw >= 86:
                _bar_left = min(x_right - 34.0, x_left + 32.0)
                _close_left = x_right - 30.0
                _close_right = x_right - 2.0
                _bar_right = max(_bar_left + 14.0, _close_left - 6.0)
            parts.append(
                f'<rect x="{_bar_left:.1f}" y="{ty:.1f}" width="{max(2.0, _bar_right - _bar_left):.1f}" height="{_TRANS_H}"'
                f' rx="4" fill="{color}"'
                f' data-label="{_esc(el.label)}"'
                f' data-content="{content}"'
                f' style="cursor:pointer"/>'
            )
            max_chars = max(3, int(max(2.0, _bar_right - _bar_left) / 7))
            parts.append(
                f'<text x="{(_bar_left + _bar_right) / 2:.1f}" y="{cy + 4:.1f}"'
                f' text-anchor="middle" font-size="10" font-weight="bold"'
                f' fill="#ffffff" pointer-events="none">{_esc(el.label[:max_chars])}</text>'
            )
            bx = min(_bar_left + max(2.0, _bar_right - _bar_left) * 0.82, _bar_right - _BADGE_R - 1)
            by = ty + _BADGE_R + 1
            parts += [
                f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{_BADGE_R}" fill="{_BADGE_F}"/>',
                f'<text x="{bx:.1f}" y="{by + 4:.1f}" text-anchor="middle"'
                f' font-size="9" font-weight="bold" fill="#ffffff">{el.seq}</text>',
            ]
            # Skip left arrow when an instant-call icon fills that space.
            if not _has_instant_here and not el.parallel_group_id:
                arr_x0 = cx(el.start_ts) + _STATE_W // 2
                if x_left - arr_x0 > 2:
                    parts.append(
                        f'<line x1="{arr_x0:.1f}" y1="{cy:.1f}" x2="{x_left:.1f}" y2="{cy:.1f}"'
                        f' stroke="{_ARROW_C}" stroke-width="1.5" marker-end="url(#arr)"/>'
                    )
            elif el.parallel_group_id:
                arr_x0 = cx(el.start_ts) + _STATE_W // 2
                _branch_label = f"B{el.parallel_rank + 1}"
                _group_no = _parallel_group_order.get(el.parallel_group_id, 0)
                _marker_x = min(x_left - 18.0, max(arr_x0 + 18.0, x_left - 22.0))
                _branch_left = _marker_x - 14.0
                _branch_right = _marker_x + 14.0
                if _branch_left - arr_x0 > 2:
                    parts.append(
                        f'<line x1="{arr_x0:.1f}" y1="{cy:.1f}" x2="{_branch_left:.1f}" y2="{cy:.1f}"'
                        f' stroke="#f59e0b" stroke-width="1.6" opacity="0.95"/>'
                    )
                parts.extend(_svg_branch_marker(
                    _marker_x, cy, _branch_label,
                    f"{_branch_label} branch",
                    f"{_branch_label} from fork F{_group_no} in {_branch_list_label(el.parallel_size)}"
                ))
                _repeat_x = min(x_right - 40.0, x_left + 14.0)
                _repeat_left = _repeat_x - 12.0
                _repeat_right = _repeat_x + 12.0
                if _repeat_left - _branch_right > 2:
                    parts.append(
                        f'<line x1="{_branch_right:.1f}" y1="{cy:.1f}" x2="{x_left:.1f}" y2="{cy:.1f}"'
                        f' stroke="#f59e0b" stroke-width="1.6" marker-end="url(#arr)" opacity="0.95"/>'
                    )
                parts[-1] = parts[-1].replace(f'x2="{x_left:.1f}"', f'x2="{_repeat_left:.1f}"')
                parts.extend(_svg_repeat_state_token(
                    _repeat_x, cy, _rep_token,
                    f"{_branch_label} repeated state",
                    f"Repeated entry state {_rep_token} for {_branch_label}"
                ))
                if _bar_left - _repeat_right > 2:
                    parts.append(
                        f'<line x1="{_repeat_right:.1f}" y1="{cy:.1f}" x2="{_bar_left:.1f}" y2="{cy:.1f}"'
                        f' stroke="#93c5fd" stroke-width="1.4" opacity="0.9"/>'
                    )
                _branch_frame_left = _branch_left - 4.0
                _branch_frame_right = (_close_right if _close_right is not None else x_right) + 4.0
                if _branch_frame_right - _branch_frame_left > 24:
                    parts.append(
                        f'<rect x="{_branch_frame_left:.1f}" y="{ty - 4:.1f}"'
                        f' width="{_branch_frame_right - _branch_frame_left:.1f}" height="{_TRANS_H + 8:.1f}"'
                        f' rx="6" fill="none" stroke="#fbbf24" stroke-width="1"'
                        f' stroke-dasharray="4,3" opacity="0.45"/>'
                    )
                if _close_left is not None and _close_right is not None:
                    if _close_left - _bar_right > 2:
                        parts.append(
                            f'<line x1="{_bar_right:.1f}" y1="{cy:.1f}" x2="{_close_left:.1f}" y2="{cy:.1f}"'
                            f' stroke="#fcd34d" stroke-width="1.4" opacity="0.9"/>'
                        )
                    parts.extend(_svg_branch_marker(
                        (_close_left + _close_right) / 2.0, cy, f"/{_branch_label}",
                        f"{_branch_label} end",
                        f"End of {_branch_label}",
                        "#3f2a12", "#fcd34d", "#fef3c7"
                    ))
            arr_x2 = cx(el.end_ts) - _STATE_W // 2
            _right_start = _close_right if _close_right is not None else _bar_right
            if not el.parallel_group_id and arr_x2 - _bar_right > 2:
                parts.append(
                    f'<line x1="{_bar_right:.1f}" y1="{cy:.1f}" x2="{arr_x2:.1f}" y2="{cy:.1f}"'
                    f' stroke="{_ARROW_C}" stroke-width="1.5" marker-end="url(#arr)"/>'
                )
            elif el.parallel_group_id and arr_x2 - _right_start > 2:
                parts.append(
                    f'<line x1="{_right_start:.1f}" y1="{cy:.1f}" x2="{arr_x2:.1f}" y2="{cy:.1f}"'
                    f' stroke="{_ARROW_C}" stroke-width="1.5" marker-end="url(#arr)"/>'
                )

    # ── Phase 2: vertical shared-state connectors (between lane centers) ────
    # Drawn after transitions but before state boxes so they appear behind states.
    bucket_to_lane_indices: dict[float, list[int]] = defaultdict(list)
    for li, lane in enumerate(lanes):
        seen_b: set[float] = set()
        for el in lane.sequence:
            if isinstance(el, StateNode) and el.ts not in seen_b and el.ts not in lane.connector_only_ts:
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
            if el.ts in lane.connector_only_ts:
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
            if el.is_fork and el.parallel_size >= 2:
                _group_no = _parallel_group_order.get(el.parallel_group_id, 0)
                _branches = _branch_list_label(el.parallel_size)
                _fork_x = scx + _STATE_W // 2 + _ARR_GAP + 10.0
                parts.append(
                    f'<line x1="{scx + _STATE_W // 2:.1f}" y1="{cy:.1f}"'
                    f' x2="{_fork_x - 8:.1f}" y2="{cy:.1f}"'
                    f' stroke="#38bdf8" stroke-width="1.6" opacity="0.95"/>'
                )
                parts.extend(_svg_diamond_marker(
                    _fork_x, cy, f"F{_group_no}",
                    "#082f49", "#38bdf8",
                    "Fork point",
                    f"Fork F{_group_no} after {slabel} into {_branches}",
                    _branches
                ))
            if el.is_join and el.parallel_size >= 2:
                _group_no = _parallel_group_order.get(el.parallel_group_id, 0)
                _branches = _branch_list_label(el.parallel_size)
                _join_x = scx - _STATE_W // 2 - _ARR_GAP - 10.0
                parts.append(
                    f'<line x1="{_join_x + 8:.1f}" y1="{cy:.1f}"'
                    f' x2="{scx - _STATE_W // 2:.1f}" y2="{cy:.1f}"'
                    f' stroke="#f59e0b" stroke-width="1.6" opacity="0.95"/>'
                )
                parts.extend(_svg_diamond_marker(
                    _join_x, cy, f"J{_group_no}",
                    "#3f1d0b", "#f59e0b",
                    "Join point",
                    f"Join J{_group_no} before {slabel} from {_branches}",
                    _branches
                ))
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
            if isinstance(el, StateNode) and el.ts not in seen and el.ts not in lane.connector_only_ts:
                bucket_to_lanes[el.ts].append(li)
                seen.add(el.ts)

    shared_buckets = [
        {"ts": b, "laneIndices": sorted(set(ls))}
        for b, ls in sorted(bucket_to_lanes.items())
        if len(set(ls)) >= 2
    ]

    lanes_json = []
    for lane in lanes:
        # Collect parallel-agent group spans for this lane before building seq.
        _par_tn_map: dict[str, list] = defaultdict(list)
        for _se in lane.sequence:
            if isinstance(_se, TransNode) and _se.parallel_group_id:
                _par_tn_map[_se.parallel_group_id].append(_se)
        par_spans = [
            {"startTs": min(t.start_ts for t in _tns),
             "endTs":   max(t.end_ts   for t in _tns),
             "size":    len(_tns)}
            for _gid, _tns in _par_tn_map.items()
            if len(_tns) >= 2
        ]

        seq: list[dict] = []
        for el in lane.sequence:
            if isinstance(el, StateNode):
                seq.append({
                    "type":          "state",
                    "ts":            el.ts,
                    "num":           state_num.get(el.ts, 0),
                    "labelOverride": el.label_override,
                    "hover":         el.hover,
                    "hoverByLane":   el.hover_by_lane,
                    "userEntry":     el.is_user_entry,
                    "userExit":      el.is_user_exit,
                    "laneRestart":   el.is_lane_restart,
                    "connectorOnly": el.ts in lane.connector_only_ts,
                    "interrupted":   el.is_interrupted,
                    "isError":       el.is_error,
                    "isFork":        el.is_fork,
                    "isJoin":        el.is_join,
                    "parallelGroupId": el.parallel_group_id,
                    "parallelSize":  el.parallel_size,
                })
            elif isinstance(el, TransNode):
                seq.append({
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
                    "parallelGroupId": el.parallel_group_id,
                    "parallelRank":    el.parallel_rank,
                    "parallelSize":    el.parallel_size,
                })
            elif isinstance(el, ParallelGroup):
                seq.append({
                    "type":     "parallelGroup",
                    "startTs":  el.start_ts,
                    "endTs":    el.end_ts,
                    "calls": [
                        {
                            "type":     "trans",
                            "callType": tn.call_type,
                            "label":    tn.label,
                            "startTs":  tn.start_ts,
                            "endTs":    tn.end_ts,
                            "seq":      tn.seq,
                            "color":    tn.color,
                            "hoverIn":  tn.hover_in,
                            "hoverOut": tn.hover_out,
                            "isInstant": tn.is_instant,
                            "parallel": True,
                        }
                        for tn in el.calls
                    ],
                })
        lanes_json.append({
            "laneId":       lane.lane_id,
            "level":        lane.level,
            "label":        lane.label,
            "sequence":     seq,
            "parallelSpans": par_spans,
        })

    t_min_chart = all_buckets[0]  if all_buckets else 0.0
    t_max_chart = all_buckets[-1] if all_buckets else 0.0
    return {
        "title":          title,
        "widthMode":      width_mode,
        "buckets":        all_buckets,
        "sharedBuckets":  shared_buckets,
        "lanes":          lanes_json,
        "showUserActors": show_user_actors,
        "tMin":           t_min_chart,
        "tMax":           t_max_chart,
        "showTimeAxis":   show_time_axis,
    }




_D3_TEMPLATE = Path(__file__).parent / "assets" / "multilevel.html"


def _fmt_d3_html(data: dict, hl_agents: list[str] | None = None) -> str:
    chart_json = json.dumps(data, ensure_ascii=False, default=str)
    tmpl = _D3_TEMPLATE.read_text(encoding="utf-8")
    html = tmpl.replace("{title}", _esc(data["title"])).replace("{chart_json}", chart_json)
    if hl_agents:
        hl_json = json.dumps(list(hl_agents), ensure_ascii=False)
        hl_script = (
            "\n<script>\n"
            "(function(){\n"
            f"  const _HLA=new Set({hl_json});\n"
            "  if(!_HLA.size)return;\n"
            "  function applyHL(){\n"
            "    // Lane labels are SVG text elements in the fg group (drawFg renders them)\n"
            "    document.querySelectorAll('svg#chart g#fg text').forEach(function(el){\n"
            "      var txt=el.textContent.trim();\n"
            "      if(_HLA.has(txt)){\n"
            "        el.setAttribute('fill','#d97706');\n"
            "        el.setAttribute('font-weight','bold');\n"
            "        if(txt.indexOf('\u26a0')===0)return;\n"
            "        el.textContent='\u26a0 '+txt;\n"
            "      }\n"
            "    });\n"
            "  }\n"
            "  if(document.readyState==='loading'){\n"
            "    document.addEventListener('DOMContentLoaded',applyHL);\n"
            "  } else { applyHL(); }\n"
            "})();\n"
            "</script>"
        )
        html = html.replace("</html>", hl_script + "\n</html>")
    return html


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
    highlight_agents: list[str] | None = None,
    highlight_keywords: list[str] | None = None,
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
    highlight_agents:
        List of agent names to visually flag in amber (e.g. agents with blind
        spots: ``["telemetry", "backend", "db"]``).  Lane labels matching these
        names are recolored and prefixed with a ⚠ marker on initial load.
        HTML format only; ignored for SVG.
    highlight_keywords:
        Reserved for future use.  Currently accepted but not applied to the
        SVG/HTML output.
    """
    if not isinstance(trace, list):
        trace = load_trace(trace)
    if not trace:
        return "(empty trace)"

    records = _build_call_records(trace)
    if not records:
        return "(no timed execution records found in trace)"

    state_reg, lanes = _build_dag(records, trace)
    if not lanes:
        return "(empty DAG)"

    fmt = fmt.lower()
    if fmt == "svg":
        return _render_svg(state_reg, lanes, title=title, width_mode=width_mode,
                           show_user_actors=show_user_actors)
    if fmt == "html":
        data = _build_chart_data(state_reg, lanes, title=title, width_mode=width_mode,
                                 show_user_actors=show_user_actors,
                                 show_time_axis=show_time_axis)
        return _fmt_d3_html(data, hl_agents=highlight_agents)
    raise ValueError(f"Unknown format '{fmt}'. Use: html, svg")


# Public alias — parallel-aware version exposed alongside the stable baseline.
plot_multilevel_trajectory_parallel = plot_multilevel_trajectory

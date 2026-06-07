"""OntologyContract — normalized observability streaming aligned with mas-ontology.ttl.

Namespace
---------
    prefix mas: <https://outshift-open.github.io/mas-ontology/mas#>

This module implements the normalization layer between raw observability
sources and the eval layer.  It lives in mas-lab because normalization,
evaluation, analysis, and explanation are all mas-lab concerns — the
agent-runtime boundary ends at emitting raw JSONL dicts.

Protocol
--------

    OntologyContract              ← abstract interface on BasePlugin
    ├── normalize(raw) → ObsEvent        single-event translation
    ├── subscribe(EvalContract)          register downstream consumer
    └── emit(raw)                        normalize + fan-out to consumers

Implementations
---------------
    JsonlNormalizer   — normalizes EventRecorder JSONL dicts
    OtelNormalizer    — normalizes OTel OTLP span dicts (OTLP JSON export format)

Architecture (streaming path, real-time during a run)
------------------------------------------------------

    AgentRuntime hook
          │
          ▼
    ObservabilityPlugin.recorder.emit(raw_dict)
          │
    JsonlNormalizer.on_hook(raw_dict)   ← registered as agent plugin
          │  normalize()
          ▼
    ObsEvent  ──► EvalContract.on_event()   (IoCEvalPlugin, …)
                  ──► EvalContract.on_event()   (any other registered eval)

Batch replay path (post-hoc)
-----------------------------
    EvalContract.replay_jsonl(path)
          │  JsonlNormalizer.stream(path)
          ▼
    ObsEvent sequence ──► EvalContract.on_event()

    EvalContract.replay_otel_export(path)
          │  OtelNormalizer.stream(path)
          ▼
    ObsEvent sequence ──► EvalContract.on_event()

ObsEvent field map (canonical schema)
--------------------------------------
Every event carries:         kind, agent_id, timestamp
tool_call_start/end:         + tool_name, arguments (dict), result, status
llm_call_start/end:          + model (str), messages (list), response {content, usage}
execution_start/end:         + boundary (str), status (end only)   [AgentCall/TaskCall]
mas_call_start/end:          + boundary="MASCall", status
rag_query_start/end:         + tool_name, arguments, result
memory_call_start/end:       + tool_name, arguments, result
processing_call_start/end:   + boundary="ProcessingCall", status
audit:                       + payload (dict)

Ontology alignment (mas-ontology.ttl execution classes §1b)
------------------------------------------------------------
Kind constant                  → mas: class
tool_call_start/end            → mas:ToolCall          (:toolArguments, :toolCallId)
llm_call_start/end             → mas:LLMCall           (:modelName, :promptTokenCount, :completionTokenCount)
execution_start/end            → mas:AgentCall / mas:TaskCall
mas_call_start/end             → mas:MASCall
rag_query_start/end            → mas:RAGQuery
memory_call_start/end          → mas:MemoryCall
processing_call_start/end      → mas:ProcessingCall

OTel attribute keys (both mas.* and gen_ai.* conventions accepted)
------------------------------------------------------------------
    mas.tool.name            | gen_ai.completion.0.tool_calls.0.function_name
    mas.tool.arguments       | gen_ai.completion.0.tool_calls.0.arguments
    mas.llm.model            | gen_ai.request.model / gen_ai.response.model
    mas.llm.usage            | gen_ai.usage.prompt_tokens + completion_tokens + total_tokens
    mas.agent.id             | — (agent-runtime convention only)

Future: each ObsEvent maps 1:1 to a named individual in the mas-ontology,
enabling SPARQL queries over run traces.

GraphPatch — stateless / realtime / reorder-robust normalization
----------------------------------------------------------------

Each raw event can be translated into a **GraphPatch** (ordered list of
mutation ops) without keeping any state about previous events.  The
resulting graph is *eventually consistent*: it may be transiently
incomplete (a child node arrives before its parent is known) but becomes
fully consistent within a bounded lag window T.

Necessary and sufficient conditions
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

C1  **Identity** — every structural event carries a ``call_id`` (or
    equivalent field) that is STABLE and SHARED between the ``*_start``
    and ``*_end`` events of the same logical call.  This is what makes
    ``SetAttr`` (case c) target the correct node without any state.
    – JSONL satisfies C1 via ObservabilityPlugin's UUID stack.
    – OTel satisfies C1 via ``span_id`` (one span = one object, so start
      and end share the same ``span_id`` trivially).

C2  **Parenthood** — every event optionally carries a ``parent_call_id``
    referencing the ``call_id`` of the logically enclosing call.
    Guarantees that ``AddEdge`` (cases d / e) can be emitted stateless.
    – JSONL: ``parent_call_id`` from ObservabilityPlugin stack.
    – OTel: ``parent_span_id`` — semantically identical.

C3  **Bounded lag** — for any two events linked by a relationship, both
    arrive within T seconds of each other in the stream.  Eventual
    consistency is a property of the **KG substrate**, not of the
    normalizer: a ``SetAttr`` that arrives before the node exists is
    absorbed by the KG via upsert/MERGE semantics; an ``AddEdge`` whose
    endpoint nodes do not yet exist is similarly deferred at the storage
    layer.  ``normalize_as_patch`` emits ops blindly — it never buffers.
    ``PatchBuffer`` is an *optional KG-side utility* for substrates that
    cannot create edges to non-existent nodes (e.g. strict graph DBs);
    it does NOT belong in the normalization pipeline.

Additional conditions for other ontology relationships (beyond parent edge)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

C4  **Delegation edges** (``mas:routes`` / routing events) — the event
    must carry ``source_agent_id`` + ``target_agent_id``, and the
    source's active ``execution_start`` must have been seen within T.
    Same C3 lag guarantee is sufficient.

C5  **Content-based merging** (State nodes deduped by ``content_hash``
    across different agents / calls) — NOT achievable in a single
    stateless pass: seeing all events before dedup is required.  A
    separate post-pass or approximate streaming dedup (Bloom filter) is
    needed.  This is a known limitation of the C1-C3 model.

OTel vs JSONL structural difference
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
OTel spans encode start+end in ONE dict → ``normalize_as_patch(span)``
produces all ops (AddNode + SetAttr + AddEdge) in one call.
JSONL emits TWO dicts (start / end) → AddNode on start, SetAttr on end.
Conditions C1-C3 are identical; only the arity of ops per call differs.
"""
from __future__ import annotations

import hashlib
import json
import time
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, Union

from mas.runtime.contracts.base import BasePlugin


# ---------------------------------------------------------------------------
# Canonical kind constants
# ---------------------------------------------------------------------------

class Kind:
    """Single source of truth for ObsEvent kind string literals.

    Each constant pair corresponds to an execution class in mas-ontology.ttl
    (https://outshift-open.github.io/mas-ontology/mas#).
    """
    # mas:ToolCall
    TOOL_CALL_START        = "tool_call_start"
    TOOL_CALL_END          = "tool_call_end"
    # mas:LLMCall
    LLM_CALL_START         = "llm_call_start"
    LLM_CALL_END           = "llm_call_end"
    # mas:AgentCall / mas:TaskCall  (generic agent/task boundary)
    EXEC_START             = "execution_start"
    EXEC_END               = "execution_end"
    # mas:MASCall
    MAS_CALL_START         = "mas_call_start"
    MAS_CALL_END           = "mas_call_end"
    # mas:RAGQuery
    RAG_QUERY_START        = "rag_query_start"
    RAG_QUERY_END          = "rag_query_end"
    # mas:MemoryCall
    MEMORY_CALL_START      = "memory_call_start"
    MEMORY_CALL_END        = "memory_call_end"
    # mas:ProcessingCall
    PROCESSING_CALL_START  = "processing_call_start"
    PROCESSING_CALL_END    = "processing_call_end"
    # mas:Transition  (workflow state transitions)
    WORKFLOW_TRANSITION_START = "workflow_transition_start"
    WORKFLOW_TRANSITION_END   = "workflow_transition_end"
    # mas:ContextAssembled — prompt segment map (JSONL only; OTel sees plain text)
    CONTEXT_ASSEMBLED      = "context_assembled"
    # Governance layer (mas:GovernanceEvent and subclasses)
    GOVERNANCE_EVENT        = "governance_event"
    GOVERNANCE_CHECKED      = "governance_checked"
    GOVERNANCE_DENIED       = "governance_denied"
    POLICY_DENIAL           = "policy_denial"
    POLICY_ALLOW            = "policy_allow"
    HITL_GATE               = "hitl_gate"
    HITL_RESPONSE           = "hitl_response"
    HITL_TIMEOUT            = "hitl_timeout"
    BUDGET_EVENT            = "budget_event"
    CONTROL_INTERVENTION    = "control_intervention"
    TRANSFORMATION_EVENT    = "transformation_event"
    # Circuit Breaker lifecycle
    CIRCUIT_OPEN            = "circuit_opened"
    CIRCUIT_HALF_OPEN       = "circuit_half_open"
    CIRCUIT_CLOSED          = "circuit_closed"
    CIRCUIT_SKIP            = "circuit_skip"
    CIRCUIT_PROBE_FAILED    = "circuit_probe_failed"
    TOOL_BLACKLISTED        = "tool_blacklisted"
    # Structural
    PARALLEL_GROUP          = "parallel_group"
    # meta
    AUDIT                  = "audit"
    UNKNOWN                = "unknown"


# ---------------------------------------------------------------------------
# ObsEvent constructor
# ---------------------------------------------------------------------------

def obs_event(
    kind: str,
    agent_id: str,
    timestamp: Optional[float] = None,
    **extra: Any,
) -> Dict[str, Any]:
    """Construct a canonical ObsEvent dict.

    ObsEvent is intentionally a plain dict (not a dataclass).  Downstream
    consumers (EvalContract.on_event) receive dicts and avoid an import
    dependency on this module.  Use the ``Kind`` constants for ``kind``.
    """
    e: Dict[str, Any] = {
        "kind":      kind,
        "agent_id":  agent_id,
        "timestamp": timestamp if timestamp is not None else time.time(),
    }
    e.update(extra)
    return e


# Private alias (backward compat with obs_event._obs_event usage)
_obs_event = obs_event


# ---------------------------------------------------------------------------
# GraphPatch — per-event graph mutation ops (stateless, realtime)
# ---------------------------------------------------------------------------

# kind_base (kind with _start/_end stripped) → ontology node type.
# None = suppressed (annotation / meta event, no call-tree node).
_KIND_TO_PATCH_CLASS: Dict[str, Optional[str]] = {
    "tool_call":             "ToolCall",
    "llm_call":              "LLMCall",
    "execution":             "AgentCall",      # refined to TaskCall by boundary field
    "mas_call":              "MASCall",
    "rag_query":             "RAGQuery",
    "memory_call":           "MemoryCall",
    "memory_store":          "MemoryCall",
    "memory_retrieve":       "MemoryCall",
    "processing_call":       "ProcessingCall",
    "skill_execution":       "ProcessingCall",
    "workflow_transition":   "Transition",
    # annotation / meta — not call-tree nodes
    "context_assembled":     None,
    "routing":               None,
    "audit":                 None,
}

# Governance point-event kinds → ontology node type.
# These are not start/end pairs — they produce a single node.
_GOVERNANCE_KIND_TO_NODE: Dict[str, str] = {
    "governance_denied":    "PolicyDenial",
    "policy_denial":        "PolicyDenial",
    "policy_allow":         "PolicyAllow",
    "governance_event":     "GovernanceEvent",
    "governance_checked":   "GovernanceEvent",
    "hitl_gate":            "HITLGate",
    "hitl_response":        "HITLGate",
    "hitl_timeout":         "HITLGate",
    "budget_event":         "BudgetEvent",
    "control_intervention": "ControlIntervention",
    "transformation_event": "TransformationEvent",
    # Circuit Breaker
    "circuit_opened":       "ControlIntervention",
    "circuit_half_open":    "ControlIntervention",
    "circuit_closed":       "GovernanceEvent",
    "circuit_skip":         "ControlIntervention",
    "circuit_probe_failed": "ControlIntervention",
    "tool_blacklisted":     "ControlIntervention",
}

# node_type → relationship label used for the parent edge
_PARENT_REL: Dict[str, str] = {
    "ToolCall":              "calls",
    "LLMCall":               "invokes",
    "AgentCall":             "spawns",
    "TaskCall":              "spawns",
    "MASCall":               "delegates",
    "RAGQuery":              "queries",
    "MemoryCall":            "accesses",
    "ProcessingCall":        "processes",
    "Transition":            "transits",
    # Governance events reference the governed call
    "GovernanceEvent":       "governs",
    "PolicyDenial":          "governs",
    "PolicyAllow":           "governs",
    "HITLGate":              "governs",
    "BudgetEvent":           "governs",
    "ControlIntervention":   "governs",
    "TransformationEvent":   "governs",
}


def _synthetic_gov_id(raw: Dict[str, Any]) -> str:
    """Generate a deterministic synthetic call_id for governance point events.

    Used when a governance event has no ``call_id`` (emitted directly by
    contracts, not via the observability plugin helper).
    """
    key = ":".join([
        raw.get("kind", ""),
        raw.get("hook", ""),
        raw.get("contract_id", "") or raw.get("policy_id", ""),
        str(raw.get("timestamp", "")),
    ])
    return "gov-" + hashlib.sha1(key.encode()).hexdigest()[:12]


@dataclass
class AddNode:
    """Case (b) — create a new graph node."""
    node_id:   str
    node_type: str          # ontology local class name: "ToolCall", "LLMCall", …
    attrs:     Dict[str, Any]


@dataclass
class SetAttr:
    """Case (c) — add / update attributes on an existing node."""
    node_id: str
    key:     str
    value:   Any


@dataclass
class AddEdge:
    """Case (d) — add a directed edge between two nodes."""
    src_id: str
    dst_id: str
    rel:    str             # ontology property local name: "calls", "spawns", …
    attrs:  Dict[str, Any] = field(default_factory=dict)


# Union type for all patch operations
PatchOp = Union[AddNode, SetAttr, AddEdge]


@dataclass
class GraphPatch:
    """Ordered list of graph mutation ops produced from a single raw event.

    Empty ops list corresponds to case (a) — noop.
    A combination (e.g. AddNode + AddEdge) corresponds to case (e).
    """
    ops: List[PatchOp] = field(default_factory=list)

    @classmethod
    def noop(cls) -> "GraphPatch":
        """Case (a) — event contributes nothing to the graph."""
        return cls(ops=[])


# ---------------------------------------------------------------------------
# OntologyContract — abstract plugin interface
# ---------------------------------------------------------------------------

class OntologyContract(BasePlugin):
    """Abstract base for ontology-aligned normalization plugins.

    Namespace: https://outshift-open.github.io/mas-ontology/mas#

    An OntologyContract implementation:
    1. Normalizes raw observability events from a specific source format
       into the canonical ObsEvent schema aligned with mas-ontology.ttl.
    2. Can be registered as an agent plugin to receive raw events via hooks
       (real-time path).
    3. Can stream a batch source file for post-hoc replay.

    Consumers register via ``subscribe(eval_contract)`` and receive
    ``on_event(obs_event)`` calls for every normalized event.
    """

    #: mas-ontology namespace URI (for future RDF serialisation)
    NAMESPACE = "https://outshift-open.github.io/mas-ontology/mas#"
    PREFIX    = "mas"

    def __init__(self) -> None:
        super().__init__()
        self._consumers: List[Callable[[Dict[str, Any]], None]] = []

    # -- Abstract interface -----------------------------------------------

    @abstractmethod
    def normalize(self, raw: Any) -> Optional[Dict[str, Any]]:
        """Translate one raw source event into an ObsEvent dict.

        Returns None if the raw event should be silently dropped (e.g. spans
        that don't carry MAS-O attributes).
        """

    @abstractmethod
    def stream(self, source: Any) -> Iterable[Dict[str, Any]]:
        """Yield ObsEvents from a batch source (file path, URL, etc.)."""

    # -- Fan-out machinery ------------------------------------------------

    def subscribe(self, consumer: "Any") -> None:
        """Register an EvalContract (or any callable) as a downstream consumer.

        The consumer must expose an ``on_event(event_dict)`` method.
        """
        fn = getattr(consumer, "on_event", None) or consumer
        if callable(fn) and fn not in self._consumers:
            self._consumers.append(fn)

    def emit(self, raw: Any) -> None:
        """Normalize ``raw`` and push the result to all subscribers."""
        event = self.normalize(raw)
        if event is not None:
            for consumer in self._consumers:
                try:
                    consumer(event)
                except Exception:
                    pass  # consumer errors must not break the emitter

    def replay(self, source: Any) -> None:
        """Stream ``source`` through normalize() and push to all subscribers."""
        for event in self.stream(source):
            for consumer in self._consumers:
                try:
                    consumer(event)
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# JsonlNormalizer — EventRecorder JSONL → ObsEvent
# ---------------------------------------------------------------------------

class JsonlNormalizer(OntologyContract):
    """OntologyContract plugin for EventRecorder JSONL output.

    Real-time path:  register on an agent; ``emit()`` is called by the agent's
                     recording machinery (or by ObservabilityPlugin post-hook).
    Batch path:      ``stream(path)`` reads a JSONL file line by line and
                     yields ObsEvents; used by EvalContract.replay_jsonl().
    """

    def normalize(self, raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Translate one EventRecorder dict → ObsEvent."""
        kind     = raw.get("kind") or raw.get("type") or Kind.UNKNOWN
        agent_id = raw.get("agent_id", "unknown")
        ts       = raw.get("timestamp", time.time())

        if kind in (
            Kind.TOOL_CALL_START, Kind.TOOL_CALL_END,
            Kind.LLM_CALL_START,  Kind.LLM_CALL_END,
            Kind.EXEC_START,      Kind.EXEC_END,
        ):
            out = dict(raw)
            out["kind"] = kind          # normalise kind/type alias
            return out

        if kind == "audit":
            payload  = raw.get("payload", {})
            agent_id = payload.get("agent_id", agent_id)
            return obs_event(Kind.AUDIT, agent_id, ts, payload=payload)

        # Pass through unknown kinds with a normalized envelope
        return obs_event(
            kind, agent_id, ts,
            **{k: v for k, v in raw.items() if k not in ("kind", "agent_id", "timestamp")},
        )

    def stream(self, source: Any) -> Iterable[Dict[str, Any]]:
        """Yield ObsEvents from a JSONL file path."""
        from pathlib import Path
        text = Path(source).read_text(encoding="utf-8", errors="replace")
        # Handle both real newlines and the escaped \\n from older recorders
        sep = "\n" if text.count("\n") > 1 else r"\n"
        for line in text.split(sep):
            line = line.strip()
            if not line:
                continue
            try:
                event = self.normalize(json.loads(line))
                if event is not None:
                    yield event
            except Exception:
                pass

    # -- Plugin hooks (real-time path): forward recorder events ----------

    def on_post_execution(self, data=None, **ctx):
        self.emit({"kind": Kind.EXEC_END,   "agent_id": ctx.get("agent_id", "unknown"), **ctx})

    def on_pre_execution(self, data=None, **ctx):
        self.emit({"kind": Kind.EXEC_START, "agent_id": ctx.get("agent_id", "unknown"), **ctx})

    def on_post_context_assembly(self, data=None, **ctx):
        """Emit LLM call start after context assembly (before model inference).
        
        This replaces the old on_pre_llm_call hook. The context is fully
        assembled at this point, so we have all messages and metadata ready.
        """
        self.emit({"kind": Kind.LLM_CALL_START, **(data or {}), **ctx})

    def on_post_llm_call(self, data=None, **ctx):
        self.emit({"kind": Kind.LLM_CALL_END,   **(data or {}), **ctx})

    def on_pre_tool_call(self, data=None, **ctx):
        self.emit({"kind": Kind.TOOL_CALL_START, **(data or {}), **ctx})

    def on_post_tool_call(self, data=None, **ctx):
        self.emit({"kind": Kind.TOOL_CALL_END,   **(data or {}), **ctx})

    # -- Stateless patch API (C1/C2 conditions required) ------------------

    def normalize_as_patch(self, raw: Dict[str, Any]) -> GraphPatch:
        """Translate one raw JSONL event into a GraphPatch (stateless, realtime).

        Implements the five cases (see module docstring, GraphPatch section):
          (a) noop        — unknown / suppressed / no call_id
          (b) AddNode     — *_start event: creates a new graph node
          (c) SetAttr(s)  — *_end event: enriches the existing node
          (d) AddEdge     — any event with parent_call_id: tree edge
          (e) b + d       — *_start with parent → AddNode + AddEdge combined

        Requires C1 (stable call_id shared by start+end) and C2 (optional
        parent_call_id).  For reorder robustness, pair with PatchBuffer (C3).
        """
        kind      = raw.get("kind") or raw.get("type", "")
        call_id   = raw.get("call_id")
        parent_id = raw.get("parent_call_id")
        agent_id  = raw.get("agent_id", "unknown")
        ts        = raw.get("timestamp")

        if not call_id:
            return GraphPatch.noop()  # (a) — no identity

        ops: List[PatchOp] = []

        if kind.endswith("_start"):
            # Case (b) or (e)
            kind_base = kind[: -len("_start")]
            node_type = _KIND_TO_PATCH_CLASS.get(kind_base)
            if node_type is None:
                return GraphPatch.noop()  # (a) suppressed
            # Refine AgentCall by boundary field
            if node_type == "AgentCall" and raw.get("boundary") == "TaskCall":
                node_type = "TaskCall"

            attrs: Dict[str, Any] = {"agent_id": agent_id, "ts_start": ts}
            if node_type == "ToolCall":
                attrs["tool_name"] = raw.get("tool_name")
                attrs["arguments"] = raw.get("arguments") or raw.get("tool_arguments")
            elif node_type == "LLMCall":
                attrs["model"]    = raw.get("model")
                attrs["messages"] = raw.get("messages")
            elif node_type in ("AgentCall", "TaskCall", "MASCall"):
                attrs["input"]    = raw.get("input")
                attrs["boundary"] = raw.get("boundary", node_type)
            elif node_type == "ProcessingCall":
                attrs["processing_name"] = raw.get("processing_name")
                attrs["processing_type"] = raw.get("processing_type")
            elif node_type in ("RAGQuery", "MemoryCall"):
                attrs["tool_name"] = raw.get("tool_name")
                attrs["arguments"] = raw.get("arguments")

            ops.append(AddNode(call_id, node_type, attrs))         # (b)
            if parent_id:
                rel = _PARENT_REL.get(node_type, "calls")
                ops.append(AddEdge(parent_id, call_id, rel))       # (d) → (e)

        elif kind.endswith("_end"):
            # Case (c)
            kind_base = kind[: -len("_end")]
            node_type = _KIND_TO_PATCH_CLASS.get(kind_base)
            if node_type is None:
                return GraphPatch.noop()  # (a) suppressed

            ops.append(SetAttr(call_id, "ts_end",  ts))
            ops.append(SetAttr(call_id, "status",  raw.get("status")))
            if node_type == "ToolCall":
                ops.append(SetAttr(call_id, "result", raw.get("result")))
            elif node_type == "LLMCall":
                ops.append(SetAttr(call_id, "response", raw.get("response")))
                ops.append(SetAttr(call_id, "usage",    raw.get("usage")))
            elif node_type in ("AgentCall", "TaskCall", "MASCall"):
                ops.append(SetAttr(call_id, "output", raw.get("output")))
                # Carry failure fields when status != success
                if raw.get("failure_reason"):
                    ops.append(SetAttr(call_id, "failure_reason",   raw["failure_reason"]))
                if raw.get("failure_category"):
                    ops.append(SetAttr(call_id, "failure_category", raw["failure_category"]))
            elif node_type == "ProcessingCall":
                ops.append(SetAttr(call_id, "latency_ms", raw.get("latency_ms")))
            elif node_type in ("RAGQuery", "MemoryCall"):
                ops.append(SetAttr(call_id, "result", raw.get("result")))

        elif kind in _GOVERNANCE_KIND_TO_NODE:
            # Point-event governance nodes (no _start/_end suffix)
            node_type = _GOVERNANCE_KIND_TO_NODE[kind]
            # Use provided call_id or synthesize one deterministically
            gov_id = call_id or _synthetic_gov_id(raw)
            attrs: Dict[str, Any] = {
                "agent_id":      agent_id,
                "ts":            ts,
                "decision_type": raw.get("decision_type") or raw.get("kind", kind),
                "policy_id":     raw.get("policy_id") or raw.get("contract_id"),
                "reason":        raw.get("reason"),
                "hook":          raw.get("hook"),
            }
            ops.append(AddNode(gov_id, node_type, attrs))
            # Link to the governed call when parent_call_id or denied_call_id is known
            governed_id = parent_id or raw.get("denied_call_id")
            if governed_id:
                ops.append(AddEdge(governed_id, gov_id, "governs"))

        else:
            return GraphPatch.noop()  # (a) annotation / meta

        return GraphPatch(ops=ops)


# ---------------------------------------------------------------------------
# OtelNormalizer — OTel OTLP span dict → ObsEvent pair
# ---------------------------------------------------------------------------

# OTel span name (= mas-ontology class name, §1b) → (start_kind, end_kind)
_BOUNDARY_KINDS: Dict[str, tuple[str, str]] = {
    # Core execution classes
    "ToolCall":        (Kind.TOOL_CALL_START,        Kind.TOOL_CALL_END),
    "LLMCall":         (Kind.LLM_CALL_START,         Kind.LLM_CALL_END),
    "AgentCall":       (Kind.EXEC_START,              Kind.EXEC_END),
    "TaskCall":        (Kind.EXEC_START,              Kind.EXEC_END),
    "MASCall":         (Kind.MAS_CALL_START,          Kind.MAS_CALL_END),
    # Extended execution classes (mas-ontology §1b)
    "RAGQuery":        (Kind.RAG_QUERY_START,         Kind.RAG_QUERY_END),
    "MemoryCall":      (Kind.MEMORY_CALL_START,       Kind.MEMORY_CALL_END),
    "ProcessingCall":  (Kind.PROCESSING_CALL_START,   Kind.PROCESSING_CALL_END),
}


class OtelNormalizer(OntologyContract):
    """OntologyContract plugin for OTel OTLP traces (mas-ontology aligned).

    An OTel span encodes both start and end in one object, so ``normalize``
    returns a *start* event and ``stream`` yields [start, end] pairs.

    OTLP JSON span format expected::

        {
          "name": "ToolCall",
          "startTimeUnixNano": "1740000001000000000",
          "endTimeUnixNano":   "1740000001500000000",
          "attributes": [
            {"key": "mas.boundary",       "value": {"stringValue": "ToolCall"}},
            {"key": "mas.agent.id",       "value": {"stringValue": "telemetry"}},
            {"key": "mas.tool.name",      "value": {"stringValue": "get_metrics"}},
            {"key": "mas.tool.arguments", "value": {"stringValue": "{\"service_name\": \"payment-service\"}"}},
            {"key": "mas.tool.result",    "value": {"stringValue": "..."}}
          ]
        }
    """

    def normalize(self, span: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Translate one OTLP span → the *start* ObsEvent.

        For the full [start, end] pair use ``normalize_span()``.
        Returns None for spans with no recognized MAS-O boundary.
        """
        pair = self.normalize_span(span)
        return pair[0] if pair else None

    def normalize_span(self, span: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        """Translate one OTLP span → [start_event, end_event] or None."""
        attrs     = _extract_otel_attrs(span)
        boundary  = attrs.get("mas.boundary") or span.get("name", "")
        kinds     = _BOUNDARY_KINDS.get(boundary)
        if not kinds:
            return None

        start_kind, end_kind = kinds
        agent_id = attrs.get("mas.agent.id", attrs.get("mas.agent.spec.id", "unknown"))
        ts_start = _nanos_to_s(span.get("startTimeUnixNano", 0))
        ts_end   = _nanos_to_s(span.get("endTimeUnixNano",   0))
        status   = attrs.get("mas.status", "unknown")

        start_extra: Dict[str, Any] = {}
        end_extra:   Dict[str, Any] = {}

        if boundary == "ToolCall":
            # mas.tool.* (agent-runtime) | gen_ai.* (OTel semantic conventions)
            name   = (attrs.get("mas.tool.name")
                      or attrs.get("gen_ai.completion.0.tool_calls.0.function_name", ""))
            args   = _safe_json(
                attrs.get("mas.tool.arguments")
                or attrs.get("gen_ai.completion.0.tool_calls.0.arguments", "{}"), {})
            result = _safe_json(attrs.get("mas.tool.result", "{}"), {})
            start_extra.update(tool_name=name, arguments=args)
            end_extra.update(tool_name=name, result=result, status=status)

        elif boundary in ("RAGQuery", "MemoryCall"):
            # Treated as tool-like calls: name + arguments + result
            name   = attrs.get("mas.tool.name", boundary)
            args   = _safe_json(attrs.get("mas.tool.arguments", "{}"), {})
            result = _safe_json(attrs.get("mas.tool.result", "{}"), {})
            start_extra.update(tool_name=name, arguments=args)
            end_extra.update(tool_name=name, result=result, status=status)

        elif boundary == "LLMCall":
            # mas.llm.* (agent-runtime) | gen_ai.* (OTel: :modelName, :promptTokenCount, etc.)
            model   = (attrs.get("mas.llm.model")
                       or attrs.get("gen_ai.request.model")
                       or attrs.get("gen_ai.response.model", ""))
            content = (attrs.get("mas.llm.content")
                       or attrs.get("gen_ai.completion.0.message.content", ""))
            usage_s = attrs.get("mas.llm.usage", "")
            usage   = (_safe_json(usage_s, {}) if usage_s else {
                "prompt_tokens":     _safe_int(attrs.get("gen_ai.usage.prompt_tokens")),
                "completion_tokens": _safe_int(attrs.get("gen_ai.usage.completion_tokens")),
                "total_tokens":      _safe_int(attrs.get("gen_ai.usage.total_tokens")),
            })
            start_extra.update(model=model)
            end_extra.update(model=model, response={"content": content, "usage": usage})

        else:  # AgentCall, TaskCall, MASCall, ProcessingCall
            start_extra.update(boundary=boundary)
            end_extra.update(boundary=boundary, status=status)

        return [
            obs_event(start_kind, agent_id, ts_start, **start_extra),
            obs_event(end_kind,   agent_id, ts_end,   **end_extra),
        ]

    def stream(self, source: Any) -> Iterable[Dict[str, Any]]:
        """Yield ObsEvents from an OTLP JSON trace export file.

        Accepts both a full resourceSpans envelope and a bare list of spans.
        Events are yielded in chronological order.
        """
        from pathlib import Path
        raw = json.loads(Path(source).read_text(encoding="utf-8"))
        events: List[Dict[str, Any]] = []
        spans = _collect_spans(raw)
        for span in spans:
            pair = self.normalize_span(span)
            if pair:
                events.extend(pair)
        events.sort(key=lambda e: e.get("timestamp", 0))
        yield from events


# ---------------------------------------------------------------------------
# PatchBuffer — bounded-lag buffer for eventually-consistent graph delivery
# ---------------------------------------------------------------------------

class PatchBuffer:
    """Optional KG-side utility for substrates that cannot create an edge
    to a non-existent node (strict graph DBs without MERGE semantics).

    NOT part of the normalization pipeline.  ``JsonlNormalizer.normalize_as_patch``
    is purely stateless and never uses this class.  Eventual consistency
    is normally the responsibility of the KG substrate (upsert/MERGE).

    Use this only when your storage layer requires both endpoint nodes to
    already exist before an edge can be inserted:

        normalizer = JsonlNormalizer()
        buf        = PatchBuffer(lag_s=5.0)
        for raw in event_stream:
            # normalize_as_patch is stateless; PatchBuffer is a KG-side concern
            ready = buf.ingest(normalizer.normalize_as_patch(raw))
            strict_graph_db.apply(ready)
        # End of stream: drain any remaining buffered edges
        strict_graph_db.apply(buf.flush_expired(force=True))
    """

    def __init__(self, lag_s: float = 5.0) -> None:
        self._lag_s       = lag_s
        self._seen_nodes: set = set()                          # set[str]
        self._pending: List[Tuple[AddEdge, float]] = []        # (edge, received_at)

    # -- Public API -------------------------------------------------------

    def ingest(
        self,
        patch: GraphPatch,
        now: Optional[float] = None,
    ) -> GraphPatch:
        """Process one GraphPatch through the lag buffer.

        Returns a new GraphPatch with only the immediately-deliverable ops.
        ``AddEdge`` ops whose src or dst node is not yet known are queued;
        all other ops are passed through immediately.
        """
        now = now if now is not None else time.time()
        ready: List[PatchOp] = []

        # 1. Register new nodes from this patch — may unblock pending edges.
        for op in patch.ops:
            if isinstance(op, AddNode):
                self._seen_nodes.add(op.node_id)

        # 2. Flush pending edges that are now resolvable or have expired.
        still_pending: List[Tuple[AddEdge, float]] = []
        for edge, received_at in self._pending:
            if self._both_known(edge) or (now - received_at) >= self._lag_s:
                ready.append(edge)
            else:
                still_pending.append((edge, received_at))
        self._pending = still_pending

        # 3. Route incoming ops: edges may be deferred, everything else is ready.
        for op in patch.ops:
            if isinstance(op, AddEdge):
                if self._both_known(op):
                    ready.append(op)
                else:
                    self._pending.append((op, now))
            else:
                ready.append(op)

        return GraphPatch(ops=ready)

    def flush_expired(
        self,
        now: Optional[float] = None,
        force: bool = False,
    ) -> GraphPatch:
        """Return and remove all buffered edges whose lag has expired.

        Pass ``force=True`` at end-of-stream to drain everything.
        Call periodically (e.g. every second) during long-running streams.
        """
        now = now if now is not None else time.time()
        ready: List[PatchOp] = []
        still: List[Tuple[AddEdge, float]] = []
        for edge, received_at in self._pending:
            if force or (now - received_at) >= self._lag_s:
                ready.append(edge)
            else:
                still.append((edge, received_at))
        self._pending = still
        return GraphPatch(ops=ready)

    @property
    def pending_count(self) -> int:
        """Number of AddEdge ops currently buffered."""
        return len(self._pending)

    # -- Internal ---------------------------------------------------------

    def _both_known(self, edge: AddEdge) -> bool:
        return edge.src_id in self._seen_nodes and edge.dst_id in self._seen_nodes


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _extract_otel_attrs(span: Dict[str, Any]) -> Dict[str, str]:
    """Flatten OTel attribute list → plain {key: stringified_value} dict."""
    attrs: Dict[str, str] = {}
    for item in span.get("attributes", []):
        key = item.get("key", "")
        val = item.get("value", {})
        for vtype in ("stringValue", "intValue", "doubleValue", "boolValue"):
            if vtype in val:
                attrs[key] = str(val[vtype])
                break
    return attrs


def _collect_spans(raw: Any) -> List[Dict[str, Any]]:
    """Extract span list from any OTLP JSON shape."""
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        if "resourceSpans" in raw:
            out: List[Dict[str, Any]] = []
            for rs in raw["resourceSpans"]:
                for ss in rs.get("scopeSpans", []):
                    out.extend(ss.get("spans", []))
            return out
        if "spans" in raw:
            return raw["spans"]
    return []


def _nanos_to_s(nanos: Any) -> float:
    try:
        return int(nanos) / 1_000_000_000
    except (TypeError, ValueError):
        return 0.0


def _safe_json(s: str, default: Any) -> Any:
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return default


def _safe_int(v: Any) -> int:
    """Convert an OTel attribute value (string or number) to int, 0 on failure."""
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0

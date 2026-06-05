"""
Observability Plugin — Event Recording via Hooks.

Architecture
------------
Telemetry is built ON HOOKS, not hard-coded.  The EventRecorder is injected as
a constructor argument; it is never passed throughout the codebase.

    recorder = EventRecorder(output_path)
    obs_plugin = ObservabilityPlugin(recorder)
    agent.registry.register_plugin(obs_plugin, priority=9000)  # last — logs final payload

All operations are observable by implementing hook methods; this plugin can be
disabled or swapped without changing any agent code.

ProcessingCall telemetry — per-source actor spans
----------------------------------------------------
Every LLM call emits one ``processing_call_start``/``processing_call_end``
pair **per contributing plugin** (actor), plus optional context-manager spans
for eviction/paging.  **Plugin developers do not need to emit these events.**

The classification is derived automatically from the ``actor`` field in
each ``ContextPart``'s provenance, grouped by the ``ObservabilityPlugin``
in its ``on_post_context_assembly`` hook:

    DefaultContextPlugin    → processing_type="system_prompt"
    ContextFacet            → processing_type="skill_catalog"
    MemoryContextPlugin     → processing_type="memory"
    (MaxTokenStrategy)      → processing_type="context_compression"
    (SummarizingConversation) → processing_type="context_paging"

For a plugin to appear as its own processing node in the trajectory, it
only needs to set the ``actor`` field on its ``ContextProvenance``.

See ``docs/CONTEXT_SEGMENTATION.md`` §ProcessingCall Telemetry for the full
table and event schema.

This plugin also treats ``pre_context_assembly`` / ``post_context_assembly``
as the canonical chokepoint for prompt-context insertion. The full structured
segment map is emitted separately from the flat prompt so interpretability can
distinguish semantic role, insertion mechanism, and trigger path.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from mas.runtime.contracts.base import BasePlugin
from mas.runtime.contracts.observability_contract import ObservabilityPluginBase

logger = logging.getLogger(__name__)


class NativeObservabilityPlugin(ObservabilityPluginBase, BasePlugin):
    """
    Observability plugin that records all agent operations via hooks.
    
    This is the CORRECT architecture for telemetry:
    - NOT passed as hard-coded recorder parameter
    - NOT called directly with recorder.emit()
    - YES implemented as plugin on standard hooks
    - YES swappable/composable/disablable

    Priority 9000 — must run LAST in every hook chain.
    ``on_pre_llm_call`` logs the messages that will actually be sent to the
    LLM; if it ran before transformation plugins (fault injectors, DP
    overlays, prompt augmenters) those mutations would be invisible in the
    trace.  By running last, ``llm_call_start`` always reflects the final
    prompt state, making injected faults (C1/C3/C4/C6/C7) observable.
    Same guarantee applies to ``on_post_tool_call`` (C2 field renames) and
    ``on_post_llm_call`` (C5 field dropout).
    """

    # Must be greater than any transformation plugin priority (default=100).
    priority: int = 9000
    
    def __init__(self, recorder: Any = None, feed_path: Optional[str] = None):
        """
        Initialize observability plugin.

        Args:
            recorder: EventRecorder instance (writes to events.jsonl).
            feed_path: Optional path to UI feed file for real-time streaming.
                Resolved from MAS_LOG_FEED / UI_FEED_PATH env vars when absent.
        """
        self.recorder = recorder
        resolved = feed_path or os.getenv("MAS_LOG_FEED") or os.getenv("UI_FEED_PATH")
        if resolved:
            self._feed_path: Optional[Path] = Path(resolved).expanduser()
            self._feed_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            self._feed_path = None
        self.recorder = recorder
        # (op_kind, start_time, call_id) — call_id is None for ops not in the plot
        self._operation_stack: list[tuple] = []
        # Ordered stack of currently-open call_ids — used to resolve parent_call_id.
        self._call_id_stack: list[str] = []
        # Separate stack that only tracks execution-level call_ids so that
        # on_post_execution can reliably retrieve its own call_id even when an
        # LLM/tool call is incorrectly still open.
        self._exec_call_ids: list[str] = []
        # Maps execution call_id → its parent_call_id so that on_post_execution
        # can include the correct parent link in the execution_end event.
        self._exec_parent_ids: dict[str, str | None] = {}
        self.agent_id = "unknown"  # Will be overridden in attach_agent()
        # Session timing — tracks context preparation duration (openclaw parity).
        self._exec_start_time: float | None = None
        self._first_llm_call_emitted: bool = False

    def _emit_event(self, event: Dict[str, Any]) -> None:
        """Emit to JSONL trace; also stream to UI feed if configured."""
        try:
            self.recorder.emit(event)
        except Exception as exc:
            logger.warning(
                "Observability recorder emit failed for %s: %s",
                event.get("kind", "unknown"),
                exc,
                exc_info=True,
            )
        if self._feed_path:
            try:
                with self._feed_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(event) + "\n")
            except Exception as exc:
                logger.debug("UI feed write skipped: %s", exc)
    
    def attach_agent(self, agent: Any) -> None:
        """
        Attach to agent and inherit agent_id.
        
        Note: We do NOT override self.recorder from agent, as this plugin
        IS the telemetry system. The recorder was provided in __init__.
        """
        # Don't call super().attach_agent() as it would override self.recorder
        self.agent = agent
        self.config = getattr(agent, "config", {})
        self.agent_id = getattr(agent, "agent_id", "unknown")
        self.registry = getattr(agent, "registry", None)
        # Keep self.recorder as-is (from __init__)
    
    # ============================================================
    # Execution Lifecycle Hooks
    # ============================================================
    
    def on_pre_execution(self, data=None, **context):
        """Record start of agent execution.

        The ``parent_exec_call_id`` kwarg, when present, carries the delegating
        agent's current execution call_id — injected by the generic
        ``DelegationContract`` / ``DelegateTaskTool`` into the task payload and
        forwarded here by ``runtime.handle_task()``.  It takes precedence over
        the local ``_call_id_stack`` so that inter-agent parent links are exact
        (not temporal) for all transport implementations.
        """
        call_id = str(uuid.uuid4())
        # Prefer explicitly propagated parent (cross-agent) over local stack
        # (intra-agent nested calls on the same ObservabilityPlugin instance).
        parent_call_id = (
            context.get("parent_exec_call_id")
            or (self._call_id_stack[-1] if self._call_id_stack else None)
        )
        self._call_id_stack.append(call_id)
        self._exec_call_ids.append(call_id)
        self._exec_parent_ids[call_id] = parent_call_id
        state = (data or {}).get("state")
        input_prompt = getattr(state, "input_prompt", None) or ""
        ts = time.time()
        self._exec_start_time = ts
        self._first_llm_call_emitted = False
        self._emit_event({
            "kind": "execution_start",
            "agent_id": self.agent_id,
            "timestamp": ts,
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "input": input_prompt,
            "context": context,
        })
        # L1 — emit infrastructure_info once per agent execution.
        # Records the worker identity and any known endpoint references so
        # the KG can build mas:Worker and mas:Endpoint nodes at L1.
        import os as _os
        import socket as _socket
        self._emit_event({
            "kind": "infrastructure_info",
            "agent_id": self.agent_id,
            "timestamp": ts,
            "call_id": str(uuid.uuid4()),
            "parent_call_id": call_id,
            "worker_id": _os.environ.get("HOSTNAME", _socket.gethostname()),
            "worker_pid": _os.getpid(),
            "durable_backend": context.get("durable_backend", "in_memory"),
        })
        # Per-source ProcessingCall spans are emitted later by
        # on_post_context_assembly — one per contributing plugin/actor.

    def on_post_execution(self, data=None, **context):
        """Record end of agent execution."""
        call_id = self._exec_call_ids.pop() if self._exec_call_ids else None
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)
        parent_call_id = self._exec_parent_ids.pop(call_id, None) if call_id else None
        output = (data or {}).get("content", "") if isinstance(data, dict) else ""
        status = (
            (data.get("status") if isinstance(data, dict) else None)
            or context.get("status")
            or "success"
        )
        ev: dict = {
            "kind": "execution_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "status": status,
            "output": output,
            "context": context,
        }
        # Carry structured failure metadata when present — callers set these
        # via context or data to avoid string-parsing the output message.
        # failure_category: "infra" | "governance" | "llm" | "tool" | "timeout"
        failure_reason = (
            context.get("failure_reason")
            or (data.get("failure_reason") if isinstance(data, dict) else None)
        )
        failure_category = (
            context.get("failure_category")
            or (data.get("failure_category") if isinstance(data, dict) else None)
        )
        if failure_reason:
            ev["failure_reason"] = failure_reason
        if failure_category:
            ev["failure_category"] = failure_category
        self._emit_event(ev)
    
    # ============================================================
    # LLM Call Hooks
    # ============================================================
    
    def on_post_context_assembly(self, data=None, **context):
        """Record LLM call initiation after context assembly.

        Receives the structured post_context_assembly payload from the assembler:
        ``segments``, ``evicted_parts``, ``summarized_turns``, ``compaction_metadata``,
        ``messages`` (the full message list, including tool results already injected).
        No side-channel popping needed — this data is already extracted by the
        assembler before the hook fires.
        """
        if isinstance(data, dict):
            segments         = data.get("segments")
            evicted_parts    = data.get("evicted_parts")
            summarized_turns = data.get("summarized_turns", 0)
            compaction_meta  = data.get("compaction_metadata")
            messages         = data.get("messages") or []
            if segments is not None:
                # Per-role token breakdown (openclaw parity: system/user/tool/memory)
                # Static context parts (from assembler segments).
                _role_tokens: dict = {}
                for _seg in segments:
                    _role = _seg.get("role", "unknown")
                    _role_tokens[_role] = _role_tokens.get(_role, 0) + (_seg.get("tokens") or 0)

                # Tool results in the message list are context parts with cause=llm
                # and access_mechanism=tool_call.  They must be counted here so that
                # context_assembled reflects the *complete* context window, not only
                # the statically assembled parts.  This closes the L4 provenance gap:
                # every token that reaches the LLM is attributed to its source,
                # regardless of whether it arrived via the context manager or via a
                # tool call.
                _tool_result_segments = []
                for _msg in messages:
                    if _msg.get("role") == "tool":
                        _content = _msg.get("content") or ""
                        _tok = len(_content) // 4  # ~4 chars/token
                        _tool_name = _msg.get("name") or _msg.get("tool_call_id", "tool")
                        _tool_result_segments.append({
                            "role": "tool_result",
                            "source": _tool_name,
                            "placement": "tool_result",
                            "tokens": _tok,
                            "access_mechanism": "tool_call",
                            "cause": "llm",
                            "cause_type": "stochastic",
                            "tool_call_id": _msg.get("tool_call_id"),
                        })
                        _role_tokens["tool_result"] = _role_tokens.get("tool_result", 0) + _tok

                all_segments = segments + _tool_result_segments
                self._emit_event({
                    "kind":         "context_assembled",
                    "agent_id":     self.agent_id,
                    "timestamp":    time.time(),
                    "segments":     all_segments,
                    "total_tokens": sum(s.get("tokens") or 0 for s in all_segments),
                    "segment_count": len(all_segments),
                    "tokens_by_role": _role_tokens,
                })
            # C7: emit COMPACTION trace event with validation outcomes
            if compaction_meta is not None and not getattr(compaction_meta, "skipped", True):
                self._emit_event({
                    "kind":              "compaction",
                    "agent_id":          self.agent_id,
                    "timestamp":         time.time(),
                    "total_messages":    getattr(compaction_meta, "total_messages", 0),
                    "compressed_count":  getattr(compaction_meta, "compressed_count", 0),
                    "verbatim_count":    getattr(compaction_meta, "verbatim_count", 0),
                    "chunks_created":    getattr(compaction_meta, "chunks_created", 0),
                    "tokens_before":     getattr(compaction_meta, "tokens_before", 0),
                    "tokens_after":      getattr(compaction_meta, "tokens_after", 0),
                    "drop_policy":       getattr(compaction_meta, "drop_policy", ""),
                    "retention_policy":  getattr(compaction_meta, "retention_policy", ""),
                    "keep_recent_ratio": getattr(compaction_meta, "keep_recent_ratio", 0),
                    "drop_reasons":      {str(k): v for k, v in getattr(compaction_meta, "drop_reasons", {}).items()},
                    "retention_reasons": {str(k): v for k, v in getattr(compaction_meta, "retention_reasons", {}).items()},
                })
        else:
            segments = evicted_parts = None
            summarized_turns = 0
            compaction_meta = None

        # Parent call_id for sibling ProcessingCalls = current execution call.
        parent_call_id_for_pc = self._exec_call_ids[-1] if self._exec_call_ids else None

        # ------------------------------------------------------------------
        # Emit per-source ProcessingCall spans — one per contributing actor.
        #
        # Instead of a single englobing prompt_engineering span, each
        # context-writing plugin appears as its own processing node so the
        # trajectory shows *who* mutated the context and *how many* parts
        # each injected.  All spans are point-in-time (start == end) since
        # they happened inside ContextAssemblerPlugin before this hook ran.
        # ------------------------------------------------------------------

        ts_now = time.time()

        def _emit_pc(
            processing_type: str,
            processing_name: str,
            summary: str,
            extra: Optional[dict] = None,
        ) -> None:
            cid = str(uuid.uuid4())
            ev: dict = {
                "kind":            "processing_call_start",
                "agent_id":        self.agent_id,
                "timestamp":       ts_now,
                "call_id":         cid,
                "parent_call_id":  parent_call_id_for_pc,
                "processing_name": processing_name,
                "processing_type": processing_type,
                "input":           summary,
            }
            if extra:
                ev.update(extra)
                ev["input"] = summary  # restore after update
            self._emit_event(ev)
            self._emit_event({
                "kind":            "processing_call_end",
                "agent_id":        self.agent_id,
                "timestamp":       ts_now,
                "call_id":         cid,
                "latency_ms":      0,
                "processing_name": processing_name,
                "status":          "success",
                "output":          summary,
            })

        # Delegated context (from orchestrator via DelegationContract).
        _state = context.get("state")
        _delegated_ctx: dict = getattr(_state, "delegated_context", {}) or {}
        if _delegated_ctx:
            _keys = list(_delegated_ctx.keys())
            _n = len(_keys)
            _emit_pc(
                "context_injection",
                "delegation_context",
                f"{_n} key{'s' if _n != 1 else ''}: {', '.join(_keys)}",
                {"keys": _keys},
            )

        # Group retained segments by actor and emit one ProcessingCall per group.
        if segments:
            from collections import defaultdict as _defaultdict
            actor_groups: dict[str, list[dict]] = _defaultdict(list)
            for seg in segments:
                prov = seg.get("provenance") or {}
                actor = prov.get("actor") or seg.get("source", "unknown")
                actor_groups[actor].append(seg)

            for actor, segs in actor_groups.items():
                n = len(segs)
                tokens = sum(s.get("tokens") or 0 for s in segs)
                # Derive processing_type from the group's common source_type.
                source_types = {
                    (s.get("provenance") or {}).get("source_type", "")
                    for s in segs
                }
                processing_type = (
                    source_types.pop() if len(source_types) == 1
                    else "context_injection"
                )
                _emit_pc(
                    processing_type,
                    actor,
                    f"{n} injection{'s' if n != 1 else ''} · {tokens} tok",
                    {"segments": segs, "tokens": tokens},
                )

        # Context-manager actions: eviction and paging.
        if evicted_parts:
            _n = len(evicted_parts)
            _t = sum(p.get("tokens") or 0 for p in evicted_parts)
            _emit_pc(
                "context_compression",
                "context_manager",
                f"{_n} evicted · {_t} tok",
                {"evicted_sections": [p.get("section_id", "") for p in evicted_parts],
                 "evicted_tokens": _t},
            )

        if summarized_turns and summarized_turns > 0:
            _emit_pc(
                "context_paging",
                "context_manager",
                f"{summarized_turns} turn{'s' if summarized_turns != 1 else ''} summarized",
                {"summarized_turns": summarized_turns},
            )

        # messages live in `data` (the hook's first positional argument),
        # but also accept messages passed as a bare kwarg for compatibility.
        messages = (data or {}).get("messages") if isinstance(data, dict) else None
        if messages is None:
            messages = context.get("messages")
        call_id = str(uuid.uuid4())
        # Use the current execution call_id as parent for LLM calls.
        # Using _call_id_stack[-1] is wrong when governance short-circuits a
        # call (fires on_pre_llm_call but not on_post_llm_call), leaving a
        # stale LLM call_id on _call_id_stack that the next React step inherits
        # as a false parent, making subsequent LLM calls invisible in traces.
        parent_call_id = (
            self._exec_call_ids[-1] if self._exec_call_ids
            else (self._call_id_stack[-1] if self._call_id_stack else None)
        )
        self._call_id_stack.append(call_id)
        self._emit_event({
            "kind":        "llm_call_start",
            "agent_id":    self.agent_id,
            "timestamp":   time.time(),
            "call_id":     call_id,
            "parent_call_id": parent_call_id,
            "model":       (data or {}).get("model") or context.get("model"),
            "messages":    messages,
            "temperature": context.get("temperature"),
            "max_tokens":  context.get("max_tokens"),
        })
        self._operation_stack.append(("llm_call", time.time(), call_id))

    def on_post_llm_call(self, data=None, **context):
        """Record LLM call completion."""
        start_time = None
        call_id = None
        if self._operation_stack and self._operation_stack[-1][0] == "llm_call":
            _, start_time, call_id = self._operation_stack.pop()
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)

        latency = time.time() - start_time if start_time else None

        # Session timing: context_preparation_duration (openclaw parity).
        # Time from execution_start to first llm_call_end — measures how
        # long context assembly + prompt construction took.
        ctx_prep_duration_ms = None
        if not self._first_llm_call_emitted and self._exec_start_time and start_time:
            ctx_prep_duration_ms = (start_time - self._exec_start_time) * 1000
            self._first_llm_call_emitted = True

        self._emit_event({
            "kind": "llm_call_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "latency_ms": latency * 1000 if latency else None,
            "response": data,
            "tokens_used": context.get("tokens_used"),
            "finish_reason": context.get("finish_reason"),
            **({"context_preparation_duration_ms": ctx_prep_duration_ms}
               if ctx_prep_duration_ms is not None else {}),
        })
    
    # ============================================================
    # Tool Call Hooks
    # ============================================================
    
    def on_pre_tool_call(self, data=None, **context):
        """Record tool execution initiation.

        tool_category semantics:
          - ``"delegation"``          : dynamic delegate_to_<agent_id> tools from the
                                        manifest — suppressed, already covered by
                                        delegation execution_start/end events.
          - ``"workflow_transition"``  : built-in workflow tools (send_to_caller,
                                        delegate_task). Emit a distinct
                                        ``workflow_transition_start`` event so
                                        downstream consumers can treat them differently
                                        from data-fetching tool calls.
                                        Any future workflow tool (e.g. pause_execution,
                                        route_to_agent) gains this behaviour for free
                                        by declaring ``tool_category: workflow_transition``
                                        in its ``on_collect_tools()``.
          - ``"data"`` (default)      : regular tool call — emit tool_call_start/end.
        """
        tool_category = context.get("tool_category", "data")
        if tool_category == "delegation":
            self._operation_stack.append(("tool_call_skip", time.time(), None))
            return
        call_id = str(uuid.uuid4())
        parent_call_id = self._call_id_stack[-1] if self._call_id_stack else None
        tool_name = context.get("tool_name") or ""
        # arguments are passed via hook_data (data), not via **context kwargs
        arguments = (data or {}).get("arguments") or context.get("arguments")
        if tool_category == "workflow_transition":
            self._emit_event({
                "kind": "workflow_transition_start",
                "agent_id": self.agent_id,
                "timestamp": time.time(),
                "call_id": call_id,
                "parent_call_id": parent_call_id,
                "transition_type": tool_name,
                "arguments": arguments,
            })
            self._call_id_stack.append(call_id)
            self._operation_stack.append(("workflow_transition", time.time(), call_id))
            return
        event: dict = {
            "kind": "tool_call_start",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "tool_name": tool_name,
            "tool_category": tool_category,
            "arguments": arguments,
        }
        # barrier_id is set by the runtime when N>1 calls are co-dispatched.
        # Embedding it here lets the KG record the parallel group explicitly —
        # the trajectory renderer reads this field directly (no timestamp inference).
        _barrier_id = context.get("barrier_id")
        if _barrier_id:
            event["barrier_id"] = _barrier_id
        self._emit_event(event)
        self._call_id_stack.append(call_id)
        self._operation_stack.append(("tool_call", time.time(), call_id))

    def on_post_tool_call(self, data=None, **context):
        """Record tool execution completion."""
        op_kind: str = "tool_call"
        start_time = None
        call_id = None
        if self._operation_stack and self._operation_stack[-1][0] in (
            "tool_call", "tool_call_skip", "workflow_transition"
        ):
            op_kind, start_time, call_id = self._operation_stack.pop()
            if op_kind == "tool_call_skip":
                return  # delegation — already covered by execution_start/end
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)

        latency = time.time() - start_time if start_time else None

        if op_kind == "workflow_transition":
            self._emit_event({
                "kind": "workflow_transition_end",
                "agent_id": self.agent_id,
                "timestamp": time.time(),
                "call_id": call_id,
                "latency_ms": latency * 1000 if latency else None,
                "transition_type": context.get("tool_name"),
                "result": data,
                "status": context.get("status", "success"),
            })
            return

        self._emit_event({
            "kind": "tool_call_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "latency_ms": latency * 1000 if latency else None,
            "tool_name": context.get("tool_name"),
            "result": data,
            "status": context.get("status", "success"),
        })
    
    # ============================================================
    # Prompt Building Hooks — suppressed
    # prompt_build_* is redundant: the full prompt is already captured
    # in llm_call_start.messages.  Emitting it again doubles trace size
    # with zero additional information for L1–L7 XAI.
    # ============================================================

    def on_pre_prompt_build(self, data=None, **context):
        """Record prompt build start."""
        self._emit_event({
            "kind": "prompt_build_start",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "builder": context.get("builder"),
        })
        self._operation_stack.append(("prompt_build", time.time(), None))

    def on_post_prompt_build(self, data=None, **context):
        """Record prompt build completion."""
        start_time = None
        if self._operation_stack and self._operation_stack[-1][0] == "prompt_build":
            _, start_time, _ = self._operation_stack.pop()
        latency = time.time() - start_time if start_time else None
        payload = data if isinstance(data, dict) else {}
        self._emit_event({
            "kind": "prompt_build_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "latency_ms": latency * 1000 if latency else None,
            "message_count": payload.get("message_count"),
            "total_tokens": payload.get("total_tokens"),
        })
    
    # ============================================================
    # Memory Hooks
    # ============================================================
    
    def on_pre_memory_store(self, data=None, **context):
        """Record memory write initiation."""
        call_id = str(uuid.uuid4())
        parent_call_id = self._call_id_stack[-1] if self._call_id_stack else None
        self._call_id_stack.append(call_id)
        data = data or {}
        self._emit_event({
            "kind": "memory_store_start",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "memory_type": context.get("memory_type"),
            "item_key": data.get("key") if isinstance(data, dict) else None,
            "reason": data.get("reason") if isinstance(data, dict) else None,
            "data": data,
        })
        self._operation_stack.append(("memory_store", time.time(), call_id))

    def on_pre_memory_read(self, data=None, **context):
        """Record memory read initiation."""
        call_id = str(uuid.uuid4())
        parent_call_id = self._call_id_stack[-1] if self._call_id_stack else None
        self._call_id_stack.append(call_id)
        self.recorder.emit({
            "kind": "memory_read_start",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "key": (data or {}).get("key") if isinstance(data, dict) else None,
            "query": (data or {}).get("query") if isinstance(data, dict) else None,
        })
        self._operation_stack.append(("memory_read", time.time(), call_id))

    def on_post_memory_read(self, data=None, **context):
        """Record memory read completion."""
        start_time = None
        call_id = None
        if self._operation_stack and self._operation_stack[-1][0] == "memory_read":
            _, start_time, call_id = self._operation_stack.pop()
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)

        latency = time.time() - start_time if start_time else None
        self.recorder.emit({
            "kind": "memory_read_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "latency_ms": latency * 1000 if latency else None,
            "result": data,
            "status": context.get("status", "success"),
        })

    def on_post_memory_store(self, data=None, **context):
        """Record memory write completion."""
        start_time = None
        call_id = None
        if self._operation_stack and self._operation_stack[-1][0] == "memory_store":
            _, start_time, call_id = self._operation_stack.pop()
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)

        latency = time.time() - start_time if start_time else None
        data = data or {}

        self._emit_event({
            "kind": "memory_store_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "latency_ms": latency * 1000 if latency else None,
            "memory_type": context.get("memory_type"),
            "item_key": data.get("key") if isinstance(data, dict) else None,
            "status": context.get("status", "success"),
        })
    
    # ============================================================
    # Network/Communication Hooks
    # ============================================================
    
    def on_pre_network_call(self, data=None, **context):
        """Record network operation initiation."""
        call_id = str(uuid.uuid4())
        parent_call_id = self._call_id_stack[-1] if self._call_id_stack else None
        self._call_id_stack.append(call_id)
        self._emit_event({
            "kind": "network_call_start",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "endpoint": context.get("endpoint"),
            "method": context.get("method"),
        })
        self._operation_stack.append(("network_call", time.time(), call_id))

    def on_post_network_call(self, data=None, **context):
        """Record network operation completion."""
        start_time = None
        call_id = None
        if self._operation_stack and self._operation_stack[-1][0] == "network_call":
            _, start_time, call_id = self._operation_stack.pop()
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)

        latency = time.time() - start_time if start_time else None

        self._emit_event({
            "kind": "network_call_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "latency_ms": latency * 1000 if latency else None,
            "status_code": context.get("status_code"),
            "output": data,
        })
    
    # ============================================================
    # Inter-Agent Communication Hooks (L9/L8)
    # ============================================================
    
    def on_pre_agent_communication(self, data=None, **context):
        """Record inter-agent routing decision and inject tracing context.

        Reads from the canonical ``AgentCommunicationEvent`` payload in *data*.
        When ``message_type='delegation'`` emits a ``routing`` event capturing the
        from/to/task triple — the minimal data needed to reconstruct the agent
        topology from the JSONL trace without requiring ``SupervisedWorkflow``.

        **Tracing propagation** — this hook enriches the mutable *data* dict
        with ``parent_exec_call_id`` set to the delegating agent's current
        execution call_id.  Callers (``DelegationContract.call_tool`` and
        ``DelegateTaskTool.on_execute_tool``) read this field back after the
        hook returns and inject it into the sub-agent's task payload so that
        ``ObservabilityPlugin.on_pre_execution`` can emit the correct
        ``parent_call_id`` without any temporal containment heuristic.

        Other message types fall back to the generic ``agent_communication_start``
        kind for backward compatibility.
        """
        data = data or {}
        # Enrich data with this agent's current exec call_id so the caller
        # can forward it to the sub-agent task payload.  No-op when the stack
        # is empty (e.g. communication fired outside an execution context).
        if self._exec_call_ids:
            data["parent_exec_call_id"] = self._exec_call_ids[-1]
        # Accept fields either from a structured data dict or as flat kwargs
        # (bare source_id/target_id kwargs are the simpler calling form).
        message_type = data.get("message_type") or context.get("message_type")
        source_id = (
            data.get("source_agent_id")
            or context.get("source_agent_id")
            or context.get("source_id")
            or self.agent_id
        )
        target_id = (
            data.get("target_agent_id")
            or context.get("target_agent_id")
            or context.get("target_id")
        )
        if message_type == "delegation":
            self._emit_event({
                "kind": "routing",
                "source_agent_id": source_id,
                "target_agent_id": target_id,
                "task": data.get("task"),
                "correlation_id": data.get("correlation_id"),
                "candidates_considered": data.get("candidates_considered"),
                "timestamp": time.time(),
            })
        else:
            self._emit_event({
                "kind": "agent_communication_start",
                "source_agent_id": source_id,
                "target_agent_id": target_id,
                "message_type": message_type,
                "timestamp": time.time(),
            })

    def on_post_agent_communication(self, data=None, **context):
        """Record inter-agent message completion."""
        data = data or {}
        message_type = data.get("message_type") or context.get("message_type")
        source_id = (
            data.get("source_agent_id")
            or context.get("source_agent_id")
            or context.get("source_id")
            or self.agent_id
        )
        target_id = (
            data.get("target_agent_id")
            or context.get("target_agent_id")
            or context.get("target_id")
        )
        if message_type == "delegation":
            self._emit_event({
                "kind": "routing_result",
                "source_agent_id": source_id,
                "target_agent_id": target_id,
                "correlation_id": data.get("correlation_id"),
                "status": data.get("status") or context.get("status", "success"),
                "timestamp": time.time(),
            })
        else:
            self._emit_event({
                "kind": "agent_communication_end",
                "source_agent_id": source_id,
                "target_agent_id": target_id,
                "timestamp": time.time(),
                "status": data.get("status") or context.get("status", "success"),
            })
    
    # ============================================================
    # State Update Hooks (Intra-Agent Governance)
    # ============================================================
    
    def on_pre_agent_state_update(self, data=None, **context):
        """Record agent state change initiation."""
        self._emit_event({
            "kind": "state_update_start",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "operation": context.get("operation"),
            "target": context.get("target"),
            "from": context.get("from"),
            "to": context.get("to"),
        })
    
    def on_post_agent_state_update(self, data=None, **context):
        """Record agent state change completion."""
        self._emit_event({
            "kind": "state_update_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "operation": context.get("operation"),
            "status": context.get("status", "success"),
        })
    
    # ============================================================
    # Skill Execution Hooks
    # ============================================================
    
    def on_pre_skill_execution(self, data=None, **context):
        """Record skill execution start."""
        call_id = str(uuid.uuid4())
        parent_call_id = self._call_id_stack[-1] if self._call_id_stack else None
        self._call_id_stack.append(call_id)
        self._emit_event({
            "kind": "skill_execution_start",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "skill_name": context.get("skill_name"),
            "input": context.get("parameters"),
        })
        self._operation_stack.append(("skill_execution", time.time(), call_id))

    def on_post_skill_execution(self, data=None, **context):
        """Record skill execution completion."""
        start_time = None
        call_id = None
        if self._operation_stack and self._operation_stack[-1][0] == "skill_execution":
            _, start_time, call_id = self._operation_stack.pop()
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)

        latency = time.time() - start_time if start_time else None

        self._emit_event({
            "kind": "skill_execution_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "latency_ms": latency * 1000 if latency else None,
            "skill_name": context.get("skill_name"),
            "output": data,
            "status": context.get("status", "success"),
        })    
    # ============================================================
    # User Interaction Hooks
    # ============================================================
    
    def on_user_input(self, data=None, **context):
        """Record user input request."""
        payload = data if isinstance(data, dict) else {"input": data}
        self._emit_event({
            "kind": "user_input",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "prompt": payload.get("prompt") or context.get("prompt"),
            "input": payload.get("input"),
            "source": payload.get("source") or context.get("source", "user"),
        })
    
    def on_user_output(self, data=None, **context):
        """Record user-facing output or delegated egress."""
        payload = data if isinstance(data, dict) else {"message": data}
        self._emit_event({
            "kind": "user_output",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "message": payload.get("message"),
            "message_type": payload.get("message_type") or context.get("message_type", "info"),
            "delivery_mode": payload.get("delivery_mode") or context.get("event_type", "user_output"),
        })
    
    # ============================================================
    # Object Model Hooks — domain-kg-extension (suppressed in core)
    # object_upsert / object_link belong to a future "KG-augmented
    # reasoning" pattern where agents explicitly write to a shared
    # knowledge graph.  No current agent calls this hook, and all
    # domain content is already present in tool_call_end.result.
    # To activate: subclass ObservabilityPlugin and override this method.
    # ============================================================

    def on_object_model_event(self, data=None, **context):
        """Record object model event for KG parity."""
        if not data and not context:
            return
        self._emit_event({
            "kind": "object_model_event",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "operation": context.get("operation"),
            "entity_type": context.get("entity_type"),
            "entity_id": context.get("entity_id"),
            "data": data,
        })
    
    # ============================================================
    # Skills/Capabilities Hooks — governance extension (suppressed in core)
    # skills_check is a governance bookkeeping event, not an observability
    # event.  It carries no XAI value (not needed for L1–L7 epistemic
    # gradient) and is not part of the call tree.
    # ============================================================

    def on_skills_check(self, data=None, **context):
        """Record skills eligibility check."""
        self._emit_event({
            "kind": "skills_check",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "count": context.get("count"),
            "names": context.get("names"),
        })

    # ============================================================
    # L6 — Governance Hooks
    # ============================================================

    def on_governance_event(self, data=None, **context):
        """Record governance event for strict parity.

        The direct recorder path (emit_governance_event helper) handles
        detailed governance decisions.  This hook captures the boundary
        event with the same structural information as OTel/ObserveSDK.
        """
        if not data or not isinstance(data, dict):
            return
        self._emit_event({
            "kind": "governance_event",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "governance_kind": data.get("kind", "governance_checked"),
            "hook": data.get("hook"),
            "outcome": data.get("outcome", "allowed"),
            "checks_passed": data.get("checks_passed", 0),
        })

    # ============================================================
    # L6 — Direct Governance Emit (non-hook helper)
    #
    # Emit GovernanceEvent subtypes for policy denials, budget events,
    # control interventions, and HITL gates.  These are called by
    # governance contracts (SandboxContract, BudgetContract, etc.)
    # before raising PolicyViolationError, ensuring the event is
    # recorded even when the hook chain short-circuits.
    # ============================================================

    def emit_governance_event(
        self,
        decision_type: str,
        *,
        policy_id: str = "",
        reason: str = "",
        denied_call_id: str = "",
        **extra,
    ) -> None:
        """Emit a governance event (L6).

        Called by governance contracts to record policy decisions.

        Parameters
        ----------
        decision_type : str
            One of: deny, allow, budget_warning, budget_exceeded,
            transform, pause, abort, hitl_request, hitl_approved,
            hitl_rejected.
        policy_id : str
            Identifier of the contract that produced this decision.
        reason : str
            Human-readable explanation.
        denied_call_id : str
            call_id of the affected L3 call node (if applicable).
        **extra
            Additional fields merged into the event payload.
        """
        # Map decision_type to the appropriate event kind
        kind_map = {
            "deny": "policy_denial",
            "allow": "policy_allow",
            "budget_warning": "budget_event",
            "budget_exceeded": "budget_event",
            "transform": "transformation_event",
            "pause": "control_intervention",
            "abort": "control_intervention",
            "hitl_request": "hitl_gate",
            "hitl_approved": "hitl_gate",
            "hitl_rejected": "hitl_gate",
        }
        kind = kind_map.get(decision_type, "audit")

        event = {
            "kind": kind,
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "decision_type": decision_type,
            "policy_id": policy_id,
            "reason": reason,
        }
        if denied_call_id:
            event["denied_call_id"] = denied_call_id
        # Attach parent call_id for tree linkage
        if self._call_id_stack:
            event["parent_call_id"] = self._call_id_stack[-1]
        event.update(extra)
        self._emit_event(event)

    # ============================================================
    # L4 — Context Provenance Hooks
    #
    # Emit per-part context_part_contributed events carrying the
    # provenance triple (source, mechanism, cause).  Called by the
    # context assembler after each collection round.
    # ============================================================

    def emit_context_contribution(
        self,
        *,
        source: str = "",
        mechanism: str = "",
        retrieval: str = "",
        decision: str = "",
        cause: str = "",
        cause_type: str = "",
        token_estimate: int = 0,
        retained: bool = True,
        eviction_reason: str = "",
        section_id: str = "",
        call_id: str = "",
        part_id: str = "",
        enrichments: dict | None = None,
        **extra,
    ) -> None:
        """Emit a context part contribution event (L4).

        Called by the context assembler for each ContextPart to record
        provenance information for the token attribution predicate Φ₄.
        """
        event = {
            "kind": "context_part_contributed",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "source": source,
            # New ontology fields (primary)
            "retrieval": retrieval or "static",
            "decision": decision or "system:deterministic",
            # Legacy (backward compat)
            "mechanism": mechanism,
            "cause": cause,
            "cause_type": cause_type,
            "token_estimate": token_estimate,
            "retained": retained,
            "section_id": section_id,
        }
        if part_id:
            event["part_id"] = part_id
        if eviction_reason:
            event["eviction_reason"] = eviction_reason
        if enrichments:
            event["enrichments"] = enrichments
        if call_id:
            event["call_id"] = call_id
        elif self._call_id_stack:
            event["parent_call_id"] = self._call_id_stack[-1]
        event.update(extra)
        self._emit_event(event)

    # ============================================================
    # L5 — Trajectory Topology Hooks
    #
    # Emit parallel_group and branch events for explicit trajectory
    # topology recording beyond the implicit barrier_id field.
    # ============================================================

    def emit_parallel_group(
        self,
        barrier_id: str,
        member_call_ids: list,
        *,
        phase: str = "start",
        **extra,
    ) -> None:
        """Emit a parallel group event (L5).

        Called when co-dispatched tool calls are grouped under a barrier_id.
        """
        event = {
            "kind": f"parallel_group_{phase}",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "barrier_id": barrier_id,
            "member_call_ids": member_call_ids,
        }
        if self._call_id_stack:
            event["parent_call_id"] = self._call_id_stack[-1]
        event.update(extra)
        self._emit_event(event)

    # ============================================================
    # Context Management Hooks (v1.1.0)
    #
    # Emit ProcessingCall subtypes for explicit context management
    # operations: truncation, summarization, paging, RAG injection,
    # dynamic assembly.  Each operation carries the context semiring
    # operator annotation (appliedOperator), signed delta type, and
    # token metrics for deep observability (MASF-04 §6).
    # ============================================================

    def emit_context_management(
        self,
        *,
        processing_kind: str,
        delta_type: str = "add",
        tokens_input: int = 0,
        tokens_output: int = 0,
        applied_operator: str = "sequential_compose",
        context_strategy: str = "",
        compression_ratio: Optional[float] = None,
        phase: str = "start",
        call_id: Optional[str] = None,
        **extra,
    ) -> None:
        """Emit a context management event (L4/L5) with semiring annotations.

        Parameters
        ----------
        processing_kind : str
            Sub-type: context_truncation | context_summarization |
            context_paging_out | context_paging_in | context_swap |
            context_injection | context_forgetting.
        delta_type : str
            Signed delta: add | remove | replace | compress | page_in |
            page_out | identity.
        tokens_input : int
            Context window size before this operation.
        tokens_output : int
            Context window size after this operation.
        applied_operator : str
            Semiring operator: sequential_compose | parallel_merge |
            context_transform | fork | join | identity.
        context_strategy : str
            Strategy name: NaiveGrowth | Truncation | Summarization |
            SlidingWindow | MemGPT | RAGInjection | DynamicAssembly.
        compression_ratio : float | None
            tokens_output / tokens_input (auto-computed if None).
        phase : str
            "start" or "end".
        call_id : str | None
            Explicit call_id; auto-generated if None on start.
        """
        if phase == "start":
            cid = call_id or str(uuid.uuid4())
            parent_call_id = self._call_id_stack[-1] if self._call_id_stack else None
            self._call_id_stack.append(cid)
            event = {
                "kind": "processing_call_start",
                "agent_id": self.agent_id,
                "timestamp": time.time(),
                "call_id": cid,
                "parent_call_id": parent_call_id,
                "processing_name": processing_kind,
                "processing_type": "context_management",
                "processing_kind": processing_kind,
                "delta_type": delta_type,
                "applied_operator": applied_operator,
                "tokens_input": tokens_input,
                "input": f"{processing_kind}: {tokens_input} tok in",
            }
            if context_strategy:
                event["context_strategy"] = context_strategy
            event.update(extra)
            self._emit_event(event)
            self._operation_stack.append(("context_management", time.time(), cid))
        else:
            # phase == "end"
            start_time = None
            cid = call_id
            if self._operation_stack and self._operation_stack[-1][0] == "context_management":
                _, start_time, cid = self._operation_stack.pop()
            if cid and cid in self._call_id_stack:
                self._call_id_stack.remove(cid)
            latency = time.time() - start_time if start_time else None
            if compression_ratio is None and tokens_input > 0:
                compression_ratio = tokens_output / tokens_input
            tokens_delta = tokens_output - tokens_input
            event = {
                "kind": "processing_call_end",
                "agent_id": self.agent_id,
                "timestamp": time.time(),
                "call_id": cid,
                "latency_ms": latency * 1000 if latency else None,
                "processing_name": processing_kind,
                "processing_kind": processing_kind,
                "delta_type": delta_type,
                "applied_operator": applied_operator,
                "tokens_output": tokens_output,
                "context_tokens_delta": tokens_delta,
                "compression_ratio": compression_ratio,
                "status": "success",
                "output": f"{processing_kind}: {tokens_output} tok out (Δ{tokens_delta:+d})",
            }
            if context_strategy:
                event["context_strategy"] = context_strategy
            event.update(extra)
            self._emit_event(event)


# Backward-compat alias — existing code may import ObservabilityPlugin.
ObservabilityPlugin = NativeObservabilityPlugin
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

ProcessingCall telemetry — automatic classification
----------------------------------------------------
Every LLM call emits one or more ``processing_call_start``/``processing_call_end``
pairs with a ``processing_type`` field classifying which context transformation
occurred.  **Plugin developers do not need to emit these events.**

The classification is derived automatically from metadata already set by the
``ContextAssemblerPlugin``:

    _context_segments   → role + pinned fields     → memory_injection,
                                                      ontology_injection
    _evicted_parts      → list of evicted ContextParts → context_compression
    _summarized_turns   → int from ConversationStrategy → context_paging
    (always)            → prompt_engineering span, one per execution

For a plugin to receive the correct ``processing_type`` on its contributions,
it only needs to set the right ``role`` and ``pinned`` fields on the
``ContextPart`` objects it returns from ``on_collect_context()``:

    role ∈ {"memory", "episodic", …}            → memory_injection
    role ∈ {"ontology", …} and pinned=True       → ontology_injection
    (MaxTokenStrategy evicts a part)             → context_compression (auto)
    (SummarizingConversation compresses history) → context_paging (auto)

See ``docs/CONTEXT_SEGMENTATION.md`` §ProcessingCall Telemetry for the full
table and event schema.

This plugin also treats ``pre_context_assembly`` / ``post_context_assembly``
as the canonical chokepoint for prompt-context insertion. The full structured
segment map is emitted separately from the flat prompt so interpretability can
distinguish semantic role, insertion mechanism, and trigger path.
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Dict, Optional

from .core_plugins import BasePlugin


logger = logging.getLogger(__name__)


class ObservabilityPlugin(BasePlugin):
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
    
    def __init__(self, recorder: Any = None):
        """
        Initialize observability plugin.
        
        Args:
            recorder: EventRecorder instance (or any compatible logger)
        """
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
        # Stack of processing_call_ids opened in on_pre_execution and waiting
        # to be closed by the first on_pre_llm_call (or on_post_execution as
        # fallback).  One entry per nesting level of agent execution.
        self._pending_processing_call_ids: list[str] = []
        self.agent_id = "unknown"  # Will be overridden in attach_agent()

    def _emit_event(self, event: Dict[str, Any]) -> None:
        """Emit telemetry without letting recorder failures corrupt runtime flow."""
        try:
            self.recorder.emit(event)
        except Exception as exc:
            logger.warning(
                "Observability recorder emit failed for %s: %s",
                event.get("kind", "unknown"),
                exc,
                exc_info=True,
            )
    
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
        import os as _os, socket as _socket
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
        # Open a ProcessingCall span covering context-assembly / prompt-injection.
        # Closed by the first on_pre_llm_call in this execution (or by
        # on_post_execution as a fallback for tool-only agents).
        pc_call_id = str(uuid.uuid4())
        self._call_id_stack.append(pc_call_id)
        self._pending_processing_call_ids.append(pc_call_id)
        self._emit_event({
            "kind": "processing_call_start",
            "agent_id": self.agent_id,
            "timestamp": ts,
            "call_id": pc_call_id,
            "parent_call_id": call_id,
            "processing_name": "context_assembly",
            "processing_type": "prompt_engineering",
            "input": input_prompt,
        })

    def on_post_execution(self, data=None, **context):
        """Record end of agent execution."""
        # Fallback: close any ProcessingCall that was never closed by on_pre_llm_call
        # (e.g. tool-only agents that never invoke the LLM).
        if self._pending_processing_call_ids:
            pc_call_id = self._pending_processing_call_ids.pop()
            if pc_call_id in self._call_id_stack:
                self._call_id_stack.remove(pc_call_id)
            ts = time.time()
            self._emit_event({
                "kind": "processing_call_end",
                "agent_id": self.agent_id,
                "timestamp": ts,
                "call_id": pc_call_id,
                "latency_ms": None,
                "processing_name": "context_assembly",
                "status": "success",
            })
        call_id = self._exec_call_ids.pop() if self._exec_call_ids else None
        if call_id and call_id in self._call_id_stack:
            self._call_id_stack.remove(call_id)
        parent_call_id = self._exec_parent_ids.pop(call_id, None) if call_id else None
        output = (data or {}).get("content", "") if isinstance(data, dict) else ""
        self._emit_event({
            "kind": "execution_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "parent_call_id": parent_call_id,
            "status": (data.get("status") if isinstance(data, dict) else None)
                      or context.get("status")
                      or "success",
            "output": output,
            "context": context,
        })
    
    # ============================================================
    # LLM Call Hooks
    # ============================================================
    
    def on_pre_llm_call(self, data=None, **context):
        """Record LLM call initiation.

        If the ContextAssemblerPlugin stored a segment map in
        ``data["_context_segments"]``, emit it as a ``context_assembled``
        event BEFORE the plain ``llm_call_start`` event and strip the key
        so it is never forwarded to the LLM.

        Processing classification (§3.20.3):
        After closing the ``prompt_engineering`` ProcessingCall span, analyse
        the assembled segments and emits **sibling** ProcessingCall spans for
        each specific transformation that occurred:

        - ``memory_injection``    — segments injected by a memory/skill plugin
        - ``ontology_injection``  — pinned semantic/ontology segments
        - ``context_compression`` — parts evicted by MaxTokenStrategy
        - ``context_paging``      — turns compressed by SummarizingConversation

        All extra spans are point-in-time (same start/end timestamp) and share
        the same parent_call_id as ``prompt_engineering``.
        OTel backends (ioa_observe_plugin) only read ``data["messages"]`` and
        are unaffected — they continue to see flat text.
        """
        if isinstance(data, dict):
            segments       = data.pop("_context_segments", None)
            evicted_parts  = data.pop("_evicted_parts", None)
            summarized_turns = data.pop("_summarized_turns", 0)
            compaction_meta = data.pop("_compaction_metadata", None)
            if segments is not None:
                self._emit_event({
                    "kind":         "context_assembled",
                    "agent_id":     self.agent_id,
                    "timestamp":    time.time(),
                    "segments":     segments,
                    "total_tokens": sum(s.get("tokens") or 0 for s in segments),
                    "segment_count": len(segments),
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

        # Close the prompt_engineering ProcessingCall span opened in on_pre_execution.
        if self._pending_processing_call_ids:
            pc_call_id = self._pending_processing_call_ids.pop()
            if pc_call_id in self._call_id_stack:
                self._call_id_stack.remove(pc_call_id)
            ts_pc_end = time.time()
            _seg_count = len(segments) if segments else 0
            _tok_count = sum(s.get("tokens") or 0 for s in segments) if segments else 0
            _pe_output = (
                f"{_seg_count} segments · {_tok_count} tok"
                if _seg_count else "assembled"
            )
            self._emit_event({
                "kind":            "processing_call_end",
                "agent_id":        self.agent_id,
                "timestamp":       ts_pc_end,
                "call_id":         pc_call_id,
                "latency_ms":      None,
                "processing_name": "context_assembly",
                "status":          "success",
                "output":          _pe_output,
            })

        # Emit sibling ProcessingCall spans for each transformation that occurred.
        # All are point-in-time (start == end) since they happened inside the
        # ContextAssemblerPlugin before this hook ran.
        _MEMORY_ROLES   = {"memory", "episodic", "long_term", "short_term", "working_memory"}
        _ONTOLOGY_ROLES = {"ontology", "semantic", "schema", "ontology_injection"}

        ts_now = time.time()

        def _emit_pc(processing_type: str, processing_name: str, extra: Optional[dict] = None) -> None:
            cid = str(uuid.uuid4())
            # Build a human-readable input summary from the extra fields.
            _ex = extra or {}
            if processing_type == "memory_injection":
                _n = len(_ex.get("sections") or [])
                _t = _ex.get("tokens") or 0
                _summary = f"{_n} section{'s' if _n != 1 else ''} · {_t} tok"
            elif processing_type == "ontology_injection":
                _n = len(_ex.get("sections") or [])
                _summary = f"{_n} section{'s' if _n != 1 else ''}"
            elif processing_type == "context_compression":
                _n = len(_ex.get("evicted_sections") or [])
                _t = _ex.get("evicted_tokens") or 0
                _summary = f"{_n} evicted · {_t} tok"
            elif processing_type == "context_paging":
                _n = _ex.get("summarized_turns") or 0
                _summary = f"{_n} turn{'s' if _n != 1 else ''} summarized"
            elif processing_type == "context_injection":
                _keys = _ex.get("keys") or []
                _n = len(_keys)
                _summary = f"{_n} key{'s' if _n != 1 else ''}: {', '.join(_keys)}" if _keys else "context injected"
            else:
                _summary = processing_type
            ev: dict = {
                "kind":            "processing_call_start",
                "agent_id":        self.agent_id,
                "timestamp":       ts_now,
                "call_id":         cid,
                "parent_call_id":  parent_call_id_for_pc,
                "processing_name": processing_name,
                "processing_type": processing_type,
                "input":           _summary,
            }
            if extra:
                ev.update(extra)
                # Restore input after update (extra may not have it)
                ev["input"] = _summary
            self._emit_event(ev)
            self._emit_event({
                "kind":            "processing_call_end",
                "agent_id":        self.agent_id,
                "timestamp":       ts_now,
                "call_id":         cid,
                "latency_ms":      0,
                "processing_name": processing_name,
                "status":          "success",
                "output":          _summary,
            })

        # Emit a sibling ProcessingCall if the orchestrator injected shared context.
        # ``state.delegated_context`` is set by the runtime in handle_task() and
        # carries the dict forwarded through DelegationContract.call_tool().
        _state = context.get("state")
        _delegated_ctx: dict = getattr(_state, "delegated_context", {}) or {}
        if _delegated_ctx:
            _emit_pc(
                "context_injection",
                "delegation_context",
                {"keys": list(_delegated_ctx.keys())},
            )

        if segments:
            has_memory   = any(
                s.get("role") in _MEMORY_ROLES or s.get("source") == "memory"
                for s in segments
            )
            has_ontology = any(
                s.get("pinned") and s.get("role") in _ONTOLOGY_ROLES
                for s in segments
            )
            if has_memory:
                mem_segs = [s["section_id"] for s in segments
                            if s.get("role") in _MEMORY_ROLES or s.get("source") == "memory"]
                _emit_pc("memory_injection", "memory_injection",
                         {"sections": mem_segs,
                          "tokens": sum(s.get("tokens") or 0 for s in segments
                                        if s.get("role") in _MEMORY_ROLES or s.get("source") == "memory")})
            if has_ontology:
                onto_segs = [s["section_id"] for s in segments
                             if s.get("pinned") and s.get("role") in _ONTOLOGY_ROLES]
                _emit_pc("ontology_injection", "ontology_injection", {"sections": onto_segs})

        if evicted_parts:
            _emit_pc("context_compression", "context_compression",
                     {"evicted_sections": [p["section_id"] for p in evicted_parts],
                      "evicted_tokens":   sum(p.get("tokens") or 0 for p in evicted_parts)})

        if summarized_turns and summarized_turns > 0:
            _emit_pc("context_paging", "context_paging",
                     {"summarized_turns": summarized_turns})

        # messages live in `data` (the hook's first positional argument),
        # but also accept messages passed as a bare kwarg for compatibility.
        messages = (data or {}).get("messages") if isinstance(data, dict) else None
        if messages is None:
            messages = context.get("messages")
        call_id = str(uuid.uuid4())
        parent_call_id = self._call_id_stack[-1] if self._call_id_stack else None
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
        self._emit_event({
            "kind": "llm_call_end",
            "agent_id": self.agent_id,
            "timestamp": time.time(),
            "call_id": call_id,
            "latency_ms": latency * 1000 if latency else None,
            "response": data,
            "tokens_used": context.get("tokens_used"),
            "finish_reason": context.get("finish_reason"),
        })
    
    # ============================================================
    # Tool Call Hooks
    # ============================================================
    
    def on_pre_tool_call(self, data=None, **context):
        """Record tool execution initiation.

        tool_category semantics:
          - ``"delegation"``          : dynamic delegate_to_<agent_id> tools from the
                                        manifest — suppressed, already covered by A2A
                                        execution_start/end events.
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
        """No-op: prompt is fully captured in llm_call_start.messages."""

    def on_post_prompt_build(self, data=None, **context):
        """No-op: prompt is fully captured in llm_call_start.messages."""
    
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
        topology from the JSONL trace without requiring ``SupervisorMainLoop``.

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
        """No-op in core plugin.  Override in domain-kg-extension subclass."""
    
    # ============================================================
    # Skills/Capabilities Hooks — governance extension (suppressed in core)
    # skills_check is a governance bookkeeping event, not an observability
    # event.  It carries no XAI value (not needed for L1–L7 epistemic
    # gradient) and is not part of the call tree.
    # ============================================================

    def on_skills_check(self, data=None, **context):
        """No-op in core plugin.  Governance extensions may override."""

    # ============================================================
    # L6 — Governance Hooks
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
        cause: str = "",
        cause_type: str = "",
        token_estimate: int = 0,
        retained: bool = True,
        eviction_reason: str = "",
        section_id: str = "",
        call_id: str = "",
        part_id: str = "",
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
        self._emit_event(event)
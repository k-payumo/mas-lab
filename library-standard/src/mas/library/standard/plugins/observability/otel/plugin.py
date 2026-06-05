"""
OpenTelemetry instrumentation plugin for agent-runtime with MAS-O boundaries.

Hook-based span emission is fully delegated to ``MasOtelConverter``.
This file retains:
- ``MasOtelPlugin`` — lifecycle, provider setup, ObservabilityPluginBase hooks
- ``instrument_*`` helpers — direct tracer wrappers for agent/task/tool/llm calls
- Re-exports ``JSONLineFileSpanExporter`` for backward compatibility

All event-to-span mapping logic lives in ``converter.py``.
"""

from __future__ import annotations

import atexit
import logging
import time
import uuid
import threading
import json
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional

from mas.library.standard.lib.observability.otel.converter import (
    OTEL_AVAILABLE,
    JSONLineFileSpanExporter,
    MasOtelConverter,
)
from mas.runtime.contracts.base import BasePlugin
from mas.runtime.contracts.observability_contract import ObservabilityPluginBase

logger = logging.getLogger(__name__)

if OTEL_AVAILABLE:
    from opentelemetry import baggage, trace
    from opentelemetry import context as context_api
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
    )


class MasOtelPlugin(ObservabilityPluginBase, BasePlugin):
    """OpenTelemetry plugin with MAS-O boundary instrumentation.

    Implements the ObservabilityPluginBase contract — all hooks defined in
    OBSERVABILITY_HOOKS are implemented.

    **Hook-based** (primary integration):
        Activated by the runtime when ``observability: otel`` is set in the
        flavour.  Each hook builds a minimal native-format event dict and
        delegates span creation to ``MasOtelConverter``.  Span mapping logic
        is concentrated in the converter, not here.

    **File export:**
        When ``file_export_path`` is given, a ``JSONLineFileSpanExporter``
        writes every finished span as a JSON line — no Docker, no OTLP
        collector required.

    **Replay without re-run:**
        The native ``events.jsonl`` file (produced by the native plugin) can
        be replayed through ``MasOtelConverter.replay_file()`` or the
        ``events_to_otel`` pipeline step to produce the same spans offline.
        This means agent runs only need the native plugin active.
    """

    # Class-level lock guarding mutable shared mapping state.
    _mapping_lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(
        self,
        service_name: str = "agent-runtime",
        otlp_endpoint: Optional[str] = None,
        console_export: bool = False,
        file_export_path: Optional[str] = None,
        emit_application_id: bool = True,
    ) -> None:
        self.service_name = service_name
        self.otlp_endpoint = otlp_endpoint
        self.console_export = console_export
        self.file_export_path = file_export_path
        self.emit_application_id = emit_application_id
        self.tracer: Optional[Any] = None
        self._initialized = False
        self._provider: Optional[Any] = None
        self._file_exporter: Optional[Any] = None
        self._converter: Optional[MasOtelConverter] = None

        # Call-id stacks — mirrors the native plugin's call_id tracking.
        # Used to correlate start/end hook pairs and propagate parent context.
        self._call_id_stack: List[str] = []
        self._exec_call_ids: List[str] = []
        self._llm_call_ids: List[str] = []
        self._tool_call_ids: List[str] = []
        self._memory_call_ids: List[str] = []
        self._network_call_ids: List[str] = []
        self._skill_call_ids: List[str] = []
        self._comm_call_ids: List[str] = []
        self._prompt_call_ids: List[str] = []
        self._state_call_ids: List[str] = []

    # ------------------------------------------------------------------
    # Provider / tracer setup
    # ------------------------------------------------------------------

    def set_file_export_path(self, path: str | Path) -> None:
        """Switch the JSON-line exporter to a new path (for multi-run benchmarks)."""
        if self._file_exporter is not None:
            self._file_exporter.set_path(path)

    def init(self) -> bool:
        """Initialise OpenTelemetry provider + converter."""
        if not OTEL_AVAILABLE:
            return False
        if self._initialized:
            return True

        resource = Resource.create({
            "service.name": self.service_name,
            "mas.instrumentation.version": "1.0.0",
            "mas.plugin": "MasOtelPlugin",
        })
        provider = TracerProvider(resource=resource)

        if self.otlp_endpoint:
            _ep = self.otlp_endpoint.rstrip("/")
            if not _ep.endswith("/v1/traces"):
                _ep += "/v1/traces"
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=_ep)))

        if self.console_export:
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

        if self.file_export_path:
            json_path = Path(self.file_export_path)
            if json_path.suffix == "":
                json_path = json_path / "traces.jsonl"
            exporter = JSONLineFileSpanExporter(json_path)
            provider.add_span_processor(SimpleSpanProcessor(exporter))
            self._file_exporter = exporter

        self._provider = provider
        self.tracer = provider.get_tracer("mas-otel-plugin")
        self._converter = MasOtelConverter(
            self.tracer,
            app_name=self.service_name if self.emit_application_id else "",
        )
        self._initialized = True

        atexit.register(lambda: provider.force_flush(timeout_millis=5000))
        atexit.register(lambda: provider.shutdown())
        return True

    # ------------------------------------------------------------------
    # Hook helpers — build a native-format event dict and delegate
    # ------------------------------------------------------------------

    def _emit(self, event: Dict[str, Any]) -> None:
        """Forward a native event dict to the converter."""
        if self._converter is not None:
            self._converter.process_event(event)

    def _push_call(self, stacks: List[List[str]], parent_from_stack: bool = True) -> str:
        """Generate a new call_id, push it on the given stacks, return it."""
        cid = str(uuid.uuid4())
        parent_cid = self._call_id_stack[-1] if (parent_from_stack and self._call_id_stack) else None
        for stack in stacks:
            stack.append(cid)
        self._call_id_stack.append(cid)
        return cid, parent_cid  # type: ignore[return-value]

    def _pop_call(self, stacks: List[List[str]]) -> Optional[str]:
        """Pop the call_id from each given stack; also remove from main stack."""
        cid = None
        for stack in stacks:
            if stack:
                cid = stack.pop()
        if cid and cid in self._call_id_stack:
            self._call_id_stack.remove(cid)
        return cid

    # ------------------------------------------------------------------
    # ObservabilityPluginBase hooks
    # ------------------------------------------------------------------

    def on_pre_execution(self, data=None, **context) -> None:
        import os as _os
        import socket as _socket
        agent_id = context.get("agent_id", "unknown")
        runtime_session_id = str(context.get("session_id") or "").strip() or str(uuid.uuid4())
        cid, parent_cid = self._push_call([self._exec_call_ids])
        self._emit({
            "kind": "execution_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "agent_id": agent_id,
            "run_id": context.get("run_id", ""),
            "session_id": runtime_session_id,
            "dp_id": context.get("dp_id", ""),
            "input": str(data or ""),
            "timestamp": time.time(),
        })
        self._write_session_mapping(context=context, session_uuid=runtime_session_id)
        # Infrastructure point span
        self._emit({
            "kind": "infrastructure_info",
            "agent_id": agent_id,
            "parent_call_id": cid,
            "worker_id": _os.environ.get("HOSTNAME", _socket.gethostname()),
            "worker_pid": _os.getpid(),
            "durable_backend": context.get("durable_backend", "in_memory"),
            "timestamp": time.time(),
        })

    def _write_session_mapping(self, context: Dict[str, Any], session_uuid: str) -> None:
        """Persist session UUID ↔ runtime/experiment metadata mapping."""
        if not self.file_export_path:
            return
        export_path = Path(self.file_export_path)
        mapping_file = export_path.parent / "session_mappings.jsonl"
        task_metadata = context.get("task_metadata") or {}
        app_spec = context.get("app_spec") or {}
        mas_spec = app_spec.get("mas") if isinstance(app_spec, dict) else {}

        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "source": "otel-plugin",
            "application_id": self.service_name,
            "session_name": self.service_name,
            "session_uuid": session_uuid,
            "run_id": context.get("run_id") or "",
            "agent_id": context.get("agent_id") or "",
            "task_source": context.get("task_source") or "",
            "experiment_id": task_metadata.get("experiment_id") or task_metadata.get("experiment") or "",
            "scenario_id": task_metadata.get("scenario_id") or task_metadata.get("scenario") or "",
            "test_id": task_metadata.get("test_id") or "",
            "run_idx": task_metadata.get("run_idx") or "",
            "item_id": task_metadata.get("item_id") or "",
            "manifest": {
                "name": mas_spec.get("name") if isinstance(mas_spec, dict) else "",
                "id": mas_spec.get("id") if isinstance(mas_spec, dict) else "",
                "entry_agent": mas_spec.get("entry_agent") if isinstance(mas_spec, dict) else "",
                "version": mas_spec.get("version") if isinstance(mas_spec, dict) else "",
            },
        }
        mapping_file.parent.mkdir(parents=True, exist_ok=True)
        with self._mapping_lock:
            with open(mapping_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=True) + "\n")

    def on_post_execution(self, data=None, **context) -> None:
        cid = self._pop_call([self._exec_call_ids])
        if cid:
            output = data.get("content", "") if isinstance(data, dict) else str(data or "")
            self._emit({
                "kind": "execution_end",
                "call_id": cid,
                "status": (data.get("status") if isinstance(data, dict) else None) or context.get("status") or "success",
                "output": output,
                "timestamp": time.time(),
            })

    def on_user_output(self, data=None, **context) -> None:
        # Annotation on the current AgentCall span (if open)
        if data and self._converter and self._exec_call_ids:
            exec_cid = self._exec_call_ids[-1]
            span_info = self._converter._open_spans.get(exec_cid)
            if span_info:
                span, _ = span_info
                span.set_attribute("mas.user_output", str(data)[:2000])

    def on_post_context_assembly(self, data=None, **context) -> None:
        payload = data if isinstance(data, dict) else {}
        segments = payload.get("segments")
        if segments:
            self._emit({
                "kind": "context_assembled",
                "agent_id": context.get("agent_id", "unknown"),
                "parent_call_id": self._call_id_stack[-1] if self._call_id_stack else None,
                "segments": segments,
                "evicted_parts": payload.get("evicted_parts"),
                "timestamp": time.time(),
            })
        # Open LLMCall span
        cid, parent_cid = self._push_call([self._llm_call_ids])
        self._emit({
            "kind": "llm_call_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "agent_id": context.get("agent_id", "unknown"),
            "model": payload.get("model") or context.get("model") or "unknown",
            "messages": payload.get("messages") or context.get("messages"),
            "temperature": context.get("temperature"),
            "max_tokens": context.get("max_tokens"),
            "timestamp": time.time(),
        })

    def on_post_llm_call(self, data=None, **context) -> None:
        cid = self._pop_call([self._llm_call_ids])
        if cid:
            self._emit({
                "kind": "llm_call_end",
                "call_id": cid,
                "finish_reason": context.get("finish_reason"),
                "tokens_used": context.get("tokens_used"),
                "timestamp": time.time(),
            })

    def on_pre_tool_call(self, data=None, **context) -> None:
        cat = context.get("tool_category", "data")
        if cat == "delegation":
            self._tool_call_ids.append("__skip__")
            return
        cid, parent_cid = self._push_call([self._tool_call_ids])
        self._emit({
            "kind": "tool_call_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "agent_id": context.get("agent_id", "unknown"),
            "tool_name": context.get("tool_name", ""),
            "tool_category": cat,
            "arguments": (data or {}).get("arguments") if isinstance(data, dict) else data,
            "barrier_id": context.get("barrier_id"),
            "timestamp": time.time(),
        })

    def on_post_tool_call(self, data=None, **context) -> None:
        if self._tool_call_ids and self._tool_call_ids[-1] == "__skip__":
            self._tool_call_ids.pop()
            return
        cid = self._pop_call([self._tool_call_ids])
        if cid:
            self._emit({
                "kind": "tool_call_end",
                "call_id": cid,
                "tool_name": context.get("tool_name"),
                "result": data,
                "status": context.get("status", "success"),
                "timestamp": time.time(),
            })

    def on_pre_memory_store(self, data=None, **context) -> None:
        cid, parent_cid = self._push_call([self._memory_call_ids])
        self._emit({
            "kind": "memory_store_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "agent_id": context.get("agent_id", "unknown"),
            "memory_type": context.get("memory_type", "write"),
            "data": data,
            "timestamp": time.time(),
        })

    def on_post_memory_store(self, data=None, **context) -> None:
        cid = self._pop_call([self._memory_call_ids])
        if cid:
            self._emit({"kind": "memory_store_end", "call_id": cid,
                        "status": context.get("status", "success"), "timestamp": time.time()})

    def on_pre_memory_read(self, data=None, **context) -> None:
        cid, parent_cid = self._push_call([self._memory_call_ids])
        self._emit({
            "kind": "memory_read_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "agent_id": context.get("agent_id", "unknown"),
            "key": (data or {}).get("key") if isinstance(data, dict) else None,
            "query": (data or {}).get("query") if isinstance(data, dict) else None,
            "timestamp": time.time(),
        })

    def on_post_memory_read(self, data=None, **context) -> None:
        cid = self._pop_call([self._memory_call_ids])
        if cid:
            self._emit({"kind": "memory_read_end", "call_id": cid,
                        "status": context.get("status", "success"), "timestamp": time.time()})

    def on_pre_network_call(self, data=None, **context) -> None:
        cid, parent_cid = self._push_call([self._network_call_ids])
        self._emit({
            "kind": "network_call_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "endpoint": context.get("endpoint", ""),
            "method": context.get("method", ""),
            "timestamp": time.time(),
        })

    def on_post_network_call(self, data=None, **context) -> None:
        cid = self._pop_call([self._network_call_ids])
        if cid:
            self._emit({"kind": "network_call_end", "call_id": cid,
                        "status": context.get("status", "success"),
                        "status_code": context.get("status_code"),
                        "timestamp": time.time()})

    def on_pre_agent_communication(self, data=None, **context) -> None:
        payload = data if isinstance(data, dict) else {}
        cid, parent_cid = self._push_call([self._comm_call_ids])
        self._emit({
            "kind": "agent_communication_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "agent_id": context.get("agent_id", "unknown"),
            "message_type": payload.get("message_type") or context.get("message_type", ""),
            "source_agent_id": payload.get("source_agent_id") or context.get("source_agent_id", ""),
            "target_agent_id": payload.get("target_agent_id") or context.get("target_agent_id", ""),
            "timestamp": time.time(),
        })

    def on_post_agent_communication(self, data=None, **context) -> None:
        cid = self._pop_call([self._comm_call_ids])
        if cid:
            payload = data if isinstance(data, dict) else {}
            self._emit({"kind": "agent_communication_end", "call_id": cid,
                        "status": payload.get("status") or context.get("status", "success"),
                        "correlation_id": payload.get("correlation_id"),
                        "timestamp": time.time()})

    def on_pre_skill_execution(self, data=None, **context) -> None:
        cid, parent_cid = self._push_call([self._skill_call_ids])
        self._emit({
            "kind": "skill_execution_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "agent_id": context.get("agent_id", "unknown"),
            "skill_name": context.get("skill_name", ""),
            "input": context.get("parameters"),
            "timestamp": time.time(),
        })

    def on_post_skill_execution(self, data=None, **context) -> None:
        cid = self._pop_call([self._skill_call_ids])
        if cid:
            self._emit({"kind": "skill_execution_end", "call_id": cid,
                        "output": data, "status": context.get("status", "success"),
                        "timestamp": time.time()})

    def on_governance_event(self, data=None, **context) -> None:
        if not data or not isinstance(data, dict):
            return
        self._emit({
            "kind": "governance_event",
            "agent_id": context.get("agent_id", "unknown"),
            "parent_call_id": self._call_id_stack[-1] if self._call_id_stack else None,
            "hook": data.get("hook", ""),
            "outcome": data.get("outcome", "allowed"),
            "checks_passed": data.get("checks_passed", 0),
            "timestamp": time.time(),
        })

    def emit_governance_event(
        self,
        decision_type: str,
        *,
        policy_id: str = "",
        reason: str = "",
        denied_call_id: str = "",
        **extra,
    ) -> None:
        """Emit a detailed governance decision event as an OTel span.

        Called by governance contracts (GovernancePolicyEngine, BudgetContract,
        SandboxContract) for policy decisions: deny, allow, hitl_request, etc.
        """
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
        kind = kind_map.get(decision_type, "governance_policy")
        event = {
            "kind": kind,
            "agent_id": self.agent_id if hasattr(self, "agent_id") else "unknown",
            "parent_call_id": self._call_id_stack[-1] if self._call_id_stack else None,
            "timestamp": time.time(),
            "decision_type": decision_type,
            "policy_id": policy_id,
            "reason": reason,
        }
        if denied_call_id:
            event["denied_call_id"] = denied_call_id
        event.update(extra)
        self._emit(event)

    def on_pre_prompt_build(self, data=None, **context) -> None:
        cid, parent_cid = self._push_call([self._prompt_call_ids])
        self._emit({"kind": "prompt_build_start", "call_id": cid,
                    "parent_call_id": parent_cid, "builder": context.get("builder", ""),
                    "timestamp": time.time()})

    def on_post_prompt_build(self, data=None, **context) -> None:
        cid = self._pop_call([self._prompt_call_ids])
        if cid:
            self._emit({"kind": "prompt_build_end", "call_id": cid,
                        "status": "success", "timestamp": time.time()})

    def on_pre_agent_state_update(self, data=None, **context) -> None:
        cid, parent_cid = self._push_call([self._state_call_ids])
        self._emit({
            "kind": "state_update_start",
            "call_id": cid,
            "parent_call_id": parent_cid,
            "operation": context.get("operation", ""),
            "target": context.get("target", ""),
            "from_state": context.get("from", ""),
            "to_state": context.get("to", ""),
            "timestamp": time.time(),
        })

    def on_post_agent_state_update(self, data=None, **context) -> None:
        cid = self._pop_call([self._state_call_ids])
        if cid:
            self._emit({"kind": "state_update_end", "call_id": cid,
                        "status": context.get("status", "success"), "timestamp": time.time()})

    def on_skills_check(self, data=None, **context) -> None:
        names = context.get("names", [])
        self._emit({
            "kind": "skills_check",
            "agent_id": context.get("agent_id", "unknown"),
            "parent_call_id": self._call_id_stack[-1] if self._call_id_stack else None,
            "count": context.get("count", 0),
            "names": names,
            "timestamp": time.time(),
        })

    def on_user_input(self, data=None, **context) -> None:
        self._emit({
            "kind": "user_input",
            "agent_id": context.get("agent_id", "unknown"),
            "parent_call_id": self._call_id_stack[-1] if self._call_id_stack else None,
            "text": str(data or ""),
            "source": context.get("source", ""),
            "timestamp": time.time(),
        })

    def on_object_model_event(self, data=None, **context) -> None:
        if not data and not context:
            return
        self._emit({
            "kind": "object_model_event",
            "parent_call_id": self._call_id_stack[-1] if self._call_id_stack else None,
            "operation": context.get("operation", ""),
            "entity_type": context.get("entity_type", ""),
            "entity_id": context.get("entity_id", ""),
            "timestamp": time.time(),
        })

    # ------------------------------------------------------------------
    # Direct tracer wrappers (unchanged — don't use the converter)
    # ------------------------------------------------------------------

    def instrument_agent_call(self, func, agent_id: str, agent_spec_id: Optional[str] = None,
                               dp_id: Optional[str] = None):
        """Wrap agent.run() with an AgentCall boundary span."""
        if not self._initialized or not self.tracer:
            return func

        @wraps(func)
        def wrapper(*args, **kwargs):
            attrs: Dict[str, Any] = {
                "mas.boundary": "AgentCall",
                "mas.agent.id": agent_id,
                "mas.agent.spec.id": agent_spec_id or f"{agent_id}-spec",
            }
            if dp_id:
                attrs["mas.dp.id"] = dp_id
            with self.tracer.start_as_current_span("AgentCall", attributes=attrs) as span:
                baggage.set_baggage("mas.agent.id", agent_id)
                if agent_spec_id:
                    baggage.set_baggage("mas.agent.spec.id", agent_spec_id)
                start = time.time()
                try:
                    result = func(*args, **kwargs)
                    span.set_attribute("mas.status", "success")
                    return result
                except Exception as e:
                    span.set_attribute("mas.status", "error")
                    span.set_attribute("mas.error.type", type(e).__name__)
                    span.set_attribute("mas.error.message", str(e))
                    raise
                finally:
                    span.set_attribute("metrics.latency.ms", (time.time() - start) * 1000)
        return wrapper

    def instrument_task_call(self, func, task_id: Optional[str] = None):
        """Wrap agent.step() with a TaskCall boundary span."""
        if not self._initialized or not self.tracer:
            return func

        @wraps(func)
        def wrapper(*args, **kwargs):
            tid = task_id or f"task-{time.time_ns()}"
            with self.tracer.start_as_current_span("TaskCall", attributes={
                "mas.boundary": "TaskCall", "mas.task.id": tid,
            }) as span:
                baggage.set_baggage("mas.task.id", tid)
                start = time.time()
                try:
                    result = func(*args, **kwargs)
                    span.set_attribute("mas.status", "success")
                    return result
                except Exception as e:
                    span.set_attribute("mas.status", "error")
                    span.set_attribute("mas.error.type", type(e).__name__)
                    raise
                finally:
                    span.set_attribute("metrics.latency.ms", (time.time() - start) * 1000)
        return wrapper

    def instrument_tool_call(self, func):
        """Wrap mcp.call_tool() with a ToolCall boundary span."""
        if not self._initialized or not self.tracer:
            return func

        @wraps(func)
        def wrapper(tool_name: str, arguments: Dict[str, Any], **kwargs):
            with self.tracer.start_as_current_span("ToolCall", attributes={
                "mas.boundary": "ToolCall", "mas.tool.name": tool_name,
            }) as span:
                start = time.time()
                try:
                    result = func(tool_name, arguments, **kwargs)
                    span.set_attribute("mas.status", "success")
                    if isinstance(result, dict) and "status" in result:
                        span.set_attribute("mas.tool.result.status", result["status"])
                    return result
                except Exception as e:
                    span.set_attribute("mas.status", "error")
                    span.set_attribute("mas.error.type", type(e).__name__)
                    raise
                finally:
                    span.set_attribute("metrics.latency.ms", (time.time() - start) * 1000)
        return wrapper

    def instrument_llm_call(self, func, model: str = "unknown", **_meta):
        """Wrap an LLM completion callable with an LLMCall boundary span."""
        if not self._initialized or not self.tracer:
            return func

        @wraps(func)
        def wrapper(*args, **kwargs):
            with self.tracer.start_as_current_span("LLMCall", attributes={
                "mas.boundary": "LLMCall",
                "mas.llm.model": kwargs.get("model", model),
            }) as span:
                start = time.time()
                try:
                    result = func(*args, **kwargs)
                    span.set_attribute("mas.status", "success")
                    if hasattr(result, "usage"):
                        u = result.usage
                        for attr, field in (
                            ("metrics.token.input", "prompt_tokens"),
                            ("metrics.token.output", "completion_tokens"),
                            ("metrics.token.total", "total_tokens"),
                        ):
                            if hasattr(u, field):
                                span.set_attribute(attr, getattr(u, field))
                    return result
                except Exception as e:
                    span.set_attribute("mas.status", "error")
                    span.set_attribute("mas.error.type", type(e).__name__)
                    raise
                finally:
                    span.set_attribute("metrics.latency.ms", (time.time() - start) * 1000)
        return wrapper

    def create_session_span(self, session_id: str):
        """Return a context manager for a Session-level span."""
        if not self._initialized or not self.tracer:
            return None
        return self.tracer.start_as_current_span("Session", attributes={
            "mas.boundary": "Session", "mas.session.id": session_id,
        })

    @property
    def enabled(self) -> bool:
        return self._initialized and self.tracer is not None


# ---------------------------------------------------------------------------
# Module-level helpers (unchanged API)
# ---------------------------------------------------------------------------

def auto_instrument_runtime(runtime: Any, plugin: MasOtelPlugin) -> None:
    """Auto-instrument an AgentRuntime instance with MAS-O boundary spans."""
    if not plugin.enabled:
        return
    if hasattr(runtime, "run"):
        runtime.run = plugin.instrument_agent_call(
            runtime.run, agent_id=getattr(runtime, "agent_id", "unknown"))
    if hasattr(runtime, "step"):
        runtime.step = plugin.instrument_task_call(runtime.step)
    if hasattr(runtime, "mcp") and hasattr(runtime.mcp, "call_tool"):
        runtime.mcp.call_tool = plugin.instrument_tool_call(runtime.mcp.call_tool)


def init_mas_otel(
    service_name: str = "agent-runtime",
    otlp_endpoint: Optional[str] = None,
    console_export: bool = False,
) -> Optional[MasOtelPlugin]:
    """Convenience factory: initialise and return a MasOtelPlugin."""
    plugin = MasOtelPlugin(service_name=service_name, otlp_endpoint=otlp_endpoint,
                           console_export=console_export)
    return plugin if plugin.init() else None


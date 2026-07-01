"""ObserveSDKPlugin — OTel instrumentation with ioa_observe span conventions.

Emits OTel spans following the agntcy/observe semantic conventions
(attribute names like ``ioa_observe.entity.input``, span kinds like WORKFLOW /
AGENT / TOOL) without depending on the ``ioa_observe`` pip package.

The only hard dependency is ``opentelemetry-sdk``.  If it is not installed,
importing this module raises ImportError — the plugin simply does not exist.

Enabled via the flavour manifest::

    spec:
      observability:
        plugins: [observe-sdk]

Span hierarchy per MAS run
--------------------------
``{app_name}.workflow``  (WORKFLOW — opened / closed by entry agent only)
  └── ``{agent_id}.agent``  (AGENT — one per agent invocation)
        ├── ``agent_start_event``
        ├── ``{tool_name}.tool``   (TOOL — one per tool call)
        ├── ``LLMCall``            (one per LLM invocation)
        └── ``agent_end_event``

Agent-to-agent linking
----------------------
Consecutive AGENT spans are correlated via OTel ``Link`` objects
(``link.type="agent_handoff"``) using class-level state keyed on ``run_id``.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar, Dict, Optional

from mas.library.standard.plugins.observability.exporters import (
    JSONLineSpanExporter,
    create_multi_sink_tracer_provider,
)
from mas.runtime.contracts.base import BasePlugin
from mas.runtime.contracts.observability_contract import ObservabilityPluginBase
from opentelemetry import context as context_api
from opentelemetry import trace as trace_api
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.trace import Link, SpanContext, StatusCode, TraceFlags

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# ioa_observe semantic convention constants (just strings — no package needed)
# ---------------------------------------------------------------------------

OBSERVE_ENTITY_INPUT = "ioa_observe.entity.input"
OBSERVE_ENTITY_NAME = "ioa_observe.entity.name"
OBSERVE_ENTITY_OUTPUT = "ioa_observe.entity.output"
OBSERVE_SPAN_KIND = "ioa_observe.span.kind"

SPAN_KIND_WORKFLOW = "workflow"
SPAN_KIND_AGENT = "agent"
SPAN_KIND_LLM = "llm"
SPAN_KIND_TOOL = "tool"


def _get_tracer() -> trace_api.Tracer:
    """Return a tracer from the current global provider."""
    return trace_api.get_tracer("mas-observe-sdk")


class _L2SpanProcessor:
    """Injects L2 global attributes (application_id, session.id) on every span.

    Uses threading.local so concurrent agents on different threads each inject
    their own values without cross-contamination.  Activate per-invocation via
    :meth:`activate` before creating any spans for that run.
    """

    _state: ClassVar[threading.local] = threading.local()

    @classmethod
    def activate(cls, app_name: str, session_id: str) -> None:
        """Prime the current thread's L2 attributes for the upcoming run."""
        cls._state.app_name = app_name
        cls._state.session_id = session_id

    def on_start(self, span: Any, parent_context: Optional[Any] = None) -> None:
        app_name = getattr(self._state, "app_name", "")
        session_id = getattr(self._state, "session_id", "")
        if app_name:
            try:
                span.set_attribute("application_id", app_name)
                span.set_attribute("session.name", app_name)
            except Exception:
                pass
        if session_id:
            try:
                span.set_attribute("session.id", session_id)
            except Exception:
                pass

    def on_end(self, span: Any) -> None:
        pass

    def _on_ending(self, span: Any) -> None:
        """Compatibility hook required by newer OpenTelemetry SDK releases."""
        pass

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


class ObserveSDKPlugin(ObservabilityPluginBase, BasePlugin):
    """OTel plugin emitting spans with ioa_observe semantic conventions.

    Hard dependency: ``opentelemetry-sdk``.  No optional fallbacks.

    Args:
        app_name:       OTel ``service.name`` resource attribute.
        is_entry_agent: Opens root WORKFLOW span enclosing all AGENT spans.
        endpoint:       OTLP endpoint (e.g. ``http://localhost:4318``).
        file_export_path: Path to ``.jsonl`` file for local span export.
        pipe_path:      Named pipe (FIFO) path for streaming export.
        in_memory:      Retain spans in-process for pipeline consumption.
        trace_content:  Capture input/output attributes (default True).
        emit_routing_events: Emit routing child-spans on delegation.
        langgraph_compat_links: Add explicit Link from sub→orchestrator.
    """

    # Class-level shared state — one dict entry per run_id.
    _session_state: ClassVar[Dict[str, Dict[str, Any]]] = {}
    _session_lock: ClassVar[threading.Lock] = threading.Lock()
    _provider_initialized: ClassVar[bool] = False
    _file_exporter_instance: ClassVar[Any] = None
    _l2_processor: ClassVar[Optional["_L2SpanProcessor"]] = None
    _mapping_lock: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _get_or_create_session(cls, run_id: str) -> Dict[str, Any]:
        with cls._session_lock:
            if run_id not in cls._session_state:
                cls._session_state[run_id] = {
                    "workflow_span": None,
                    "workflow_ctx_token": None,
                    "last_span_id": None,
                    "last_trace_id": None,
                    "last_agent_name": None,
                    "orchestrator_span_id": None,
                    "orchestrator_trace_id": None,
                    "sequence": 0,
                }
            return cls._session_state[run_id]

    @classmethod
    def _remove_session(cls, run_id: str) -> None:
        with cls._session_lock:
            cls._session_state.pop(run_id, None)

    def __init__(
        self,
        app_name: str = "agent",
        is_entry_agent: bool = False,
        endpoint: Optional[str] = None,
        file_export_path: Optional[str] = None,
        pipe_path: Optional[str] = None,
        in_memory: bool = False,
        trace_content: bool = True,
        disable_batch: bool = True,
        langgraph_compat_links: bool = False,
        emit_routing_events: bool = True,
        enable_logging: bool = False,
    ) -> None:
        self._app_name = app_name
        self._is_entry_agent = is_entry_agent
        self._langgraph_compat_links = langgraph_compat_links
        self._emit_routing_events = emit_routing_events
        self._trace_content = trace_content

        # Per-invocation span state (reset in on_pre_execution).
        self._agent_span: Any = None
        self._agent_ctx_token: Any = None
        self._tool_spans: list[tuple[Any, Any]] = []
        self._llm_spans: list[tuple[Any, Any]] = []
        self._run_id: str = ""
        self._session_id: str = ""
        self._sinks: Dict[str, Any] = {}

        # --- Set up TracerProvider ---
        has_any_sink = file_export_path or pipe_path or in_memory
        has_otlp = bool(endpoint)

        if not has_any_sink and not has_otlp:
            raise ValueError(
                "[ObserveSDKPlugin] No output configured. Set at least one of: "
                "file_export_path, pipe_path, in_memory=True, or endpoint. "
                "The plugin cannot operate without an export destination."
            )

        if not ObserveSDKPlugin._provider_initialized:
            l2 = _L2SpanProcessor()
            ObserveSDKPlugin._l2_processor = l2
            if has_otlp:
                # OTLP exporter + optional file sink
                self._init_otlp_provider(app_name, endpoint, file_export_path, l2)
            else:
                # Multi-sink mode (file / pipe / memory)
                provider, sinks = create_multi_sink_tracer_provider(
                    app_name,
                    file_path=file_export_path,
                    pipe_path=pipe_path,
                    in_memory=in_memory,
                )
                provider.add_span_processor(l2)
                trace_api.set_tracer_provider(provider)
                self._sinks = sinks
                ObserveSDKPlugin._file_exporter_instance = sinks.get("file")
                logger.info(
                    "[ObserveSDKPlugin] Multi-sink export: %s", list(sinks.keys())
                )
            ObserveSDKPlugin._provider_initialized = True
        else:
            # Subsequent instance — switch file path on existing exporter
            exporter = ObserveSDKPlugin._file_exporter_instance
            if exporter is not None and file_export_path:
                out = Path(file_export_path)
                if out.suffix == "":
                    out = out / "observe_sdk_spans.jsonl"
                out.parent.mkdir(parents=True, exist_ok=True)
                exporter._path = out
                exporter._needs_truncate = True

    def _init_otlp_provider(
        self,
        service_name: str,
        endpoint: str,
        file_export_path: Optional[str],
        l2_processor: Optional["_L2SpanProcessor"] = None,
    ) -> None:
        """Set up TracerProvider with OTLP + optional file export."""
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create({"service.name": service_name})
        provider = TracerProvider(resource=resource)

        if l2_processor is not None:
            provider.add_span_processor(l2_processor)

        ep = endpoint.rstrip("/")
        if not ep.endswith("/v1/traces"):
            ep = ep + "/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=ep)))

        if file_export_path:
            out = Path(file_export_path)
            if out.suffix == "":
                out = out / "observe_sdk_spans.jsonl"
            exp = JSONLineSpanExporter(out)
            provider.add_span_processor(SimpleSpanProcessor(exp))
            ObserveSDKPlugin._file_exporter_instance = exp

        trace_api.set_tracer_provider(provider)

    # ------------------------------------------------------------------
    # Execution lifecycle
    # ------------------------------------------------------------------

    def on_pre_execution(self, data=None, **context):
        """Open WORKFLOW (entry only) + AGENT spans."""
        agent_id = context.get("agent_id", "unknown")
        run_id = context.get("run_id", "")
        self._run_id = run_id
        runtime_session_id = str(context.get("session_id") or "").strip()
        self._session_id = runtime_session_id or str(uuid.uuid4())
        _L2SpanProcessor.activate(self._app_name, self._session_id)
        self._write_session_mapping(context=context)

        # Defensively close stale span from previous run.
        self._close_agent_span(output=None, success=True, agent_id=agent_id)

        tracer = _get_tracer()
        session = self._get_or_create_session(run_id)

        # ── 1. WORKFLOW span (entry agent only) ──────────────────────
        if self._is_entry_agent and session["workflow_span"] is None:
            wf_span = tracer.start_span(f"{self._app_name}.workflow")
            wf_token = context_api.attach(trace_api.set_span_in_context(wf_span))
            wf_span.set_attribute("mas.boundary", "Workflow")
            wf_span.set_attribute(OBSERVE_SPAN_KIND, SPAN_KIND_WORKFLOW)
            wf_span.set_attribute(OBSERVE_ENTITY_NAME, self._app_name)
            wf_span.set_attribute("application_id", self._app_name)
            session["workflow_span"] = wf_span
            session["workflow_ctx_token"] = wf_token

        # ── 2. AGENT span (with optional Link to previous agent) ─────
        links = self._build_agent_links(session)

        agent_span = tracer.start_span(f"{agent_id}.agent", links=links or None)
        self._agent_span = agent_span
        self._agent_ctx_token = context_api.attach(
            trace_api.set_span_in_context(agent_span)
        )

        # Sequence tracking
        sequence = session["sequence"] + 1
        session["sequence"] = sequence

        # Store orchestrator span context for langgraph_compat_links.
        if self._is_entry_agent and session.get("orchestrator_span_id") is None:
            try:
                sc = agent_span.get_span_context()
                session["orchestrator_span_id"] = format(sc.span_id, "016x")
                session["orchestrator_trace_id"] = format(sc.trace_id, "032x")
            except Exception:
                pass

        # Set standard attributes
        agent_span.set_attribute(OBSERVE_SPAN_KIND, SPAN_KIND_AGENT)
        agent_span.set_attribute(OBSERVE_ENTITY_NAME, agent_id)
        agent_span.set_attribute("mas.boundary", "AgentCall")
        agent_span.set_attribute("mas.agent.id", agent_id)
        agent_span.set_attribute("application_id", self._app_name)
        agent_span.set_attribute("agent_chain_start_time", time.time())
        agent_span.set_attribute("ioa_observe.agent.sequence", sequence)
        prev_agent_name = session.get("last_agent_name")
        if prev_agent_name:
            agent_span.set_attribute("ioa_observe.agent.previous", prev_agent_name)

        # S1 + S2 — self-describing graph IDs
        self._set_call_ids(agent_span, context)

        # Capture initial prompt
        if self._trace_content:
            state = data.get("state") if isinstance(data, dict) else None
            if state is not None and hasattr(state, "input_prompt") and state.input_prompt:
                try:
                    agent_span.set_attribute(
                        OBSERVE_ENTITY_INPUT,
                        json.dumps({"input": state.input_prompt[:2000]}, ensure_ascii=False),
                    )
                except Exception:
                    pass

        # ── 3. agent_start_event child span ──────────────────────────
        try:
            with tracer.start_as_current_span(
                "agent_start_event",
                context=trace_api.set_span_in_context(agent_span),
            ) as start_span:
                start_span.set_attribute("mas.boundary", "AgentLifecycle")
                start_span.set_attribute("mas.agent.id", agent_id)
                start_span.add_event(
                    "agent_start_event",
                    {"agent_name": agent_id, "description": "", "type": "agent"},
                )
        except Exception:
            pass

        # ── 4. Worker boundary span ─────────────────────────────────
        try:
            import os as _os
            import socket as _socket
            with tracer.start_as_current_span(
                "Worker",
                context=trace_api.set_span_in_context(agent_span),
            ) as worker_span:
                worker_span.set_attribute("mas.boundary", "Worker")
                worker_span.set_attribute("mas.agent.id", agent_id)
                worker_span.set_attribute("mas.worker.id", _os.environ.get("HOSTNAME", _socket.gethostname()))
                worker_span.set_attribute("mas.worker.pid", _os.getpid())
                worker_span.set_status(StatusCode.OK)
        except Exception:
            pass

    def _write_session_mapping(self, context: Dict[str, Any]) -> None:
        """Persist session UUID ↔ runtime/experiment metadata mapping."""
        exporter = ObserveSDKPlugin._file_exporter_instance
        path_obj = getattr(exporter, "_path", None) if exporter is not None else None
        if not path_obj:
            return

        mapping_file = Path(path_obj).parent / "session_mappings.jsonl"
        task_metadata = context.get("task_metadata") or {}
        app_spec = context.get("app_spec") or {}
        mas_spec = app_spec.get("mas") if isinstance(app_spec, dict) else {}

        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "source": "observe-sdk",
            "application_id": self._app_name,
            "session_name": self._app_name,
            "session_uuid": self._session_id,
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
        with ObserveSDKPlugin._mapping_lock:
            with open(mapping_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=True) + "\n")

    def on_post_execution(self, data=None, **context):
        """Close AGENT span + WORKFLOW span (entry agent)."""
        agent_id = context.get("agent_id", "unknown")
        run_id = context.get("run_id", self._run_id)
        success = True
        output = None

        if isinstance(data, dict):
            success = data.get("status", "ok") != "error"
            output = data.get("content") or data.get("output")

        self._close_agent_span(output=output, success=success, agent_id=agent_id)

        # Close WORKFLOW span (entry agent, end of MAS run)
        if self._is_entry_agent:
            session = self._get_or_create_session(run_id)
            wf_span = session.get("workflow_span")
            if wf_span is not None:
                try:
                    if self._trace_content and output:
                        wf_span.set_attribute(
                            OBSERVE_ENTITY_OUTPUT,
                            json.dumps({"output": output[:2000]}, ensure_ascii=False),
                        )
                    wf_span.set_status(StatusCode.OK if success else StatusCode.ERROR)
                    wf_span.end()
                except Exception:
                    pass
                finally:
                    wf_token = session.get("workflow_ctx_token")
                    if wf_token is not None:
                        try:
                            context_api.detach(wf_token)
                        except Exception:
                            pass
                    session["workflow_span"] = None
                    session["workflow_ctx_token"] = None
            self._remove_session(run_id)

    # ------------------------------------------------------------------
    # Routing — delegation topology
    # ------------------------------------------------------------------

    def on_pre_agent_communication(self, data=None, **context):
        """Emit a routing child-span when the orchestrator delegates."""
        if not self._emit_routing_events:
            return
        data = data or {}
        if data.get("message_type") != "delegation":
            return
        if self._agent_span is None:
            return

        source_id = data.get("source_agent_id", "unknown")
        target_id = data.get("target_agent_id", "unknown")
        tracer = _get_tracer()
        try:
            with tracer.start_as_current_span(
                f"{source_id}.routing",
                context=trace_api.set_span_in_context(self._agent_span),
            ) as routing_span:
                routing_span.set_attribute("mas.boundary", "Routing")
                routing_span.set_attribute(OBSERVE_SPAN_KIND, "routing")
                routing_span.set_attribute("routing.from_agent", source_id)
                routing_span.set_attribute("routing.to_agent", target_id)
                routing_span.set_attribute("routing.correlation_id", data.get("correlation_id", ""))
                if self._trace_content:
                    task = data.get("task", "")
                    task_str = str(task)[:500] if task else ""
                    if task_str:
                        routing_span.set_attribute(
                            OBSERVE_ENTITY_INPUT,
                            json.dumps({"task": task_str}, ensure_ascii=False),
                        )
                routing_span.add_event(
                    "routing_decision",
                    {"from_agent": source_id, "to_agent": target_id},
                )
                routing_span.set_status(StatusCode.OK)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] routing span error: %s", exc)

    def on_user_output(self, data=None, **context):
        """Capture output on the agent span + emit CallAnnotation boundary."""
        if self._agent_span is None:
            return
        if data is not None and self._trace_content:
            try:
                self._agent_span.set_attribute(
                    OBSERVE_ENTITY_OUTPUT,
                    json.dumps({"output": str(data)[:2000]}, ensure_ascii=False),
                )
            except Exception:
                pass
        # CallAnnotation boundary span
        if data is not None:
            try:
                tracer = _get_tracer()
                with tracer.start_as_current_span(
                    "CallAnnotation",
                    context=trace_api.set_span_in_context(self._agent_span),
                ) as ann_span:
                    ann_span.set_attribute("mas.boundary", "CallAnnotation")
                    ann_span.set_attribute("mas.annotation.kind", "user_output")
                    ann_span.set_attribute("mas.annotation.content", str(data)[:2000])
                    ann_span.set_attribute("mas.agent.id", context.get("agent_id", "unknown"))
                    ann_span.set_status(StatusCode.OK)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # LLM calls
    # ------------------------------------------------------------------

    def on_post_llm_call(self, data=None, **context):
        """Close LLMCall span and enrich with response metadata."""
        if self._agent_span is None:
            return
        data = data or {}

        if self._llm_spans:
            try:
                llm_span, llm_token = self._llm_spans.pop()
                if data.get("model"):
                    llm_span.set_attribute("mas.llm.model", str(data["model"]))
                usage = data.get("usage")
                if isinstance(usage, dict):
                    for k, v in usage.items():
                        if isinstance(v, (int, float)):
                            llm_span.set_attribute(f"mas.llm.usage.{k}", v)
                if self._trace_content:
                    output_str = json.dumps(
                        {
                            "content": data.get("content"),
                            "tool_calls": data.get("tool_calls"),
                            "usage": usage,
                        },
                        ensure_ascii=False,
                        default=str,
                    )[:20000]
                    llm_span.set_attribute(OBSERVE_ENTITY_OUTPUT, output_str)
                    llm_span.set_attribute("mas.llm.output", output_str)
                llm_span.set_status(StatusCode.OK)
                llm_span.end()
                context_api.detach(llm_token)
            except Exception as exc:
                logger.debug("[ObserveSDKPlugin] on_post_llm_call close: %s", exc)
        else:
            # Fallback: point-in-time span
            try:
                tracer = _get_tracer()
                with tracer.start_as_current_span(
                    "LLMCall",
                    context=trace_api.set_span_in_context(self._agent_span),
                ) as llm_span:
                    llm_span.set_attribute(OBSERVE_SPAN_KIND, SPAN_KIND_LLM)
                    llm_span.set_attribute(OBSERVE_ENTITY_NAME, "LLMCall")
                    llm_span.set_attribute("mas.boundary", "LLMCall")
                    llm_span.set_attribute("mas.agent.id", context.get("agent_id", "unknown"))
                    llm_span.set_attribute("mas.llm.model", str(data.get("model", "unknown")))
                    usage = data.get("usage")
                    if isinstance(usage, dict):
                        for k, v in usage.items():
                            if isinstance(v, (int, float)):
                                llm_span.set_attribute(f"mas.llm.usage.{k}", v)
                    if self._trace_content:
                        output_str = json.dumps(
                            {
                                "content": data.get("content"),
                                "tool_calls": data.get("tool_calls"),
                                "usage": usage,
                            },
                            ensure_ascii=False,
                            default=str,
                        )[:20000]
                        llm_span.set_attribute(OBSERVE_ENTITY_OUTPUT, output_str)
                        llm_span.set_attribute("mas.llm.output", output_str)
                    llm_span.set_status(StatusCode.OK)
            except Exception as exc:
                logger.debug("[ObserveSDKPlugin] on_post_llm_call fallback: %s", exc)

        # Event on agent span
        try:
            attrs: dict = {"mas.llm.hook": "post"}
            if data.get("model"):
                attrs["mas.llm.model"] = str(data["model"])
            usage = data.get("usage")
            if isinstance(usage, dict):
                for k, v in usage.items():
                    if isinstance(v, (int, float)):
                        attrs[f"mas.llm.usage.{k}"] = v
            self._agent_span.add_event("llm_call_post", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Tool lifecycle
    # ------------------------------------------------------------------

    def on_pre_tool_call(self, data=None, **context):
        """Open a TOOL span as child of the current AGENT span."""
        tool_name = context.get("tool_name", "unknown")
        tracer = _get_tracer()

        span = tracer.start_span(f"{tool_name}.tool")
        token = context_api.attach(trace_api.set_span_in_context(span))
        self._tool_spans.append((span, token))

        span.set_attribute(OBSERVE_SPAN_KIND, SPAN_KIND_TOOL)
        span.set_attribute(OBSERVE_ENTITY_NAME, tool_name)
        span.set_attribute("mas.boundary", "ToolCall")
        span.set_attribute("mas.tool.name", tool_name)
        span.set_attribute("mas.agent.id", context.get("agent_id", "unknown"))

        # S1 + S2 on TOOL span
        try:
            sc = span.get_span_context()
            if sc and sc.span_id:
                span.set_attribute("ioa_observe.call_id", str(uuid.UUID(int=sc.span_id)))
            if self._agent_span is not None:
                agent_sc = self._agent_span.get_span_context()
                if agent_sc and agent_sc.span_id:
                    span.set_attribute("ioa_observe.parent_call_id",
                                       str(uuid.UUID(int=agent_sc.span_id)))
        except Exception:
            pass

        if self._trace_content:
            arguments = data.get("arguments") if isinstance(data, dict) else None
            if arguments is not None:
                try:
                    input_str = json.dumps(arguments, ensure_ascii=False)[:2000]
                    span.set_attribute(OBSERVE_ENTITY_INPUT, input_str)
                    span.set_attribute("mas.tool.input", input_str)
                except Exception:
                    pass

    def on_post_tool_call(self, data=None, **context):
        """Close the TOOL span."""
        if not self._tool_spans:
            return

        span, token = self._tool_spans.pop()
        try:
            result = data.get("result") if isinstance(data, dict) else data
            if result is not None and self._trace_content:
                try:
                    output_str = json.dumps(result, ensure_ascii=False, default=str)[:2000]
                    span.set_attribute(OBSERVE_ENTITY_OUTPUT, output_str)
                    span.set_attribute("mas.tool.output", output_str)
                except Exception:
                    pass
            if isinstance(result, dict) and result.get("status") == "error":
                span.set_status(StatusCode.ERROR)
            else:
                span.set_status(StatusCode.OK)
        finally:
            span.end()
            context_api.detach(token)

    # ------------------------------------------------------------------
    # Governance
    # ------------------------------------------------------------------

    def emit_governance_event(
        self,
        decision_type: str,
        *,
        policy_id: str = "",
        reason: str = "",
        denied_call_id: str = "",
        **extra,
    ) -> None:
        """Emit governance decision as OTel event on the agent span."""
        if self._agent_span is None:
            return
        try:
            attrs: dict = {
                "governance.decision_type": decision_type,
                "governance.policy_id": policy_id,
                "governance.reason": reason[:500] if reason else "",
            }
            if denied_call_id:
                attrs["governance.denied_call_id"] = denied_call_id
            attrs.update({f"governance.{k}": str(v) for k, v in extra.items()})
            self._agent_span.add_event("governance_event", attrs)
            self._agent_span.set_attribute("ioa_observe.governance.decision_type", decision_type)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] emit_governance_event: %s", exc)

    def on_governance_event(self, data=None, **context):
        """Emit GovernanceEvent boundary span."""
        if self._agent_span is None or not data or not isinstance(data, dict):
            return
        try:
            tracer = _get_tracer()
            with tracer.start_as_current_span(
                "GovernanceEvent",
                context=trace_api.set_span_in_context(self._agent_span),
            ) as gov_span:
                gov_span.set_attribute("mas.boundary", "GovernanceEvent")
                gov_span.set_attribute("mas.governance.kind", data.get("kind", "governance_checked"))
                gov_span.set_attribute("mas.governance.hook", data.get("hook", ""))
                gov_span.set_attribute("mas.governance.outcome", data.get("outcome", "allowed"))
                gov_span.set_attribute("mas.governance.checks_passed", data.get("checks_passed", 0))
                gov_span.set_status(StatusCode.OK)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_governance_event: %s", exc)

    # ------------------------------------------------------------------
    # Memory lifecycle
    # ------------------------------------------------------------------

    def on_pre_memory_store(self, data=None, **context):
        """Open a memory_store span."""
        if self._agent_span is None:
            return
        data = data or {}
        try:
            tracer = _get_tracer()
            span = tracer.start_span(
                "memory_store",
                context=trace_api.set_span_in_context(self._agent_span),
            )
            token = context_api.attach(trace_api.set_span_in_context(span))
            self._tool_spans.append((span, token))
            span.set_attribute(OBSERVE_SPAN_KIND, "memory")
            span.set_attribute("mas.memory.operation", "store")
            if data.get("memory_type"):
                span.set_attribute("mas.memory.type", str(data["memory_type"]))
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_pre_memory_store: %s", exc)

    def on_post_memory_store(self, data=None, **context):
        """Close memory_store span."""
        if not self._tool_spans:
            return
        try:
            span, token = self._tool_spans.pop()
            span.set_status(StatusCode.OK)
            span.end()
            context_api.detach(token)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_post_memory_store: %s", exc)

    def on_pre_memory_read(self, data=None, **context):
        """Open a memory_read span."""
        if self._agent_span is None:
            return
        data = data or {}
        try:
            tracer = _get_tracer()
            span = tracer.start_span(
                "memory_read",
                context=trace_api.set_span_in_context(self._agent_span),
            )
            token = context_api.attach(trace_api.set_span_in_context(span))
            self._tool_spans.append((span, token))
            span.set_attribute(OBSERVE_SPAN_KIND, "memory")
            span.set_attribute("mas.memory.operation", "read")
            if data.get("memory_type"):
                span.set_attribute("mas.memory.type", str(data["memory_type"]))
            if self._trace_content and data.get("query"):
                span.set_attribute(OBSERVE_ENTITY_INPUT, str(data["query"])[:500])
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_pre_memory_read: %s", exc)

    def on_post_memory_read(self, data=None, **context):
        """Close memory_read span."""
        if not self._tool_spans:
            return
        data = data or {}
        try:
            span, token = self._tool_spans.pop()
            results = data.get("results")
            if isinstance(results, list):
                span.set_attribute("mas.memory.result_count", len(results))
            span.set_status(StatusCode.OK)
            span.end()
            context_api.detach(token)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_post_memory_read: %s", exc)

    # ------------------------------------------------------------------
    # Network / external API calls
    # ------------------------------------------------------------------

    def on_pre_network_call(self, data=None, **context):
        if self._agent_span is None:
            return
        data = data or {}
        try:
            tracer = _get_tracer()
            span = tracer.start_span(
                "network_call",
                context=trace_api.set_span_in_context(self._agent_span),
            )
            token = context_api.attach(trace_api.set_span_in_context(span))
            self._tool_spans.append((span, token))
            span.set_attribute(OBSERVE_SPAN_KIND, "network")
            span.set_attribute("mas.network.url", str(data.get("url", "external"))[:200])
            span.set_attribute("mas.network.method", data.get("method", "GET"))
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_pre_network_call: %s", exc)

    def on_post_network_call(self, data=None, **context):
        if not self._tool_spans:
            return
        data = data or {}
        try:
            span, token = self._tool_spans.pop()
            status_code = data.get("status_code")
            if status_code:
                span.set_attribute("mas.network.status_code", int(status_code))
            success = data.get("success", True)
            span.set_status(StatusCode.OK if success else StatusCode.ERROR)
            span.end()
            context_api.detach(token)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_post_network_call: %s", exc)

    # ------------------------------------------------------------------
    # Skill execution
    # ------------------------------------------------------------------

    def on_pre_skill_execution(self, data=None, **context):
        if self._agent_span is None:
            return
        data = data or {}
        try:
            skill_name = data.get("skill_name", context.get("skill_name", "unknown"))
            tracer = _get_tracer()
            span = tracer.start_span(
                f"{skill_name}.skill",
                context=trace_api.set_span_in_context(self._agent_span),
            )
            token = context_api.attach(trace_api.set_span_in_context(span))
            self._tool_spans.append((span, token))
            span.set_attribute(OBSERVE_SPAN_KIND, "skill")
            span.set_attribute(OBSERVE_ENTITY_NAME, skill_name)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_pre_skill_execution: %s", exc)

    def on_post_skill_execution(self, data=None, **context):
        if not self._tool_spans:
            return
        try:
            span, token = self._tool_spans.pop()
            span.set_status(StatusCode.OK)
            span.end()
            context_api.detach(token)
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] on_post_skill_execution: %s", exc)

    # ------------------------------------------------------------------
    # Agent state updates
    # ------------------------------------------------------------------

    def on_pre_agent_state_update(self, data=None, **context):
        if self._agent_span is None:
            return
        data = data or {}
        try:
            attrs = {"mas.state.operation": "update"}
            if data.get("field"):
                attrs["mas.state.field"] = str(data["field"])
            self._agent_span.add_event("state_update_start", attrs)
        except Exception:
            pass

    def on_post_agent_state_update(self, data=None, **context):
        if self._agent_span is None:
            return
        try:
            self._agent_span.add_event("state_update_end", {})
        except Exception:
            pass

    # ------------------------------------------------------------------
    # User input
    # ------------------------------------------------------------------

    def on_user_input(self, data=None, **context):
        if self._agent_span is None:
            return
        if data is not None and self._trace_content:
            try:
                self._agent_span.add_event("user_input", {"mas.user.input": str(data)[:2000]})
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Context contribution (L4 provenance)
    # ------------------------------------------------------------------

    def emit_context_contribution(
        self,
        source: str,
        mechanism: str,
        *,
        content_preview: str = "",
        token_count: int = 0,
        **extra,
    ) -> None:
        if self._agent_span is None:
            return
        try:
            attrs: dict = {
                "mas.context.source": source,
                "mas.context.mechanism": mechanism,
            }
            if token_count:
                attrs["mas.context.token_count"] = token_count
            if content_preview and self._trace_content:
                attrs["mas.context.preview"] = content_preview[:200]
            attrs.update({f"mas.context.{k}": str(v) for k, v in extra.items()})
            self._agent_span.add_event("context_contribution", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Parallel group topology (L5)
    # ------------------------------------------------------------------

    def emit_parallel_group(
        self,
        group_id: str,
        phase: str,
        *,
        agent_ids: Optional[list] = None,
        **extra,
    ) -> None:
        if self._agent_span is None:
            return
        try:
            attrs: dict = {
                "mas.parallel.group_id": group_id,
                "mas.parallel.phase": phase,
            }
            if agent_ids:
                attrs["mas.parallel.agent_ids"] = ",".join(str(a) for a in agent_ids)
            attrs.update({f"mas.parallel.{k}": str(v) for k, v in extra.items()})
            self._agent_span.add_event(f"parallel_group_{phase}", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Context management (L4/L5)
    # ------------------------------------------------------------------

    def emit_context_management(
        self,
        operation: str,
        *,
        details: Optional[dict] = None,
        **extra,
    ) -> None:
        if self._agent_span is None:
            return
        try:
            attrs: dict = {"mas.context_mgmt.operation": operation}
            if details:
                for k, v in details.items():
                    attrs[f"mas.context_mgmt.{k}"] = str(v)
            attrs.update({f"mas.context_mgmt.{k}": str(v) for k, v in extra.items()})
            self._agent_span.add_event("context_management", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Context assembly
    # ------------------------------------------------------------------

    def on_post_context_assembly(self, data=None, **context):
        """Emit context assembly telemetry + open LLMCall span."""
        if self._agent_span is None:
            return
        data = data or {}
        if not isinstance(data, dict):
            return

        segments = data.get("segments")
        evicted_parts = data.get("evicted_parts")
        summarized_turns = data.get("summarized_turns", 0)
        compaction_meta = data.get("compaction_metadata")

        # ── 1. context_assembled event ───────────────────────────────
        if segments:
            try:
                total_tokens = sum(s.get("tokens") or 0 for s in segments)
                role_tokens: dict = {}
                for seg in segments:
                    role = seg.get("role", "unknown")
                    role_tokens[role] = role_tokens.get(role, 0) + (seg.get("tokens") or 0)
                attrs: dict = {
                    "mas.context.total_tokens": total_tokens,
                    "mas.context.segment_count": len(segments),
                }
                for role, tok in role_tokens.items():
                    attrs[f"mas.context.tokens.{role}"] = tok
                if context.get("design_pattern_id"):
                    attrs["mas.dp.id"] = str(context["design_pattern_id"])
                if context.get("cycle"):
                    attrs["mas.cycle"] = int(context["cycle"])
                self._agent_span.add_event("context_assembled", attrs)
            except Exception:
                pass

        # ── 2. Compaction event ──────────────────────────────────────
        if compaction_meta is not None and not getattr(compaction_meta, "skipped", True):
            try:
                c_attrs = {
                    "mas.compaction.total_messages": getattr(compaction_meta, "total_messages", 0),
                    "mas.compaction.compressed_count": getattr(compaction_meta, "compressed_count", 0),
                    "mas.compaction.tokens_before": getattr(compaction_meta, "tokens_before", 0),
                    "mas.compaction.tokens_after": getattr(compaction_meta, "tokens_after", 0),
                }
                self._agent_span.add_event("compaction", c_attrs)
            except Exception:
                pass

        # ── 3. Per-actor processing_call child spans ─────────────────
        if segments:
            try:
                from collections import defaultdict as _defaultdict
                actor_groups: dict = _defaultdict(list)
                for seg in segments:
                    prov = seg.get("provenance") or {}
                    actor = prov.get("actor") or seg.get("source", "unknown")
                    actor_groups[actor].append(seg)

                tracer = _get_tracer()
                for actor, segs in actor_groups.items():
                    n = len(segs)
                    tokens = sum(s.get("tokens") or 0 for s in segs)
                    source_types = {
                        (s.get("provenance") or {}).get("source_type", "")
                        for s in segs
                    }
                    processing_type = (
                        source_types.pop() if len(source_types) == 1
                        else "context_injection"
                    )
                    with tracer.start_as_current_span(
                        f"{actor}.processing",
                        context=trace_api.set_span_in_context(self._agent_span),
                    ) as pc_span:
                        pc_span.set_attribute(OBSERVE_SPAN_KIND, "processing")
                        pc_span.set_attribute(OBSERVE_ENTITY_NAME, actor)
                        pc_span.set_attribute("mas.processing.type", processing_type)
                        pc_span.set_attribute("mas.processing.parts_count", n)
                        pc_span.set_attribute("mas.processing.tokens", tokens)
                        pc_span.set_status(StatusCode.OK)
            except Exception:
                pass

        # ── 4. Eviction / paging spans ───────────────────────────────
        if evicted_parts:
            try:
                tracer = _get_tracer()
                n_evicted = len(evicted_parts)
                evicted_tokens = sum(p.get("tokens") or 0 for p in evicted_parts)
                with tracer.start_as_current_span(
                    "context_manager.compression",
                    context=trace_api.set_span_in_context(self._agent_span),
                ) as ev_span:
                    ev_span.set_attribute(OBSERVE_SPAN_KIND, "processing")
                    ev_span.set_attribute("mas.processing.type", "context_compression")
                    ev_span.set_attribute("mas.processing.evicted_count", n_evicted)
                    ev_span.set_attribute("mas.processing.evicted_tokens", evicted_tokens)
                    ev_span.set_status(StatusCode.OK)
            except Exception:
                pass

        if summarized_turns and summarized_turns > 0:
            try:
                tracer = _get_tracer()
                with tracer.start_as_current_span(
                    "context_manager.paging",
                    context=trace_api.set_span_in_context(self._agent_span),
                ) as pg_span:
                    pg_span.set_attribute(OBSERVE_SPAN_KIND, "processing")
                    pg_span.set_attribute("mas.processing.type", "context_paging")
                    pg_span.set_attribute("mas.processing.summarized_turns", summarized_turns)
                    pg_span.set_status(StatusCode.OK)
            except Exception:
                pass

        # ── 4b. Per-segment ContextContribution spans ────────────────
        if segments:
            try:
                tracer = _get_tracer()
                for seg in segments:
                    prov = seg.get("provenance") or {}
                    with tracer.start_as_current_span(
                        "ContextContribution",
                        context=trace_api.set_span_in_context(self._agent_span),
                    ) as cc_span:
                        cc_span.set_attribute("mas.boundary", "ContextContribution")
                        cc_span.set_attribute("mas.context.part_id", seg.get("part_id", ""))
                        cc_span.set_attribute("mas.context.source", seg.get("source", ""))
                        cc_span.set_attribute("mas.context.section_id", seg.get("section_id", ""))
                        cc_span.set_attribute("mas.context.source_type", prov.get("source_type", "unknown"))
                        cc_span.set_attribute("mas.context.access_mechanism", prov.get("access_mechanism", "inject"))
                        cc_span.set_attribute("mas.context.cause", prov.get("cause", "context_manager"))
                        cc_span.set_attribute("mas.context.cause_type", prov.get("cause_type", "deterministic"))
                        cc_span.set_attribute("mas.context.token_estimate", seg.get("tokens") or 0)
                        cc_span.set_attribute("mas.context.retained", True)
                        cc_span.set_attribute("mas.context.actor", prov.get("actor") or seg.get("source", "unknown"))
                        cc_span.set_status(StatusCode.OK)
            except Exception:
                pass

        # Evicted parts → retained=false ContextContribution spans
        if evicted_parts:
            try:
                tracer = _get_tracer()
                for evicted in evicted_parts:
                    prov = evicted.get("provenance") or {}
                    with tracer.start_as_current_span(
                        "ContextContribution",
                        context=trace_api.set_span_in_context(self._agent_span),
                    ) as cc_span:
                        cc_span.set_attribute("mas.boundary", "ContextContribution")
                        cc_span.set_attribute("mas.context.part_id", evicted.get("part_id", ""))
                        cc_span.set_attribute("mas.context.source", evicted.get("source", ""))
                        cc_span.set_attribute("mas.context.section_id", evicted.get("section_id", ""))
                        cc_span.set_attribute("mas.context.source_type", prov.get("source_type", "unknown"))
                        cc_span.set_attribute("mas.context.access_mechanism", prov.get("access_mechanism", "inject"))
                        cc_span.set_attribute("mas.context.cause", prov.get("cause", "context_manager"))
                        cc_span.set_attribute("mas.context.cause_type", prov.get("cause_type", "deterministic"))
                        cc_span.set_attribute("mas.context.token_estimate", evicted.get("tokens") or 0)
                        cc_span.set_attribute("mas.context.retained", False)
                        cc_span.set_status(StatusCode.OK)
            except Exception:
                pass

        # ── 5. Open LLMCall boundary span (closed in on_post_llm_call) ──
        try:
            tracer = _get_tracer()
            model = data.get("model") or context.get("model") or "unknown"
            llm_span = tracer.start_span(
                "LLMCall",
                context=trace_api.set_span_in_context(self._agent_span),
            )
            llm_token = context_api.attach(trace_api.set_span_in_context(llm_span))
            llm_span.set_attribute(OBSERVE_SPAN_KIND, SPAN_KIND_LLM)
            llm_span.set_attribute(OBSERVE_ENTITY_NAME, "LLMCall")
            llm_span.set_attribute("mas.boundary", "LLMCall")
            llm_span.set_attribute("mas.agent.id", context.get("agent_id", "unknown"))
            llm_span.set_attribute("mas.llm.model", str(model))
            messages = data.get("messages")
            if messages and self._trace_content:
                msg_count = len(messages) if isinstance(messages, list) else 0
                llm_span.set_attribute("mas.llm.message_count", msg_count)
                input_str = json.dumps(
                    {"messages": messages, "model": model},
                    ensure_ascii=False,
                    default=str,
                )[:20000]
                llm_span.set_attribute(OBSERVE_ENTITY_INPUT, input_str)
                llm_span.set_attribute("mas.llm.input", input_str)
            self._llm_spans.append((llm_span, llm_token))
        except Exception as exc:
            logger.debug("[ObserveSDKPlugin] LLMCall span open: %s", exc)

    # ------------------------------------------------------------------
    # Post agent communication
    # ------------------------------------------------------------------

    def on_post_agent_communication(self, data=None, **context):
        if self._agent_span is None:
            return
        data = data or {}
        try:
            attrs: dict = {"mas.comm.hook": "post"}
            if data.get("source_agent_id"):
                attrs["mas.comm.source"] = str(data["source_agent_id"])
            if data.get("target_agent_id"):
                attrs["mas.comm.target"] = str(data["target_agent_id"])
            if data.get("status"):
                attrs["mas.comm.status"] = str(data["status"])
            if data.get("latency_ms"):
                attrs["mas.comm.latency_ms"] = float(data["latency_ms"])
            self._agent_span.add_event("agent_communication_end", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Object model event
    # ------------------------------------------------------------------

    def on_object_model_event(self, data=None, **context):
        if self._agent_span is None:
            return
        data = data or {}
        try:
            attrs: dict = {"mas.object_model.event": "mutation"}
            if data.get("operation"):
                attrs["mas.object_model.operation"] = str(data["operation"])
            if data.get("entity_type"):
                attrs["mas.object_model.entity_type"] = str(data["entity_type"])
            if data.get("entity_id"):
                attrs["mas.object_model.entity_id"] = str(data["entity_id"])
            self._agent_span.add_event("object_model_event", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Skills check
    # ------------------------------------------------------------------

    def on_skills_check(self, data=None, **context):
        if self._agent_span is None:
            return
        data = data or {}
        try:
            attrs: dict = {"mas.skills.hook": "check"}
            skills = data.get("available_skills")
            if isinstance(skills, list):
                attrs["mas.skills.count"] = len(skills)
                attrs["mas.skills.names"] = ",".join(str(s) for s in skills[:20])
            self._agent_span.add_event("skills_check", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Prompt build lifecycle
    # ------------------------------------------------------------------

    def on_pre_prompt_build(self, data=None, **context):
        if self._agent_span is None:
            return
        try:
            self._agent_span.add_event("prompt_build_start", {})
        except Exception:
            pass

    def on_post_prompt_build(self, data=None, **context):
        if self._agent_span is None:
            return
        data = data or {}
        try:
            attrs: dict = {}
            if data.get("message_count"):
                attrs["mas.prompt.message_count"] = int(data["message_count"])
            if data.get("total_tokens"):
                attrs["mas.prompt.total_tokens"] = int(data["total_tokens"])
            self._agent_span.add_event("prompt_build_end", attrs)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_agent_links(self, session: Dict[str, Any]) -> list:
        """Build OTel Links for agent handoff and orchestrator back-link."""
        links = []
        prev_span_id = session.get("last_span_id")
        prev_trace_id = session.get("last_trace_id")
        prev_agent_name = session.get("last_agent_name")

        if prev_span_id and prev_trace_id:
            try:
                link_ctx = SpanContext(
                    trace_id=int(prev_trace_id, 16),
                    span_id=int(prev_span_id, 16),
                    is_remote=False,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                )
                links.append(Link(
                    context=link_ctx,
                    attributes={
                        "link.type": "agent_handoff",
                        "link.from_agent": prev_agent_name or "unknown",
                    },
                ))
            except Exception:
                pass

        # langgraph_compat_links: explicit Link from sub→orchestrator
        if self._langgraph_compat_links and not self._is_entry_agent:
            orch_span_id = session.get("orchestrator_span_id")
            orch_trace_id = session.get("orchestrator_trace_id")
            if orch_span_id and orch_trace_id:
                try:
                    orch_ctx = SpanContext(
                        trace_id=int(orch_trace_id, 16),
                        span_id=int(orch_span_id, 16),
                        is_remote=False,
                        trace_flags=TraceFlags(TraceFlags.SAMPLED),
                    )
                    links.append(Link(
                        context=orch_ctx,
                        attributes={
                            "link.type": "orchestrator_invoked",
                            "link.from_agent": "orchestrator",
                        },
                    ))
                except Exception:
                    pass

        return links

    def _set_call_ids(self, span: Any, context: dict) -> None:
        """Set S1/S2 self-describing graph IDs on a span."""
        try:
            sc = span.get_span_context()
            call_id = str(uuid.UUID(int=sc.span_id)) if sc and sc.span_id else str(uuid.uuid4())
            span.set_attribute("ioa_observe.call_id", call_id)
            parent_exec_call_id = context.get("parent_exec_call_id")
            if parent_exec_call_id:
                span.set_attribute("ioa_observe.parent_call_id", str(parent_exec_call_id))
            else:
                parent_ctx = trace_api.get_current_span().get_span_context()
                if parent_ctx and parent_ctx.span_id and parent_ctx.span_id != sc.span_id:
                    span.set_attribute("ioa_observe.parent_call_id", str(uuid.UUID(int=parent_ctx.span_id)))
        except Exception:
            pass

    def _close_agent_span(
        self, output: Optional[str], success: bool, agent_id: str = "unknown"
    ) -> None:
        """End the active AGENT span, emit agent_end_event, update linking."""
        if not self._agent_span:
            return

        span = self._agent_span
        self._agent_span = None

        try:
            # agent_end_event child span
            try:
                tracer = _get_tracer()
                with tracer.start_as_current_span(
                    "agent_end_event",
                    context=trace_api.set_span_in_context(span),
                ) as end_span:
                    end_span.set_attribute("mas.boundary", "AgentLifecycle")
                    end_span.set_attribute("mas.agent.id", agent_id)
                    end_span.add_event(
                        "agent_end_event",
                        {"agent_name": agent_id, "type": "agent"},
                    )
            except Exception:
                pass

            if output and self._trace_content:
                try:
                    span.set_attribute(
                        OBSERVE_ENTITY_OUTPUT,
                        json.dumps({"output": output[:2000]}, ensure_ascii=False),
                    )
                except Exception:
                    pass
            span.set_status(StatusCode.OK if success else StatusCode.ERROR)
        finally:
            span.end()
            if self._agent_ctx_token is not None:
                try:
                    context_api.detach(self._agent_ctx_token)
                except Exception:
                    pass
                self._agent_ctx_token = None

        # Update class-level linking state
        run_id = self._run_id
        if run_id:
            try:
                span_ctx = span.get_span_context()
                session = self._get_or_create_session(run_id)
                session["last_span_id"] = format(span_ctx.span_id, "016x")
                session["last_trace_id"] = format(span_ctx.trace_id, "032x")
                session["last_agent_name"] = agent_id
            except Exception:
                pass


# Backward-compat alias
IoapObservePlugin = ObserveSDKPlugin

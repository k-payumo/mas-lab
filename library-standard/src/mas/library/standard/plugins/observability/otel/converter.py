"""
MasOtelConverter — decoupled events.jsonl → OTel span conversion.

This module contains two things that are kept separate for reusability:

1. ``JSONLineFileSpanExporter``   — OTel SpanExporter that writes one JSON
   line per span to a local file.  No Docker, no collector required.

2. ``MasOtelConverter``           — stateful converter that maps MAS native
   event records (events.jsonl format) to OTel spans via a given tracer.

**Two modes of use:**

Live (during agent execution, via MasOtelPlugin hooks):
    The plugin builds a minimal event dict for each hook call and delegates
    to ``converter.process_event(event)``.  All span mapping logic lives
    here, not in the plugin.

Offline replay (from events.jsonl, via ``events_to_otel`` pipeline step):
    A pipeline step reads events.jsonl line by line and calls
    ``converter.process_event(event)`` for each entry.  The same converter
    code produces identical OTel spans from the same input — no LLM re-run.

    This separation means:
    - Agent runs only need the ``native`` observability plugin.
    - OTel / OTLP export is a post-processing pipeline step.
    - The same spans can be replayed to any backend (file, Jaeger, OTLP…)
      without rerunning the experiment.

**Parent-span correlation:**

The native events use ``call_id`` / ``parent_call_id`` for span correlation.
The converter maintains ``_open_spans: Dict[call_id, (span, token)]`` and
uses ``parent_call_id`` to set the correct OTel parent context when opening
child spans.  This faithfully reconstructs the span tree in both live and
replay modes.

**Accurate timestamps in replay:**

``event["timestamp"]`` (float seconds since epoch) is converted to
nanoseconds and passed as ``start_time`` / ``end_time`` to the OTel SDK,
so replayed traces have the same timing as the original run.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

try:
    from opentelemetry import context as context_api
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
    from opentelemetry.sdk.trace.export import (
        SimpleSpanProcessor,
        SpanExporter,
        SpanExportResult,
    )

    OTEL_AVAILABLE = True
except ImportError:
    OTEL_AVAILABLE = False
    trace = None  # type: ignore[assignment]
    TracerProvider = None  # type: ignore[assignment,misc]
    context_api = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# JSON-line file exporter
# ---------------------------------------------------------------------------

if OTEL_AVAILABLE:
    class JSONLineFileSpanExporter(SpanExporter):  # type: ignore[misc]
        """Writes finished spans as JSON lines to a local file.

        Each line is the output of ``ReadableSpan.to_json()`` — a complete,
        self-contained JSON object including trace_id, span_id, parent_span_id,
        attributes, events, and timing.

        The file is truncated on the first write after construction or after
        ``set_path()`` is called, preventing duplicate spans from accumulating
        across benchmark re-runs.

        Supports runtime path switching via ``set_path()`` for multi-run
        benchmarks.
        """

        def __init__(self, path: str | Path) -> None:
            self._path = Path(path)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._lock = threading.Lock()
            self._needs_truncate = True

        def set_path(self, path: str | Path) -> None:
            """Switch output to a new file path (for multi-run scenarios)."""
            with self._lock:
                self._path = Path(path)
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._needs_truncate = True

        def export(self, spans: List[ReadableSpan]) -> SpanExportResult:
            try:
                with self._lock:
                    mode = "w" if self._needs_truncate else "a"
                    with open(self._path, mode, encoding="utf-8") as f:
                        for span in spans:
                            f.write(span.to_json(indent=None) + "\n")
                    self._needs_truncate = False
                return SpanExportResult.SUCCESS
            except Exception:
                logger.exception("JSONLineFileSpanExporter: write failed")
                return SpanExportResult.FAILURE

        def shutdown(self) -> None:
            pass

else:
    JSONLineFileSpanExporter = None  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# MasOtelConverter
# ---------------------------------------------------------------------------

class MasOtelConverter:
    """Converts MAS native event records to OTel spans.

    A single converter instance is stateful: it tracks open spans by
    ``call_id`` across multiple ``process_event()`` calls.  One converter
    instance corresponds to one agent session (or one replayed run).

    Parameters
    ----------
    tracer:
        An initialised OTel ``Tracer`` (from ``provider.get_tracer(...)``).
    """

    def __init__(self, tracer: Any, app_name: str = "") -> None:
        if not OTEL_AVAILABLE:
            raise RuntimeError("opentelemetry-sdk is not installed")
        self.tracer = tracer
        self._app_name = app_name
        self._run_id: str = ""  # updated from first event that carries run_id
        # call_id → (span, context_token)
        self._open_spans: Dict[str, Tuple[Any, Any]] = {}
        # Topology graph accumulated across the session
        self._graph_agents: Dict[str, bool] = {}  # agent_id → seen
        self._graph_edges: list = []  # list of {source, target, conditional}
        self._mas_call_id: Optional[str] = None  # root task call_id
        self._mas_call_ts: Optional[int] = None   # root task start timestamp
        # Session-level query/response for WorkflowDataTransformer
        self._session_query: str = ""
        self._session_response: str = ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def process_event(self, event: Dict[str, Any]) -> None:
        """Dispatch a single native event record to the appropriate handler."""
        run_id = event.get("run_id") or (event.get("context") or {}).get("run_id", "")
        if run_id and run_id != "local":
            self._run_id = run_id
        kind = event.get("kind", "")
        handler = self._HANDLERS.get(kind)
        if handler:
            handler(self, event)

    @classmethod
    def replay_file(
        cls,
        input_path: str | Path,
        output_path: str | Path,
        service_name: str = "agent-runtime",
        app_name: str = "",
        flush_timeout_ms: int = 5000,
    ) -> int:
        """Replay an events.jsonl file and write OTel spans to output_path.

        This is the canonical converter from MAS native events to OTel SDK spans.
        All event kinds supported by :class:`MasOtelConverter` are converted;
        the output is safe to push with :func:`mas.lab.telemetry.otlp_push.push_file`
        or any OTel-aware tool.

        Parameters
        ----------
        input_path:
            Path to the ``events.jsonl`` file produced by the native plugin.
        output_path:
            Destination ``otel_sdk_spans.jsonl`` file (one SDK span per line).
        service_name:
            OTel ``service.name`` resource attribute.
        app_name:
            When non-empty, sets ``application_id`` on every span so the
            Claris/ClickHouse platform can group spans by application.
            Defaults to ``service_name`` when not provided by the caller.
        flush_timeout_ms:
            Milliseconds to wait for the span processor to flush on shutdown.

        Returns
        -------
        int
            Number of events processed (including unhandled ones).
        """
        if not OTEL_AVAILABLE:
            raise RuntimeError("opentelemetry-sdk is not installed")

        input_path = Path(input_path)
        if not input_path.exists():
            raise FileNotFoundError(f"events.jsonl not found: {input_path}")

        effective_app_name = app_name or service_name
        exporter = JSONLineFileSpanExporter(output_path)
        resource = Resource.create({
            "service.name": service_name,
            "mas.instrumentation.version": "1.0.0",
            "mas.plugin": "MasOtelConverter.replay",
        })
        provider = TracerProvider(resource=resource)
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer = provider.get_tracer("mas-otel-converter")

        converter = cls(tracer, app_name=effective_app_name)
        # Pre-seed a stable UUID per replay so session.id is always emitted.
        # process_event will override this with the real run_id if events carry one.
        import uuid as _uuid
        converter._run_id = str(_uuid.uuid4())
        count = 0
        with open(input_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                    converter.process_event(event)
                    count += 1
                except json.JSONDecodeError:
                    logger.warning("replay_file: skipping invalid JSON line")

        # Close any spans still open after all events have been processed.
        # This handles llm_call_start events that never received a matching
        # llm_call_end (a known pattern in the native trace format).
        for cid in list(converter._open_spans.keys()):
            converter._close(cid, status="incomplete")

        provider.force_flush(timeout_millis=flush_timeout_ms)
        provider.shutdown()
        return count

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _ts_ns(event: Dict[str, Any]) -> Optional[int]:
        """Convert event timestamp (float seconds) to nanoseconds int."""
        ts = event.get("timestamp")
        if ts is not None:
            return int(ts * 1_000_000_000)
        return None

    @staticmethod
    def _enc(value: Any, limit: int = 2000) -> str:
        """Encode an arbitrary value to a length-limited string."""
        if value is None:
            return ""
        try:
            text = json.dumps(value, ensure_ascii=True, default=str)
        except Exception:
            text = str(value)
        return text[:limit]

    def _parent_ctx(self, parent_call_id: Optional[str]) -> Any:
        """Return OTel context with the parent span set, or the current context."""
        if parent_call_id and parent_call_id in self._open_spans:
            parent_span, _ = self._open_spans[parent_call_id]
            return trace.set_span_in_context(parent_span)
        return context_api.get_current()

    def _open(
        self,
        call_id: str,
        name: str,
        attrs: Dict[str, Any],
        parent_call_id: Optional[str] = None,
        start_ns: Optional[int] = None,
    ) -> None:
        """Open a span and store it by call_id."""
        ctx = self._parent_ctx(parent_call_id)
        if self._app_name:
            attrs = {**attrs, "application_id": self._app_name}
            if self._run_id:
                attrs = {**attrs, "session.id": f"{self._app_name}_{self._run_id}"}
        if start_ns is not None:
            # ioa_start_time: float seconds since epoch (string) — consumed by MCE timing
            attrs = {**attrs, "ioa_start_time": str(start_ns / 1_000_000_000)}
        kwargs: Dict[str, Any] = {"context": ctx, "attributes": attrs}
        if start_ns is not None:
            kwargs["start_time"] = start_ns
        span = self.tracer.start_span(name, **kwargs)
        token = context_api.attach(trace.set_span_in_context(span))
        self._open_spans[call_id] = (span, token)

    def _close(
        self,
        call_id: Optional[str],
        extra_attrs: Optional[Dict[str, Any]] = None,
        status: str = "success",
        end_ns: Optional[int] = None,
    ) -> None:
        """Close a span by call_id."""
        if not call_id or call_id not in self._open_spans:
            return
        span, token = self._open_spans.pop(call_id)
        try:
            span.set_attribute("mas.status", status)
            for k, v in (extra_attrs or {}).items():
                if v is not None:
                    span.set_attribute(k, v if not isinstance(v, (dict, list)) else self._enc(v))
            if end_ns is not None:
                span.end(end_time=end_ns)
            else:
                span.end()
        finally:
            try:
                context_api.detach(token)
            except Exception:
                pass

    def _point(
        self,
        name: str,
        attrs: Dict[str, Any],
        parent_call_id: Optional[str] = None,
        ts_ns: Optional[int] = None,
    ) -> None:
        """Open and immediately close a point-in-time span."""
        cid = str(uuid.uuid4())
        self._open(cid, name, attrs, parent_call_id, start_ns=ts_ns)
        self._close(cid, end_ns=ts_ns)

    # ------------------------------------------------------------------
    # Event handlers — one method per native event kind
    # ------------------------------------------------------------------

    def _h_mas_call_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._mas_call_id = call_id
        self._mas_call_ts = self._ts_ns(ev)
        # Reset topology graph accumulators for each new session
        self._graph_agents = {}
        self._graph_edges = []
        # Note: _session_query/_session_response are NOT reset here — user_input
        # may arrive before mas_call_start (it does in the canonical event order)
        self._open(call_id, "TaskCall", {
            "mas.boundary": "TaskCall",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.run.id": ev.get("run_id", ""),
            "mas.session.id": ev.get("session_id", ""),
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_mas_call_end(self, ev: Dict[str, Any]) -> None:
        end_ns = self._ts_ns(ev)
        self._close(ev.get("call_id"), {
            "mas.output": str(ev.get("result", ""))[:2000],
        }, status=ev.get("status", "success"), end_ns=end_ns)
        if self._app_name:
            # Emit topology graph span after closing the root task span
            if self._graph_agents:
                self._emit_graph_span(end_ns)
            # Emit session-level workflow span for MCE WorkflowDataTransformer
            self._emit_workflow_span(end_ns)

    def _emit_graph_span(self, ts_ns: Optional[int] = None) -> None:
        """Emit a session-level topology span with gen_ai.ioa.graph."""
        nodes: Dict[str, Any] = {}
        for agent_id in self._graph_agents:
            nodes[agent_id] = {"id": agent_id, "name": agent_id, "data": None, "metadata": None}
        # Deduplicate edges
        seen_edges: set = set()
        edges: list = []
        for e in self._graph_edges:
            key = (e["source"], e["target"])
            if key not in seen_edges:
                seen_edges.add(key)
                edges.append(e)
        graph = {"nodes": nodes, "edges": edges}
        span_name = f"{self._app_name}.graph"
        attrs: Dict[str, Any] = {
            "application_id": self._app_name,
            "gen_ai.ioa.graph": json.dumps(graph),
            "gen_ai.ioa.graph_determinism_score": 0.0,
            "gen_ai.ioa.graph_dynamism": 0.0,
            # MCE graph entity name
            "ioa_observe.workflow.name": self._app_name,
        }
        if self._run_id:
            attrs["session.id"] = f"{self._app_name}_{self._run_id}"
        cid = str(uuid.uuid4())
        self._open(cid, span_name, attrs, start_ns=ts_ns)
        self._close(cid, end_ns=ts_ns)

    def _emit_workflow_span(self, ts_ns: Optional[int] = None) -> None:
        """Emit a session-level .workflow span for MCE WorkflowDataTransformer.

        Carries traceloop.entity.input/output in the format MCE expects:
        input  → {"inputs":  {"chat_history": [{"message": "<query>"}]}}
        output → {"outputs": {"messages": [{"kwargs": {"content": "<response>"}}]}}
        """
        span_name = f"{self._app_name}.workflow"
        attrs: Dict[str, Any] = {
            "application_id": self._app_name,
            "ioa_observe.workflow.name": self._app_name,
        }
        if self._session_query:
            attrs["traceloop.entity.input"] = json.dumps(
                {"inputs": {"chat_history": [{"message": self._session_query}]}}
            )
        if self._session_response:
            attrs["traceloop.entity.output"] = json.dumps(
                {"outputs": {"messages": [{"kwargs": {"content": self._session_response}}]}}
            )
        if self._run_id:
            attrs["session.id"] = f"{self._app_name}_{self._run_id}"
        cid = str(uuid.uuid4())
        self._open(cid, span_name, attrs, start_ns=ts_ns)
        self._close(cid, end_ns=ts_ns)

    def _h_execution_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        agent_id = ev.get("agent_id") or "unknown"
        # Track agent in topology graph
        self._graph_agents[agent_id] = True
        span_name = f"{agent_id}.agent"
        _agent_input = str(ev.get("input", ""))[:2000]
        attrs: Dict[str, Any] = {
            "mas.boundary": "AgentCall",
            "agent_id": span_name,
            "mas.agent.id": agent_id,
            "mas.run.id": ev.get("run_id", ""),
            "mas.input": _agent_input,
            # MCE entity payload attributes
            "ioa_observe.entity.name": agent_id,
            "ioa_observe.entity.input": _agent_input,
        }
        if ev.get("dp_id"):
            attrs["mas.dp.id"] = ev["dp_id"]
        self._open(call_id, span_name, attrs, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))
        # OTel span event consumed by MCE AgentTransitionTransformer
        # (stored in ClickHouse Events.Attributes column after OTLP push)
        span_obj = self._open_spans.get(call_id)
        if span_obj:
            span_obj[0].add_event("agent_event", {"agent_name": agent_id})

    def _h_execution_end(self, ev: Dict[str, Any]) -> None:
        _agent_output = str(ev.get("output", ""))[:2000]
        extra: Dict[str, Any] = {
            "mas.output": _agent_output,
            # MCE entity output payload
            "ioa_observe.entity.output": _agent_output,
        }
        if ev.get("failure_reason"):
            extra["mas.failure.reason"] = str(ev["failure_reason"])[:500]
        if ev.get("failure_category"):
            extra["mas.failure.category"] = str(ev["failure_category"])
        self._close(ev.get("call_id"), extra,
                    status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_infrastructure_info(self, ev: Dict[str, Any]) -> None:
        ts = self._ts_ns(ev)
        self._point("Worker", {
            "mas.boundary": "Worker",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.worker.id": str(ev.get("worker_id", "")),
            "mas.worker.pid": int(ev.get("worker_pid") or 0),
            "mas.worker.durable_backend": ev.get("durable_backend", "in_memory"),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_processing_call_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._open(call_id, "ProcessingCall", {
            "mas.boundary": "ProcessingCall",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.processing.name": ev.get("processing_name", ""),
            "mas.processing.type": ev.get("processing_type", ""),
            "mas.processing.segments": int(ev.get("segments") or 0) if isinstance(ev.get("segments"), int) else 0,
            "mas.processing.tokens": int(ev.get("tokens") or 0),
            "mas.processing.input": ev.get("input") or ev.get("payload") or "",
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_processing_call_end(self, ev: Dict[str, Any]) -> None:
        self._close(ev.get("call_id"), {"mas.processing.output": ev.get("output") or ""}, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_llm_call_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        agent_id = ev.get("agent_id") or "unknown"
        model = ev.get("model") or "unknown"
        span_name = f"{model}.chat"
        attrs: Dict[str, Any] = {
            "mas.boundary": "LLMCall",
            "agent_id": f"{agent_id}.agent",
            "mas.agent.id": agent_id,
            "mas.llm.model": model,
            "gen_ai.request.model": model,
            # MCE uses gen_ai.response.model as the LLM entity name
            "gen_ai.response.model": model,
            "mas.llm.messages": self._enc(ev.get("messages"), limit=4000),
        }
        if ev.get("temperature") is not None:
            attrs["mas.llm.temperature"] = float(ev["temperature"])
            attrs["gen_ai.request.temperature"] = float(ev["temperature"])
        if ev.get("max_tokens") is not None:
            attrs["mas.llm.max_tokens"] = int(ev["max_tokens"])
        # Emit gen_ai.prompt.{i}.role/content for MCE conversation display
        messages = ev.get("messages") or []
        if isinstance(messages, str):
            try:
                messages = json.loads(messages)
            except Exception:
                messages = []
        for i, msg in enumerate(messages if isinstance(messages, list) else []):
            if isinstance(msg, dict):
                role = str(msg.get("role", ""))
                content = msg.get("content", "")
                if isinstance(content, list):  # anthropic-style content blocks
                    content = " ".join(
                        str(c.get("text", c)) if isinstance(c, dict) else str(c)
                        for c in content
                    )
                attrs[f"gen_ai.prompt.{i}.role"] = role
                attrs[f"gen_ai.prompt.{i}.content"] = str(content)[:1000]
        self._open(call_id, span_name, attrs, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_llm_call_end(self, ev: Dict[str, Any]) -> None:
        tokens = ev.get("tokens_used") or {}
        # Extract response content (completion text)
        response = ev.get("response") or {}
        if isinstance(response, dict):
            # Handle flat runtime dict: {content, tool_calls, usage, ...}
            # Also handle OpenAI canonical: {choices: [{message: {content, tool_calls}}]}
            choices = response.get("choices") or []
            if choices and isinstance(choices, list):
                msg = (choices[0].get("message") or {})
                content = str(msg.get("content") or "")
                tool_calls = msg.get("tool_calls") or []
            else:
                content = str(response.get("content") or "")
                tool_calls = response.get("tool_calls") or []
            if tool_calls:
                tc_parts = []
                for tc in tool_calls:
                    fn = tc.get("function") or tc
                    name = fn.get("name") or "tool"
                    args = fn.get("arguments") or "{}"
                    if not isinstance(args, str):
                        import json as _json
                        args = _json.dumps(args, ensure_ascii=False)
                    tc_parts.append(f"→ {name}({args[:300]})")
                tc_text = "\n".join(tc_parts)
                completion = (content + "\n" + tc_text).strip() if content else tc_text
            else:
                completion = content
            usage = response.get("usage") or {}
            thinking = response.get("thinking", "")
            if not tokens and usage:
                tokens = usage
        else:
            completion = str(response) if response else ""
            thinking = ""
        # Fallback: output field (normalize_events uses this)
        if not completion:
            completion = ev.get("output", "")
        extra: Dict[str, Any] = {
            "mas.llm.finish_reason": ev.get("finish_reason") or "",
            "mas.llm.response": str(completion)[:2000],
        }
        if thinking:
            extra["mas.llm.thinking"] = str(thinking)[:2000]
        if isinstance(tokens, dict):
            extra["metrics.token.input"] = tokens.get("prompt_tokens")
            extra["metrics.token.output"] = tokens.get("completion_tokens")
            extra["metrics.token.total"] = tokens.get("total_tokens")
            if tokens.get("prompt_tokens") is not None:
                extra["gen_ai.usage.prompt_tokens"] = tokens["prompt_tokens"]
            if tokens.get("completion_tokens") is not None:
                extra["gen_ai.usage.completion_tokens"] = tokens["completion_tokens"]
        elif tokens:
            extra["metrics.token.total"] = tokens
        # Emit gen_ai.completion.0.role/content for MCE conversation display
        if completion:
            extra["gen_ai.completion.0.role"] = "assistant"
            extra["gen_ai.completion.0.content"] = str(completion)[:2000]
        self._close(ev.get("call_id"), extra, status="success", end_ns=self._ts_ns(ev))

    def _h_tool_call_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        agent_id = ev.get("agent_id") or "unknown"
        tool_name = ev.get("tool_name") or "tool"
        span_name = f"{tool_name}.tool"
        _tool_input = self._enc(ev.get("arguments"), limit=1000)
        attrs: Dict[str, Any] = {
            "mas.boundary": "ToolCall",
            "agent_id": f"{agent_id}.agent",
            "mas.agent.id": agent_id,
            "mas.tool.name": tool_name,
            "mas.tool.input": _tool_input,
            "mas.tool.category": ev.get("tool_category", "data"),
            # MCE tool entity attributes
            "ioa_observe.entity.name": tool_name,
            "traceloop.entity.name": tool_name,
            "traceloop.entity.input": _tool_input,
        }
        if ev.get("barrier_id"):
            attrs["mas.tool.barrier_id"] = ev["barrier_id"]
        self._open(call_id, span_name, attrs, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_tool_call_end(self, ev: Dict[str, Any]) -> None:
        result = ev.get("result", "")
        # Preserve raw string output without re-encoding
        if isinstance(result, str):
            output = result[:1000]
        else:
            output = self._enc(result, limit=1000)
        self._close(ev.get("call_id"), {
            "mas.tool.output": output,
            # MCE tool output payload
            "traceloop.entity.output": output,
        }, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_workflow_transition_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._open(call_id, "WorkflowTransition", {
            "mas.boundary": "WorkflowTransition",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.transition.type": ev.get("transition_type", ""),
            "mas.transition.arguments": self._enc(ev.get("arguments"), limit=500),
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_workflow_transition_end(self, ev: Dict[str, Any]) -> None:
        self._close(ev.get("call_id"), {
            "mas.transition.result": self._enc(ev.get("result"), limit=500),
        }, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_memory_store_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._open(call_id, "MemoryCall", {
            "mas.boundary": "MemoryCall",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.memory.type": ev.get("memory_type") or "episodic",
            "mas.memory.operation": "write",
            "mas.memory.input": self._enc(ev.get("data") or ev.get("content"), limit=1000),
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_memory_store_end(self, ev: Dict[str, Any]) -> None:
        self._close(ev.get("call_id"), status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_memory_read_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._open(call_id, "MemoryCall", {
            "mas.boundary": "MemoryCall",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.memory.type": ev.get("memory_type") or "episodic",
            "mas.memory.operation": "read",
            "mas.memory.key": ev.get("key") or "",
            "mas.memory.query": ev.get("query") or "",
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_memory_read_end(self, ev: Dict[str, Any]) -> None:
        result = ev.get("result", "")
        extra: Dict[str, Any] = {}
        if isinstance(result, str):
            extra["mas.memory.output"] = result[:1000]
        else:
            extra["mas.memory.output"] = self._enc(result, limit=1000)
        if ev.get("result_count"):
            extra["mas.memory.result_count"] = int(ev["result_count"])
        self._close(ev.get("call_id"), extra, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_memory_retrieve_start(self, ev: Dict[str, Any]) -> None:
        """memory_retrieve_start is an alias for memory_read_start."""
        self._h_memory_read_start(ev)

    def _h_memory_retrieve_end(self, ev: Dict[str, Any]) -> None:
        """memory_retrieve_end is an alias for memory_read_end."""
        self._h_memory_read_end(ev)

    def _h_rag_query_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._open(call_id, "RAGQuery", {
            "mas.boundary": "RAGQuery",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.memory.type": "rag",
            "mas.memory.query": ev.get("query") or "",
            "mas.memory.collection": ev.get("collection") or "",
            "mas.memory.top_k": int(ev.get("top_k") or 0),
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_rag_query_end(self, ev: Dict[str, Any]) -> None:
        result = ev.get("result", "")
        extra: Dict[str, Any] = {}
        if isinstance(result, str):
            extra["mas.memory.output"] = result[:1000]
        else:
            extra["mas.memory.output"] = self._enc(result, limit=1000)
        if ev.get("result_count"):
            extra["mas.memory.result_count"] = int(ev["result_count"])
        self._close(ev.get("call_id"), extra, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_governance_checked(self, ev: Dict[str, Any]) -> None:
        """governance_checked is an alias for governance_event."""
        self._h_governance_event(ev)

    def _h_agent_communication_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        src = ev.get("source_agent_id") or ""
        tgt = ev.get("target_agent_id") or ""
        # Track edge in topology graph
        if src and tgt:
            self._graph_edges.append({"source": src, "target": tgt, "data": None, "conditional": True})
        self._open(call_id, "AgentCommunication", {
            "mas.boundary": "AgentCommunication",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.communication.type": ev.get("message_type") or "",
            "mas.communication.source": src,
            "mas.communication.target": tgt,
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_agent_communication_end(self, ev: Dict[str, Any]) -> None:
        self._close(ev.get("call_id"), {
            "mas.communication.correlation_id": ev.get("correlation_id") or "",
        }, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_skill_execution_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._open(call_id, "SkillExecution", {
            "mas.boundary": "SkillExecution",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.skill.name": ev.get("skill_name") or "",
            "mas.skill.input": self._enc(ev.get("input"), limit=1000),
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_skill_execution_end(self, ev: Dict[str, Any]) -> None:
        output = ev.get("output", "")
        extra: Dict[str, Any] = {}
        if isinstance(output, str):
            extra["mas.skill.output"] = output[:1000]
        else:
            extra["mas.skill.output"] = self._enc(output, limit=1000)
        self._close(ev.get("call_id"), extra, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_governance_event(self, ev: Dict[str, Any]) -> None:
        ts = self._ts_ns(ev)
        self._point("GovernanceEvent", {
            "mas.boundary": "GovernanceEvent",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.kind": ev.get("kind", "governance_checked"),
            "mas.governance.hook": ev.get("hook", ""),
            "mas.governance.outcome": ev.get("outcome", "allowed"),
            "mas.governance.checks_passed": int(ev.get("checks_passed") or 0),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_governance_policy(self, ev: Dict[str, Any]) -> None:
        """Handle governance_policy events emitted by GovernancePolicyEngine."""
        ts = self._ts_ns(ev)
        attrs: Dict[str, Any] = {
            "mas.boundary": "GovernancePolicy",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.policy_name": ev.get("policy_name", ""),
            "mas.governance.trigger_point": ev.get("trigger_point", ""),
            "mas.governance.evaluation_mode": ev.get("evaluation_mode", ""),
            "mas.governance.outcome": ev.get("outcome", ""),
            "mas.governance.action_taken": ev.get("action_taken", ""),
        }
        details = ev.get("details")
        if isinstance(details, dict):
            attrs["mas.governance.condition"] = details.get("condition", "")
            attrs["mas.governance.tool_filter"] = details.get("tool_filter", "")
        self._point("GovernancePolicy", attrs, ev.get("parent_call_id"), ts_ns=ts)

    def _h_hitl_request(self, ev: Dict[str, Any]) -> None:
        """Handle hitl_request events emitted by GovernancePolicyEngine."""
        ts = self._ts_ns(ev)
        self._point("HITLRequest", {
            "mas.boundary": "HITLRequest",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.policy_name": ev.get("policy_name", ""),
            "mas.governance.auto_approve": ev.get("auto_approve", False),
            "mas.governance.timeout_s": ev.get("timeout_s", 30.0),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_policy_denial(self, ev: Dict[str, Any]) -> None:
        """Handle policy_denial events from emit_governance_event helper."""
        ts = self._ts_ns(ev)
        self._point("GovernanceDecision", {
            "mas.boundary": "GovernanceDecision",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.decision_type": ev.get("decision_type", "deny"),
            "mas.governance.policy_id": ev.get("policy_id", ""),
            "mas.governance.reason": ev.get("reason", ""),
            "mas.governance.denied_call_id": ev.get("denied_call_id", ""),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_hitl_gate(self, ev: Dict[str, Any]) -> None:
        """Handle hitl_gate events from emit_governance_event helper."""
        ts = self._ts_ns(ev)
        self._point("HITLGate", {
            "mas.boundary": "HITLGate",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.decision_type": ev.get("decision_type", ""),
            "mas.governance.policy_id": ev.get("policy_id", ""),
            "mas.governance.reason": ev.get("reason", ""),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_budget_event(self, ev: Dict[str, Any]) -> None:
        """Handle budget_event events from emit_governance_event helper."""
        ts = self._ts_ns(ev)
        self._point("BudgetEvent", {
            "mas.boundary": "BudgetEvent",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.decision_type": ev.get("decision_type", ""),
            "mas.governance.policy_id": ev.get("policy_id", ""),
            "mas.governance.reason": ev.get("reason", ""),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_control_intervention(self, ev: Dict[str, Any]) -> None:
        """Handle control_intervention events from emit_governance_event helper."""
        ts = self._ts_ns(ev)
        self._point("ControlIntervention", {
            "mas.boundary": "ControlIntervention",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.decision_type": ev.get("decision_type", ""),
            "mas.governance.policy_id": ev.get("policy_id", ""),
            "mas.governance.reason": ev.get("reason", ""),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_routing(self, ev: Dict[str, Any]) -> None:
        """delegation routing event → CallAnnotation point span."""
        ts = self._ts_ns(ev)
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.annotation.kind": "routing",
            "mas.annotation.content": json.dumps({
                "routing_type": ev.get("routing_type", ""),
                "selected_agent": ev.get("selected_agent", ""),
                "confidence": ev.get("confidence"),
                "candidates": ev.get("candidates", []),
            }),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_context_assembled(self, ev: Dict[str, Any]) -> None:
        """Emit a CallAnnotation for the context_assembled event."""
        ts = self._ts_ns(ev)
        parent = ev.get("parent_call_id")
        agent_id = ev.get("agent_id", "unknown")
        segments = ev.get("segments") or []
        total_tokens = ev.get("total_tokens") or sum(
            int(s.get("tokens") or 0) for s in segments
        )
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": agent_id,
            "mas.annotation.kind": "context_assembled",
            "mas.annotation.content": json.dumps({
                "segments": len(segments),
                "total_tokens": total_tokens,
            }),
        }, parent, ts_ns=ts)

    def _h_context_part_contributed(self, ev: Dict[str, Any]) -> None:
        """Emit a ContextContribution point span for explicit context part events."""
        ts = self._ts_ns(ev)
        parent = ev.get("parent_call_id")
        agent_id = ev.get("agent_id", "unknown")
        self._point("ContextContribution", {
            "mas.boundary": "ContextContribution",
            "mas.agent.id": agent_id,
            "mas.context.part_id": ev.get("part_id") or ev.get("call_id", ""),
            "mas.context.source": ev.get("source", ""),
            "mas.context.section_id": ev.get("section_id", ""),
            "mas.context.source_type": ev.get("source_type", "unknown"),
            "mas.context.access_mechanism": ev.get("access_mechanism", "inject"),
            "mas.context.cause": ev.get("cause", "context_manager"),
            "mas.context.token_estimate": int(ev.get("token_estimate") or ev.get("tokens") or 0),
            "mas.context.retained": ev.get("retained", True),
        }, parent, ts_ns=ts)

    def _h_state_update_start(self, ev: Dict[str, Any]) -> None:
        """state_update → CallAnnotation point span (annotation, not structural)."""
        ts = self._ts_ns(ev)
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.annotation.kind": "state_update",
            "mas.annotation.content": json.dumps({
                "state_key": ev.get("state_key", ""),
                "state_value": ev.get("state_value", ""),
            }),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_state_update_end(self, ev: Dict[str, Any]) -> None:
        """state_update_end is a no-op (state_update is a point annotation)."""
        pass

    def _h_routing_result(self, ev: Dict[str, Any]) -> None:
        """routing_result → CallAnnotation point span."""
        ts = self._ts_ns(ev)
        src = ev.get("agent_id", "")
        tgt = ev.get("chosen_agent") or ev.get("selected_agent") or ev.get("target_agent_id", "")
        # Track routing edge in topology graph
        if src and tgt and src != "unknown":
            self._graph_edges.append({"source": src, "target": tgt, "data": None, "conditional": True})
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": src or "unknown",
            "mas.annotation.kind": "routing_result",
            "mas.annotation.content": json.dumps({
                "selected_agent": ev.get("selected_agent", ""),
                "target_agent_id": ev.get("target_agent_id", ""),
                "routing_type": ev.get("routing_type", ""),
            }),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_user_input(self, ev: Dict[str, Any]) -> None:
        """user_input → CallAnnotation point span (HumanInteraction annotation)."""
        ts = self._ts_ns(ev)
        content = str(ev.get("content") or ev.get("input", ""))[:2000]
        # Capture the first user input as session query for WorkflowDataTransformer
        if not self._session_query:
            self._session_query = content
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.annotation.kind": "user_input",
            "mas.annotation.content": content,
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_user_output(self, ev: Dict[str, Any]) -> None:
        """user_output → CallAnnotation point span (final response annotation)."""
        ts = self._ts_ns(ev)
        content = str(ev.get("content") or ev.get("output", ""))[:2000]
        # Always update so we keep the last user output as session response
        if content:
            self._session_response = content
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.annotation.kind": "user_output",
            "mas.annotation.content": content,
            "mas.annotation.message_type": ev.get("message_type", ""),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_compaction(self, ev: Dict[str, Any]) -> None:
        """compaction → CallAnnotation point span."""
        ts = self._ts_ns(ev)
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.annotation.kind": "compaction",
            "mas.compaction.total_messages": int(ev.get("total_messages") or 0),
            "mas.compaction.compressed_count": int(ev.get("compressed_count") or 0),
            "mas.compaction.tokens_before": int(ev.get("tokens_before") or 0),
            "mas.compaction.tokens_after": int(ev.get("tokens_after") or 0),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_parallel_group(self, ev: Dict[str, Any]) -> None:
        """parallel_group_{start,end,merge} → CallAnnotation point span."""
        ts = self._ts_ns(ev)
        self._point("CallAnnotation", {
            "mas.boundary": "CallAnnotation",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.annotation.kind": ev.get("kind", "parallel_group"),
            "mas.parallel.group_id": ev.get("group_id", ""),
            "mas.parallel.phase": ev.get("phase", ""),
            "mas.parallel.agent_ids": ",".join(str(a) for a in (ev.get("agent_ids") or [])),
        }, ev.get("parent_call_id"), ts_ns=ts)

    def _h_network_call_start(self, ev: Dict[str, Any]) -> None:
        call_id = ev.get("call_id") or str(uuid.uuid4())
        self._open(call_id, "NetworkCall", {
            "mas.boundary": "NetworkCall",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.network.url": ev.get("url", ""),
            "mas.network.method": ev.get("method", ""),
        }, ev.get("parent_call_id"), start_ns=self._ts_ns(ev))

    def _h_network_call_end(self, ev: Dict[str, Any]) -> None:
        self._close(ev.get("call_id"), {
            "mas.network.status_code": int(ev.get("status_code") or 0),
        }, status=ev.get("status", "success"), end_ns=self._ts_ns(ev))

    def _h_governance_denied(self, ev: Dict[str, Any]) -> None:
        """governance_denied (emitted by contracts) → PolicyDenial point span."""
        ts = self._ts_ns(ev)
        self._point("PolicyDenial", {
            "mas.boundary": "PolicyDenial",
            "mas.agent.id": ev.get("agent_id", "unknown"),
            "mas.governance.decision_type": "deny",
            "mas.governance.policy_id": ev.get("contract_id") or ev.get("policy_id", ""),
            "mas.governance.hook": ev.get("hook", ""),
            "mas.governance.reason": ev.get("reason", "")[:500],
        }, ev.get("parent_call_id"), ts_ns=ts)

    # ------------------------------------------------------------------
    # Dispatch table (defined after all methods)
    # ------------------------------------------------------------------

    _HANDLERS: Dict[str, Callable[["MasOtelConverter", Dict[str, Any]], None]] = {}


# Populate dispatch table after class body (method references need the class).
MasOtelConverter._HANDLERS = {
    "mas_call_start":           MasOtelConverter._h_mas_call_start,
    "mas_call_end":             MasOtelConverter._h_mas_call_end,
    "execution_start":          MasOtelConverter._h_execution_start,
    "execution_end":            MasOtelConverter._h_execution_end,
    "infrastructure_info":      MasOtelConverter._h_infrastructure_info,
    "processing_call_start":    MasOtelConverter._h_processing_call_start,
    "processing_call_end":      MasOtelConverter._h_processing_call_end,
    "context_assembled":        MasOtelConverter._h_context_assembled,
    "context_part_contributed":  MasOtelConverter._h_context_part_contributed,
    "llm_call_start":           MasOtelConverter._h_llm_call_start,
    "llm_call_end":             MasOtelConverter._h_llm_call_end,
    "tool_call_start":          MasOtelConverter._h_tool_call_start,
    "tool_call_end":            MasOtelConverter._h_tool_call_end,
    "workflow_transition_start": MasOtelConverter._h_workflow_transition_start,
    "workflow_transition_end":  MasOtelConverter._h_workflow_transition_end,
    "memory_store_start":       MasOtelConverter._h_memory_store_start,
    "memory_store_end":         MasOtelConverter._h_memory_store_end,
    "memory_read_start":        MasOtelConverter._h_memory_read_start,
    "memory_read_end":          MasOtelConverter._h_memory_read_end,
    "memory_retrieve_start":    MasOtelConverter._h_memory_retrieve_start,
    "memory_retrieve_end":      MasOtelConverter._h_memory_retrieve_end,
    "memory_call_start":        MasOtelConverter._h_memory_read_start,
    "memory_call_end":          MasOtelConverter._h_memory_read_end,
    "rag_query_start":          MasOtelConverter._h_rag_query_start,
    "rag_query_end":            MasOtelConverter._h_rag_query_end,
    "agent_communication_start": MasOtelConverter._h_agent_communication_start,
    "agent_communication_end":  MasOtelConverter._h_agent_communication_end,
    "skill_execution_start":    MasOtelConverter._h_skill_execution_start,
    "skill_execution_end":      MasOtelConverter._h_skill_execution_end,
    # Note: "governance_event" is intentionally absent — the native normalizer
    # ignores it and only processes "governance_checked".  Including both would
    # double the GovernanceEvent count.
    "governance_checked":       MasOtelConverter._h_governance_checked,
    "governance_policy":        MasOtelConverter._h_governance_policy,
    "hitl_request":             MasOtelConverter._h_hitl_request,
    "policy_denial":            MasOtelConverter._h_policy_denial,
    "policy_allow":             MasOtelConverter._h_policy_denial,
    "hitl_gate":                MasOtelConverter._h_hitl_gate,
    "budget_event":             MasOtelConverter._h_budget_event,
    "control_intervention":     MasOtelConverter._h_control_intervention,
    "transformation_event":     MasOtelConverter._h_governance_policy,
    "governance_denied":        MasOtelConverter._h_governance_denied,
    "routing":                  MasOtelConverter._h_routing,
    "routing_result":           MasOtelConverter._h_routing_result,
    "user_input":               MasOtelConverter._h_user_input,
    "user_output":              MasOtelConverter._h_user_output,
    "compaction":               MasOtelConverter._h_compaction,
    "parallel_group_start":     MasOtelConverter._h_parallel_group,
    "parallel_group_end":       MasOtelConverter._h_parallel_group,
    "parallel_group_merge":     MasOtelConverter._h_parallel_group,
    "network_call_start":       MasOtelConverter._h_network_call_start,
    "network_call_end":         MasOtelConverter._h_network_call_end,
    "state_update_start":       MasOtelConverter._h_state_update_start,
    "state_update_end":         MasOtelConverter._h_state_update_end,
}

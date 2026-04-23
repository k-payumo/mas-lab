"""
OpenTelemetry instrumentation plugin for agent-runtime with MAS-O boundaries.

This plugin emits OTel spans at the 4 canonical MAS-O boundaries:
- AgentCall: agent.run() / agent decision loop
- TaskCall: agent.step() / single reasoning turn  
- ToolCall: mcp.call_tool() / tool invocation
- LLMCall: OpenAI-compatible completion call

Design: Minimal wrapper that hooks into agent-runtime's existing boundaries.
All spans propagate via OTel context (no explicit parent passing needed).
"""

from __future__ import annotations

import atexit
import json
import threading
import time
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional
from functools import wraps

from .core_plugins import BasePlugin
import logging
logger = logging.getLogger(__name__)

try:
    from opentelemetry import context as context_api
    from opentelemetry import trace
    from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
        SpanExporter,
        SpanExportResult,
    )
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry import baggage

    OTEL_AVAILABLE = True
except ImportError:
    OTEL_AVAILABLE = False
    trace = None
    TracerProvider = None
    baggage = None
    context_api = None


# ---------------------------------------------------------------------------
# JSON-line file exporter — no Docker, no OTLP receiver needed.
# ---------------------------------------------------------------------------

if OTEL_AVAILABLE:
    class JSONLineFileSpanExporter(SpanExporter):  # type: ignore[misc]
        """Appends finished spans as JSON lines to a local file.

        Each line is the output of ``ReadableSpan.to_json()`` — a complete,
        self-contained JSON object that includes trace_id, span_id, parent_span_id,
        attributes, events, and timing.
        """

        def __init__(self, path: str | Path) -> None:
            self._path = Path(path)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._lock = threading.Lock()

        def export(self, spans: List[ReadableSpan]) -> SpanExportResult:
            try:
                with self._lock, open(self._path, "a", encoding="utf-8") as f:
                    for span in spans:
                        f.write(span.to_json(indent=None) + "\n")
                return SpanExportResult.SUCCESS
            except Exception:
                return SpanExportResult.FAILURE

        def shutdown(self) -> None:
            pass
else:
    JSONLineFileSpanExporter = None  # type: ignore[assignment,misc]


class MasOtelPlugin(BasePlugin):
    """
    OpenTelemetry plugin with MAS-O boundary instrumentation.

    Supports two integration modes:

    **Function-wrapping** (original):
        plugin = MasOtelPlugin(service_name="my-agents", file_export_path="out/otel/traces.jsonl")
        plugin.init()
        agent.run = plugin.instrument_agent_call(agent.run, agent_id="a1")

    **Hook-based** (used when registered as a BasePlugin — ``otel_sdk`` backend):
        Automatically activated by the runtime when ``observability.backend: otel_sdk``
        is set in the flavour.  Spans are opened / closed via the standard
        ``on_pre_execution`` / ``on_post_execution`` / ``on_pre_tool_call`` /
        ``on_post_tool_call`` hooks — no manual method-wrapping required.

    File export:
        When ``file_export_path`` is given, a ``JSONLineFileSpanExporter`` writes
        every finished span as a JSON line — no Docker, no OTLP collector required.
        The path is resolved by the caller (runtime.py) from
        ``flavour.observability.output_path`` relative to the run folder.
    """

    # Class-level singleton — TracerProvider is global; only the first instance
    # that calls init() creates it.  All later instances reuse the same provider.
    _provider_initialized: ClassVar[bool] = False
    _provider_lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(
        self,
        service_name: str = "agent-runtime",
        otlp_endpoint: Optional[str] = None,
        console_export: bool = False,
        file_export_path: Optional[str] = None,
    ) -> None:
        self.service_name = service_name
        self.otlp_endpoint = otlp_endpoint
        self.console_export = console_export
        self.file_export_path = file_export_path
        self.tracer: Optional[Any] = None
        self._initialized = False
        # Per-instance span state for the hook-based integration.
        self._execution_spans: List[tuple[Any, Any, float]] = []
        self._tool_spans: List[tuple[Any, Any, float]] = []
        self._llm_spans: List[tuple[Any, Any, float]] = []
        self._memory_spans: List[tuple[Any, Any, float]] = []
        self._network_spans: List[tuple[Any, Any, float]] = []
        self._skill_spans: List[tuple[Any, Any, float]] = []
        self._agent_comm_spans: List[tuple[Any, Any, float]] = []

    def _truncate_text(self, value: Any, limit: int = 2000) -> tuple[str, bool]:
        text = "" if value is None else str(value)
        if len(text) <= limit:
            return text, False
        return text[:limit], True

    def _encode_payload(self, value: Any, limit: int = 2000) -> tuple[str, bool]:
        try:
            text = json.dumps(value, ensure_ascii=True, default=str)
        except Exception:
            text = str(value)
        return self._truncate_text(text, limit=limit)

    def _start_hook_span(self, name: str, attributes: Dict[str, Any]) -> Optional[tuple[Any, Any, float]]:
        if not self._initialized or not self.tracer:
            return None
        span = self.tracer.start_span(name, attributes=attributes)
        token = context_api.attach(trace.set_span_in_context(span))
        return span, token, time.time()

    def _detach_token(self, token: Any) -> None:
        if token is None:
            return
        try:
            context_api.detach(token)
        except Exception:
            logger.debug("Failed to detach OpenTelemetry context token", exc_info=True)

    def _close_hook_span(
        self,
        stack: List[tuple[Any, Any, float]],
        *,
        status: str = "success",
        extra_attributes: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not stack:
            return
        span, token, started_at = stack.pop()
        try:
            span.set_attribute("mas.status", status)
            span.set_attribute("metrics.latency.ms", (time.time() - started_at) * 1000)
            for key, value in (extra_attributes or {}).items():
                if value is not None:
                    span.set_attribute(key, value)
            span.end()
        finally:
            self._detach_token(token)

    def init(self) -> bool:
        """Initialise OpenTelemetry with MAS-O resource attributes.

        TracerProvider is created at most once (class-level singleton).
        Subsequent calls just attach a tracer to the already-configured provider.
        """
        if not OTEL_AVAILABLE:
            return False

        if self._initialized:
            return True

        with MasOtelPlugin._provider_lock:
            if not MasOtelPlugin._provider_initialized:
                resource = Resource.create({
                    "service.name": self.service_name,
                    "mas.instrumentation.version": "1.0.0",
                    "mas.boundaries": "AgentCall,TaskCall,ToolCall,LLMCall",
                })
                provider = TracerProvider(resource=resource)

                if self.otlp_endpoint:
                    # Ensure the endpoint includes the /v1/traces path.
                    # Some SDK versions don't append it automatically when
                    # a bare host:port URL is given → results in 404.
                    _ep = self.otlp_endpoint.rstrip("/")
                    if not _ep.endswith("/v1/traces"):
                        _ep = _ep + "/v1/traces"
                    otlp_exporter = OTLPSpanExporter(endpoint=_ep)
                    provider.add_span_processor(BatchSpanProcessor(otlp_exporter))

                if self.console_export:
                    provider.add_span_processor(
                        BatchSpanProcessor(ConsoleSpanExporter())
                    )

                # File exporter: use explicitly provided file_export_path only.
                # Path is set by the runtime from flavour.observability.output_path.
                if self.file_export_path:
                    json_path = Path(self.file_export_path)
                    # Append filename when a directory path is given.
                    if json_path.suffix == "":
                        json_path = json_path / "traces.jsonl"
                    provider.add_span_processor(
                        SimpleSpanProcessor(JSONLineFileSpanExporter(json_path))
                    )

                trace.set_tracer_provider(provider)
                MasOtelPlugin._provider_initialized = True

                # Ensure spans are flushed when the process exits.
                # BatchSpanProcessor sends in background — without this,
                # spans queued at exit time are silently dropped.
                atexit.register(lambda: provider.force_flush(timeout_millis=5000))
                atexit.register(lambda: provider.shutdown())

        self.tracer = trace.get_tracer("mas-o-instrumentation")
        self._initialized = True
        return True

    # ------------------------------------------------------------------
    # Hook-based integration (BasePlugin interface)
    # Used when the runtime registers this as the otel_sdk backend.
    # ------------------------------------------------------------------

    def on_pre_execution(self, data=None, **context) -> None:
        """Open an AgentCall span at the start of each agent execution."""
        agent_id = context.get("agent_id", "unknown")
        run_id = context.get("run_id", "")
        dp_id = context.get("dp_id", "")
        input_text, input_truncated = self._truncate_text(data, limit=2000)
        attrs: Dict[str, Any] = {
            "mas.boundary": "AgentCall",
            "mas.agent.id": agent_id,
            "mas.run.id": run_id,
            "mas.input": input_text,
        }
        if input_truncated:
            attrs["mas.input.truncated"] = True
        if dp_id:
            # MAS-O FSM attribute: links this AgentCall to its declared
            # DPPhaseMachine. Required for post-hoc FSM bisimulation (§3.15).
            attrs["mas.dp.id"] = dp_id
        span_info = self._start_hook_span("AgentCall", attrs)
        if span_info:
            self._execution_spans.append(span_info)

    def on_post_execution(self, data=None, **context) -> None:
        """Close the AgentCall span after agent execution."""
        output, output_truncated = self._truncate_text(data, limit=2000)
        status = (
            context.get("status")
            or (data.get("status") if isinstance(data, dict) else None)
            or "success"
        )
        attrs: Dict[str, Any] = {"mas.output": output}
        if output_truncated:
            attrs["mas.output.truncated"] = True
        self._close_hook_span(self._execution_spans, status=status, extra_attributes=attrs)

    def on_user_output(self, data=None, **context) -> None:
        """Record the final user-facing output on the active AgentCall span."""
        span = self._execution_spans[-1][0] if self._execution_spans else None
        if span and data:
            user_output, truncated = self._truncate_text(data, limit=2000)
            span.set_attribute("mas.user_output", user_output)
            if truncated:
                span.set_attribute("mas.user_output.truncated", True)

    def on_pre_tool_call(self, data=None, **context) -> None:
        """Open a ToolCall child span."""
        tool_name = context.get("tool_name", "unknown")
        tool_input, input_truncated = self._encode_payload(data, limit=1000)
        attrs: Dict[str, Any] = {
            "mas.boundary": "ToolCall",
            "mas.tool.name": tool_name,
            "mas.tool.input": tool_input,
            "mas.tool.category": context.get("tool_category", "data"),
        }
        if input_truncated:
            attrs["mas.tool.input.truncated"] = True
        barrier_id = context.get("barrier_id")
        if barrier_id:
            attrs["mas.tool.barrier_id"] = barrier_id
        span_info = self._start_hook_span("ToolCall", attrs)
        if span_info:
            self._tool_spans.append(span_info)

    def on_post_tool_call(self, data=None, **context) -> None:
        """Close the ToolCall span."""
        output, output_truncated = self._encode_payload(data, limit=1000)
        status = context.get("status") or ("success" if context.get("success", True) else "error")
        attrs: Dict[str, Any] = {"mas.tool.output": output}
        if output_truncated:
            attrs["mas.tool.output.truncated"] = True
        self._close_hook_span(self._tool_spans, status=status, extra_attributes=attrs)

    def on_pre_llm_call(self, data=None, **context) -> None:
        """Open an LLMCall span from the standard hook payload."""
        model = (data or {}).get("model") if isinstance(data, dict) else None
        model = model or context.get("model") or "unknown"
        messages = (data or {}).get("messages") if isinstance(data, dict) else None
        if messages is None:
            messages = context.get("messages")
        serialized_messages, truncated = self._encode_payload(messages, limit=4000)
        attrs: Dict[str, Any] = {
            "mas.boundary": "LLMCall",
            "mas.llm.model": model,
            "mas.llm.provider": context.get("provider") or "",
            "mas.llm.messages": serialized_messages,
        }
        if truncated:
            attrs["mas.llm.messages.truncated"] = True
        if context.get("temperature") is not None:
            attrs["mas.llm.temperature"] = context.get("temperature")
        if context.get("max_tokens") is not None:
            attrs["mas.llm.max_tokens"] = context.get("max_tokens")
        span_info = self._start_hook_span("LLMCall", attrs)
        if span_info:
            self._llm_spans.append(span_info)

    def on_post_llm_call(self, data=None, **context) -> None:
        """Close the LLMCall span and record response metadata."""
        response_preview, truncated = self._encode_payload(data, limit=2000)
        attrs: Dict[str, Any] = {
            "mas.llm.finish_reason": context.get("finish_reason"),
            "mas.llm.response": response_preview,
        }
        if truncated:
            attrs["mas.llm.response.truncated"] = True
        tokens_used = context.get("tokens_used")
        if isinstance(tokens_used, dict):
            attrs["metrics.token.input"] = tokens_used.get("prompt_tokens")
            attrs["metrics.token.output"] = tokens_used.get("completion_tokens")
            attrs["metrics.token.total"] = tokens_used.get("total_tokens")
        elif tokens_used is not None:
            attrs["metrics.token.total"] = tokens_used
        self._close_hook_span(
            self._llm_spans,
            status=context.get("status") or "success",
            extra_attributes=attrs,
        )

    def on_pre_memory_store(self, data=None, **context) -> None:
        """Open a MemoryCall span for memory writes."""
        payload, truncated = self._encode_payload(data, limit=1000)
        attrs: Dict[str, Any] = {
            "mas.boundary": "MemoryCall",
            "mas.memory.type": context.get("memory_type") or "unknown",
            "mas.memory.input": payload,
        }
        if truncated:
            attrs["mas.memory.input.truncated"] = True
        span_info = self._start_hook_span("MemoryCall", attrs)
        if span_info:
            self._memory_spans.append(span_info)

    def on_post_memory_store(self, data=None, **context) -> None:
        """Close the MemoryCall span."""
        self._close_hook_span(
            self._memory_spans,
            status=context.get("status") or "success",
            extra_attributes={"mas.memory.result": context.get("status") or "success"},
        )

    def on_pre_network_call(self, data=None, **context) -> None:
        """Open a NetworkCall span."""
        attrs: Dict[str, Any] = {
            "mas.boundary": "NetworkCall",
            "mas.network.endpoint": context.get("endpoint") or "",
            "mas.network.method": context.get("method") or "",
        }
        span_info = self._start_hook_span("NetworkCall", attrs)
        if span_info:
            self._network_spans.append(span_info)

    def on_post_network_call(self, data=None, **context) -> None:
        """Close the NetworkCall span."""
        payload, truncated = self._encode_payload(data, limit=1000)
        attrs: Dict[str, Any] = {
            "mas.network.status_code": context.get("status_code"),
            "mas.network.response": payload,
        }
        if truncated:
            attrs["mas.network.response.truncated"] = True
        self._close_hook_span(
            self._network_spans,
            status=context.get("status") or "success",
            extra_attributes=attrs,
        )

    def on_pre_agent_communication(self, data=None, **context) -> None:
        """Open an AgentCommunication span."""
        payload = data or {}
        attrs: Dict[str, Any] = {
            "mas.boundary": "AgentCommunication",
            "mas.communication.type": payload.get("message_type") or context.get("message_type") or "",
            "mas.communication.source": payload.get("source_agent_id") or context.get("source_agent_id") or context.get("source_id") or "",
            "mas.communication.target": payload.get("target_agent_id") or context.get("target_agent_id") or context.get("target_id") or "",
        }
        span_info = self._start_hook_span("AgentCommunication", attrs)
        if span_info:
            self._agent_comm_spans.append(span_info)

    def on_post_agent_communication(self, data=None, **context) -> None:
        """Close the AgentCommunication span."""
        self._close_hook_span(
            self._agent_comm_spans,
            status=(data or {}).get("status") if isinstance(data, dict) else context.get("status") or "success",
            extra_attributes={
                "mas.communication.correlation_id": (data or {}).get("correlation_id") if isinstance(data, dict) else None,
            },
        )

    def on_pre_skill_execution(self, data=None, **context) -> None:
        """Open a SkillExecution span."""
        payload, truncated = self._encode_payload(context.get("parameters"), limit=1000)
        attrs: Dict[str, Any] = {
            "mas.boundary": "SkillExecution",
            "mas.skill.name": context.get("skill_name") or "",
            "mas.skill.input": payload,
        }
        if truncated:
            attrs["mas.skill.input.truncated"] = True
        span_info = self._start_hook_span("SkillExecution", attrs)
        if span_info:
            self._skill_spans.append(span_info)

    def on_post_skill_execution(self, data=None, **context) -> None:
        """Close the SkillExecution span."""
        payload, truncated = self._encode_payload(data, limit=1000)
        attrs: Dict[str, Any] = {"mas.skill.output": payload}
        if truncated:
            attrs["mas.skill.output.truncated"] = True
        self._close_hook_span(
            self._skill_spans,
            status=context.get("status") or "success",
            extra_attributes=attrs,
        )
    
    def instrument_agent_call(self, func, agent_id: str, agent_spec_id: Optional[str] = None,
                               dp_id: Optional[str] = None):
        """
        Wrap agent.run() with AgentCall boundary span.
        
        Creates span with attributes:
        - mas.boundary: "AgentCall"
        - mas.agent.id: runtime instance ID
        - mas.agent.spec.id: agent specification/version ID
        - mas.dp.id: design-pattern / DPPhaseMachine ID (if provided)
        """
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
                # Propagate agent context via baggage
                baggage.set_baggage("mas.agent.id", agent_id)
                if agent_spec_id:
                    baggage.set_baggage("mas.agent.spec.id", agent_spec_id)
                
                start_time = time.time()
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
                    duration_ms = (time.time() - start_time) * 1000
                    span.set_attribute("metrics.latency.ms", duration_ms)
        
        return wrapper
    
    def instrument_task_call(self, func, task_id: Optional[str] = None):
        """
        Wrap agent.step() with TaskCall boundary span.
        
        Creates span with attributes:
        - mas.boundary: "TaskCall"
        - mas.task.id: runtime task instance ID
        """
        if not self._initialized or not self.tracer:
            return func
            
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Generate task ID if not provided
            tid = task_id or f"task-{time.time_ns()}"
            
            with self.tracer.start_as_current_span(
                "TaskCall",
                attributes={
                    "mas.boundary": "TaskCall",
                    "mas.task.id": tid,
                }
            ) as span:
                # Propagate task context via baggage
                baggage.set_baggage("mas.task.id", tid)
                
                start_time = time.time()
                try:
                    result = func(*args, **kwargs)
                    span.set_attribute("mas.status", "success")
                    return result
                except Exception as e:
                    span.set_attribute("mas.status", "error")
                    span.set_attribute("mas.error.type", type(e).__name__)
                    raise
                finally:
                    duration_ms = (time.time() - start_time) * 1000
                    span.set_attribute("metrics.latency.ms", duration_ms)
        
        return wrapper
    
    def instrument_tool_call(self, func):
        """
        Wrap mcp.call_tool() with ToolCall boundary span.
        
        Creates span with attributes:
        - mas.boundary: "ToolCall"
        - mas.tool.name: tool name
        - mas.tool.arguments: tool arguments (JSON serialized)
        """
        if not self._initialized or not self.tracer:
            return func
            
        @wraps(func)
        def wrapper(tool_name: str, arguments: Dict[str, Any], **kwargs):
            with self.tracer.start_as_current_span(
                "ToolCall",
                attributes={
                    "mas.boundary": "ToolCall",
                    "mas.tool.name": tool_name,
                }
            ) as span:
                start_time = time.time()
                try:
                    result = func(tool_name, arguments, **kwargs)
                    span.set_attribute("mas.status", "success")
                    # Record tool result status
                    if isinstance(result, dict) and "status" in result:
                        span.set_attribute("mas.tool.result.status", result["status"])
                    return result
                except Exception as e:
                    span.set_attribute("mas.status", "error")
                    span.set_attribute("mas.error.type", type(e).__name__)
                    raise
                finally:
                    duration_ms = (time.time() - start_time) * 1000
                    span.set_attribute("metrics.latency.ms", duration_ms)
        
        return wrapper
    
    def instrument_llm_call(self, func, model: str = "unknown", provider: str = "", **_meta):
        """
        Wrap an LLM completion callable with LLMCall boundary span.
        
        Creates span with attributes:
        - mas.boundary: "LLMCall"
        - mas.llm.model: model name
        - metrics.token.input: prompt tokens
        - metrics.token.output: completion tokens
        """
        if not self._initialized or not self.tracer:
            return func
        
        _model = model
        
        @wraps(func)
        def wrapper(*args, **kwargs):
            span_model = kwargs.get("model", _model)
            
            with self.tracer.start_as_current_span(
                "LLMCall",
                attributes={
                    "mas.boundary": "LLMCall",
                    "mas.llm.model": span_model,
                }
            ) as span:
                start_time = time.time()
                try:
                    result = func(*args, **kwargs)
                    span.set_attribute("mas.status", "success")
                    
                    # Extract token usage from LLM response
                    if hasattr(result, "usage"):
                        usage = result.usage
                        if hasattr(usage, "prompt_tokens"):
                            span.set_attribute("metrics.token.input", usage.prompt_tokens)
                        if hasattr(usage, "completion_tokens"):
                            span.set_attribute("metrics.token.output", usage.completion_tokens)
                        if hasattr(usage, "total_tokens"):
                            span.set_attribute("metrics.token.total", usage.total_tokens)
                    
                    return result
                except Exception as e:
                    span.set_attribute("mas.status", "error")
                    span.set_attribute("mas.error.type", type(e).__name__)
                    raise
                finally:
                    duration_ms = (time.time() - start_time) * 1000
                    span.set_attribute("metrics.latency.ms", duration_ms)
        
        return wrapper
    
    def create_session_span(self, session_id: str):
        """
        Create a Session-level span (optional, for multi-turn conversations).
        
        Returns context manager for wrapping multi-agent workflows.
        """
        if not self._initialized or not self.tracer:
            return None
            
        return self.tracer.start_as_current_span(
            "Session",
            attributes={
                "mas.boundary": "Session",
                "mas.session.id": session_id,
            }
        )
    
    @property
    def enabled(self) -> bool:
        """Check if plugin is initialized and functional."""
        return self._initialized and self.tracer is not None


def auto_instrument_runtime(runtime: Any, plugin: MasOtelPlugin) -> None:
    """
    Auto-instrument an AgentRuntime instance with MAS-O boundaries.
    
    Wraps key methods:
    - runtime.run() -> AgentCall
    - runtime.step() -> TaskCall (if exists)
    - runtime.mcp.call_tool() -> ToolCall
    
    LLMCall spans are handled via runtime hooks (pre_llm_call/post_llm_call).
    
    Args:
        runtime: AgentRuntime instance
        plugin: Initialized MasOtelPlugin
    """
    if not plugin.enabled:
        return
    
    # Instrument agent-level methods
    if hasattr(runtime, "run"):
        runtime.run = plugin.instrument_agent_call(
            runtime.run, 
            agent_id=getattr(runtime, "agent_id", "unknown")
        )
    
    if hasattr(runtime, "step"):
        runtime.step = plugin.instrument_task_call(runtime.step)
    
    # Instrument MCP tool calls
    if hasattr(runtime, "mcp") and hasattr(runtime.mcp, "call_tool"):
        runtime.mcp.call_tool = plugin.instrument_tool_call(runtime.mcp.call_tool)
    
    # LLM call instrumentation is handled via pre_llm_call/post_llm_call hooks
    # in the runtime. No monkey-patching needed.


# Convenience function for quick setup
def init_mas_otel(
    service_name: str = "agent-runtime",
    otlp_endpoint: Optional[str] = None,
    console_export: bool = False
) -> Optional[MasOtelPlugin]:
    """
    Initialize MAS-O OpenTelemetry plugin.
    
    Returns:
        MasOtelPlugin instance if successful, None if OTel not available
    
    Example:
        plugin = init_mas_otel(service_name="my-agents", otlp_endpoint="http://localhost:4317")
        if plugin:
            auto_instrument_runtime(my_runtime, plugin)
    """
    plugin = MasOtelPlugin(
        service_name=service_name,
        otlp_endpoint=otlp_endpoint,
        console_export=console_export
    )
    
    if plugin.init():
        return plugin
    return None

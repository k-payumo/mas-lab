# LAYER: L5 — Agent Session  (OS analogue: Process + Address Space)
# -------------------------------------------------------------------
# AgentRuntime is the production orchestrator.  It wires together:
#   L1: Mealy Machine product (via contracts)
#   L3: Contracts (ToolContract, PromptContract, MemoryContract, …)
#   L4: Plugins (TypeA drivers, TypeB sub-Mealy, TypeC policy, TypeD patterns,
#               TypeE observability)
#
# SIMPLIFIED ARCHITECTURE: Removed hook-based implementation (797 lines).
# All governance, transformation, and observability now handled by Mealy product.
# -------------------------------------------------------------------
from __future__ import annotations

import concurrent.futures
import asyncio
import importlib
import inspect
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# Load .env file automatically (walks up from cwd to find .env)
try:
    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True))
except ImportError:
    pass  # dotenv not installed, skip

from .core import BaseAgent
from .core.main_loop import AgentMainLoop, Event
from .core.mealy_machine import Input as MealyInput
from .config import resolve_ref
from .control_protocol import AgentState
from .control import FileBasedControlPlane
from .contracts import ToolContract, PromptContract, MemoryContract
from .contracts.budget_contract import BudgetExhausted, BudgetInterrupt
from .contracts.execution_session import ExecutionSession, CallType
from .contracts.model_contract import ModelAccessContract, ModelSpec, LLMResponse
from .contracts.dp_contract import DesignPatternContract, DPAction, DPPhase
from .contracts.session_contract import SessionContract, SessionState
from .contracts.tool_contract import ToolEvent, ToolResultEnvelope, coerce_tool_event, is_tool_event_stream
from .contracts.plugin_factory import PluginFactory
from .contracts.dp_factory import DPFactory

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level composite providers
# ---------------------------------------------------------------------------
# These are defined at module scope rather than inside property getters.
# Defining a class inside a property body re-executes the class statement on
# every property access, allocating a new class object each time.
# ---------------------------------------------------------------------------

# Fallback LLM defaults used only when the raw-model-name branch fires
# (i.e. the caller passed a model string that is not in the model registry).
# Named here so they are visible to operators and easy to locate.
_LLM_FALLBACK_TEMPERATURE: float = 0.7
_LLM_FALLBACK_MAX_TOKENS: int = 1500


def _trace_json_safe(value: Any) -> Any:
    """Return a JSON-serializable copy for trace events."""
    try:
        json.dumps(value)
        return value
    except TypeError:
        return json.loads(json.dumps(value, default=str))


def _trace_response_payload(response: Any) -> Dict[str, Any]:
    """Extract the useful, serializable pieces of an LLM response."""
    if response is None:
        return {}
    if isinstance(response, dict):
        return _trace_json_safe(response)
    payload: Dict[str, Any] = {
        "content": getattr(response, "content", None),
        "usage": getattr(response, "usage", None),
        "tool_calls": getattr(response, "tool_calls", None),
    }
    thinking = getattr(response, "thinking", None)
    if thinking is not None:
        payload["thinking"] = thinking
    model = getattr(response, "model", None)
    if model is not None:
        payload["model"] = model
    return _trace_json_safe({k: v for k, v in payload.items() if v is not None})


def _normalize_tool_params(raw: Any) -> Dict[str, Any]:
    """Ensure parameters is a valid JSON Schema object.

    Tool plugins may declare parameters either as a flat dict of
    property descriptors (legacy shorthand) or as a proper JSON
    Schema ``{"type": "object", "properties": {...}}``.  The
    OpenAI / Azure function-calling API requires the latter.
    """
    if not isinstance(raw, dict):
        return {"type": "object", "properties": {}}
    if raw.get("type") == "object" and "properties" in raw:
        return raw
    props = {}
    for k, v in raw.items():
        if isinstance(v, dict):
            props[k] = v
        else:
            props[k] = {"type": "string"}
    return {"type": "object", "properties": props}


# Composite providers extracted to core/composite_providers.py
from .core.composite_providers import CompositeModelProvider as _CompositeModelProvider
from .core.composite_providers import CompositeToolProvider as _CompositeToolProvider


class AgentRuntime(BaseAgent):
    """Production agent runtime — pure plugin architecture.

    All capabilities are injected via plugins:
    - LLM inference:   LLMContract plugin  (OpenAILLMPlugin, MockLLMPlugin)
    - Tools:           ToolContract plugins (MCP, manifest tools, built-ins)
    - Prompts:         PromptContract plugin
    - Patterns:        DesignPatternContract plugin (CoT, ReAct, etc.)
    - Memory:          MemoryContract plugin

    The runtime itself contains ONLY orchestration logic:
    resolve prompt -> loop { hooks -> LLM -> hooks -> pattern -> tool dispatch } -> response
    """

    # -- Properties: contract-based access to plugins --------------------

    @property
    def model_provider(self) -> _CompositeModelProvider:
        """Composite model provider — routes calls to the right ModelAccessContract.

        Parallel to tool_provider::

            tool_provider.call_tool(name, args)
            model_provider.complete(model_id, messages)
        """
        return _CompositeModelProvider(self.plugins, self._models)

    @property
    def tool_provider(self) -> _CompositeToolProvider:
        """Composite tool provider aggregating all ToolContract plugins."""
        return _CompositeToolProvider(self.plugins)

    @property
    def prompt_provider(self) -> PromptContract:
        provider = self.plugins.get_plugin_by_type(PromptContract)
        if not provider:
            raise RuntimeError("No PromptContract plugin registered.")
        return provider

    @property
    def memory_provider(self) -> MemoryContract:
        provider = self.plugins.get_plugin_by_type(MemoryContract)
        if not provider:
            raise RuntimeError("No MemoryContract plugin registered.")
        return provider

    @property
    def _session_store(self) -> Optional[SessionContract]:
        """Return the registered SessionContract plugin, or None if not configured.

        Optional: agents without a SessionContract plugin are stateless across
        handle_task() calls (single-shot use case).  When present, conversation
        history is loaded at the start of each call and saved at the end,
        giving the LLM memory across turns within the same session_id.
        """
        return self.plugins.get_plugin_by_type(SessionContract)

    # -- Lifecycle -------------------------------------------------------

    def __init__(
        self,
        agent_id: str,
        config: Dict[str, Any],
        recorder: Any,
        middleware: Any,
        control: FileBasedControlPlane,
        transport_bus: Any = None,
        is_entry_agent: bool = False,
        **kwargs: Any,
    ) -> None:
        BaseAgent.__init__(self, agent_id=agent_id, recorder=recorder)
        self.config = config
        self.middleware = middleware
        self.control = control
        self.transport_bus = transport_bus
        self.is_entry_agent = is_entry_agent
        # Runtime phase tracking (assembly vs execution boundary)
        from mas.runtime.execution.phases import RuntimePhase
        self.phase: RuntimePhase = RuntimePhase.ASSEMBLY
        # Design pattern set via register_plugin()
        self.pattern: DesignPatternContract | None = None
        # Per-session stats registry — zero overhead when disabled
        from mas.runtime.stats_registry import StatsRegistry
        _stats_enabled = config.get("stats", {}).get("enabled", True)
        self.stats: StatsRegistry = StatsRegistry(enabled=_stats_enabled)
        # Output directory for observability artifacts (set by MasRuntime after construction)
        self._run_output_dir: Optional[str] = None
        # Per-session Mealy layer state.  Keyed by session_id so that multiple
        # concurrent requests to the same agent do not cross-contaminate each
        # other's dp_state, step budget, or in-flight call tracking.
        self._sessions: Dict[str, ExecutionSession] = {}
        # Model registry — populated by builder from spec.models
        self._models: Dict[str, ModelSpec] = {}
        
        # Initialize Mealy product machine (mandatory, replaces classic hooks)
        # Composes sub-machines from the design space (see contracts/DESIGN_SPACE.md)
        # Currently: observability + transformation (2/10 dimensions)
        # Roadmap: add more dimensions via config (tool, model, context, dp, etc.)
        try:
            from mas.runtime.core.mealy_product_integration import create_agent_product
            from mas.runtime.contracts.observability_machine import create_observability_machine
            from mas.runtime.contracts.transformation_machine import create_transformation_machine
            
            # Build machines dict from config
            machines = {
                "observability": create_observability_machine(),
                "transformation": create_transformation_machine(),
            }
            
            # Optional: add more dimensions based on config flags
            # This demonstrates the extensibility of the design space
            if config.get("enable_context_machine", False):
                from mas.runtime.contracts.context_machine import create_context_machine
                machines["context"] = create_context_machine(
                    strategy=config.get("context_strategy", "standard")
                )
            
            if config.get("enable_tool_machine", False):
                from mas.runtime.contracts.tool_machine import create_tool_machine
                machines["tool"] = create_tool_machine()
            
            if config.get("enable_model_machine", False):
                from mas.runtime.contracts.model_machine import create_model_machine
                machines["model"] = create_model_machine(
                    streaming=config.get("model_streaming", False)
                )
            
            if config.get("enable_dp_machine", False):
                from mas.runtime.contracts.dp_machine import create_dp_machine
                machines["dp"] = create_dp_machine(
                    pattern=config.get("dp_pattern", "ReAct")
                )
            
            # Create product with new flexible API
            self._mealy_product = create_agent_product(
                machines=machines,
                required={"observability"},  # Observability is mandatory
            )
            logger.debug(
                "[%s] Mealy product machine initialized (%d dimensions: %s)",
                self.agent_id, len(machines), list(machines.keys())
            )
        except Exception as e:
            logger.error(
                "[%s] Failed to initialize Mealy product machine: %s",
                self.agent_id, e, exc_info=True
            )
            raise

        # Auto-register design pattern from config['pattern_framework'] if provided.
        # Raises ValueError for unrecognised pattern names (fails fast).
        pattern_framework = config.get("pattern_framework", "")
        if pattern_framework and pattern_framework != "orchestrator":
            from mas.runtime.contracts.dp_factory import DPFactory
            # External DP plugin: load from dp_plugin_path before creating.
            _dp_plugin_path = config.get("dp_plugin_path")
            if _dp_plugin_path:
                from pathlib import Path as _Path
                _agent_dir = _Path(config.get("_agent_dir", "."))
                _dp_resolved = _Path(_dp_plugin_path)
                if not _dp_resolved.is_absolute():
                    _dp_resolved = (_agent_dir / _dp_resolved).resolve()
                DPFactory.register_from_path(str(_dp_resolved), pattern_framework)
            _dp_params = config.get("pattern_params", {})
            dp = DPFactory.create(pattern_framework, **(_dp_params or {}))  # raises ValueError on unknown
            self.register_plugin(dp)

    def register_plugin(self, instance: Any, name: str = "", priority: int = 100) -> None:
        """Register a plugin. DesignPatternContract instances become the active pattern."""
        super().register_plugin(instance, name=name, priority=priority)
        if isinstance(instance, DesignPatternContract):
            self.pattern = instance
            logger.debug("Registered design pattern: %s", type(instance).__name__)
        # Wire stats registry into plugins that declare they want it.
        from mas.runtime.stats_registry import StatsContract, LLMAccessContract
        if isinstance(instance, StatsContract):
            instance.attach_stats(self.stats)
        if isinstance(instance, LLMAccessContract):
            # attach_agent gives the plugin access to llm_call + stats
            instance.attach_agent(self)

    def _current_trace_parent(self) -> str:
        """Current execution call id, when an agent invocation is active."""
        return str(getattr(self, "_current_execution_call_id", "") or "")

    def _current_trace_session(self) -> str:
        """Current session id, when an agent invocation is active."""
        return str(getattr(self, "_current_session_id", "") or "")

    def _emit_trace_event(self, kind: str, **event: Any) -> None:
        """Best-effort native trace event emission for LLM/tool I/O."""
        recorder = getattr(self, "recorder", None)
        if recorder is None:
            return
        payload = {
            "kind": kind,
            "agent_id": self.agent_id,
            "run_id": self.config.get("run_id", "local"),
            **event,
        }
        try:
            recorder.emit(_trace_json_safe(payload))
        except Exception as exc:
            logger.debug("[%s] failed to emit %s trace event: %s", self.agent_id, kind, exc)

    def _notify_observe_sdk(self, hook_name: str, data: Any = None, **context: Any) -> None:
        """Drive observe-sdk hooks from the Mealy runtime boundary.

        This intentionally targets only the observe-sdk plugin. Calling the
        generic hook bus here would re-run governance/transformation hooks that
        the Mealy product already owns.
        """
        method_name = f"on_{hook_name}"
        try:
            entries = self.plugins.get_plugins()
        except Exception:
            return
        for entry in entries:
            if getattr(entry, "name", "") != "observe_sdk":
                continue
            method = getattr(getattr(entry, "instance", None), method_name, None)
            if not callable(method):
                continue
            try:
                method(data, agent_id=self.agent_id, **context)
            except Exception as exc:
                logger.debug("[%s] observe-sdk %s skipped: %s", self.agent_id, hook_name, exc)

    # -- BaseAgent contract implementations (§16.1 §5) -------------------
    # Five atomic operations that L4 plugins call on the agent.
    # Decouples patterns from L5 provider internals.

    def llm_call(
        self,
        messages: list,
        *,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[list] = None,
        **kwargs: Any,
    ) -> Any:
        """Issue an LLM completion via the registered ModelAccessContract.

        Routes the call through the Mealy product 7-symbol envelope:
          model_generate_start → governance_authorize → observability_pre_execute
          → [model.complete()] → model_generate_execute → observability_post_execute
          → governance_validate → model_generate_end
        """
        import time as _time
        from mas.runtime.core.mealy_machine import TransitionContext as _TC

        resolved_model, default_temp, default_max = self._resolve_model_params()
        final_model = model or resolved_model
        final_temperature = temperature if temperature is not None else default_temp
        final_max_tokens = max_tokens if max_tokens is not None else default_max

        ctx = _TC(
            agent_id=self.agent_id,
            current_input="model_generate_start",
            metadata={
                "messages": messages,
                "model": final_model,
                "temperature": final_temperature,
                "max_tokens": final_max_tokens,
                "tools": tools,
            },
        )

        _llm_start = _time.perf_counter()
        _llm_error = False
        response: Any = None
        _trace_call_id = str(uuid.uuid4())
        _trace_parent_id = self._current_trace_parent()
        self._emit_trace_event(
            "llm_call_start",
            call_id=_trace_call_id,
            parent_call_id=_trace_parent_id,
            session_id=self._current_trace_session(),
            model=final_model,
            temperature=final_temperature,
            max_tokens=final_max_tokens,
            messages=messages,
            tools=tools,
            input={
                "messages": messages,
                "tools": tools,
                "model": final_model,
                "temperature": final_temperature,
                "max_tokens": final_max_tokens,
            },
        )
        self._notify_observe_sdk(
            "post_context_assembly",
            {
                "messages": messages,
                "tools": tools,
                "model": final_model,
                "temperature": final_temperature,
                "max_tokens": final_max_tokens,
            },
            run_id=self.config.get("run_id", "local"),
            session_id=self._current_trace_session(),
            model=final_model,
            temperature=final_temperature,
            max_tokens=final_max_tokens,
        )

        def _do_complete() -> Any:
            nonlocal _llm_error, response
            # Re-read messages/model from ctx in case governance transformed them
            _msgs = ctx.metadata.get("messages", messages)
            _mdl  = ctx.metadata.get("model", final_model)
            _tmp  = ctx.metadata.get("temperature", final_temperature)
            _mtok = ctx.metadata.get("max_tokens", final_max_tokens)
            _tls  = ctx.metadata.get("tools", tools)
            try:
                response = self.model_provider.complete(_mdl, _msgs, _tmp, _mtok, tools=_tls)
            except Exception:
                _llm_error = True
                raise
            finally:
                _elapsed = (_time.perf_counter() - _llm_start) * 1000
                _usage = {} if _llm_error else getattr(response, "usage", {}) or {}
                self.stats.record_llm_call(
                    _mdl, _elapsed,
                    prompt_tokens=_usage.get("prompt_tokens", 0) if isinstance(_usage, dict) else getattr(_usage, "prompt_tokens", 0),
                    completion_tokens=_usage.get("completion_tokens", 0) if isinstance(_usage, dict) else getattr(_usage, "completion_tokens", 0),
                    originator="agent",
                    error=_llm_error,
                )
            return response

        try:
            result = self._mealy_product.execute_contract_call(
                contract_type="model",
                operation="generate",
                execute_fn=_do_complete,
                context=ctx,
            )
        except Exception as exc:
            self._notify_observe_sdk(
                "post_llm_call",
                {
                    "model": ctx.metadata.get("model", final_model),
                    "status": "error",
                    "error": str(exc),
                },
                run_id=self.config.get("run_id", "local"),
                session_id=self._current_trace_session(),
                model=ctx.metadata.get("model", final_model),
                status="error",
            )
            self._emit_trace_event(
                "llm_call_end",
                call_id=_trace_call_id,
                parent_call_id=_trace_parent_id,
                session_id=self._current_trace_session(),
                model=ctx.metadata.get("model", final_model),
                status="error",
                error=str(exc),
                duration_ms=round((_time.perf_counter() - _llm_start) * 1000, 3),
                input={
                    "messages": ctx.metadata.get("messages", messages),
                    "tools": ctx.metadata.get("tools", tools),
                    "model": ctx.metadata.get("model", final_model),
                    "temperature": ctx.metadata.get("temperature", final_temperature),
                    "max_tokens": ctx.metadata.get("max_tokens", final_max_tokens),
                },
            )
            raise
        else:
            _response_payload = _trace_response_payload(result)
            self._notify_observe_sdk(
                "post_llm_call",
                _response_payload,
                run_id=self.config.get("run_id", "local"),
                session_id=self._current_trace_session(),
                model=ctx.metadata.get("model", final_model),
                status="ok",
            )
            self._emit_trace_event(
                "llm_call_end",
                call_id=_trace_call_id,
                parent_call_id=_trace_parent_id,
                session_id=self._current_trace_session(),
                model=ctx.metadata.get("model", final_model),
                status="ok",
                duration_ms=round((_time.perf_counter() - _llm_start) * 1000, 3),
                input={
                    "messages": ctx.metadata.get("messages", messages),
                    "tools": ctx.metadata.get("tools", tools),
                    "model": ctx.metadata.get("model", final_model),
                    "temperature": ctx.metadata.get("temperature", final_temperature),
                    "max_tokens": ctx.metadata.get("max_tokens", final_max_tokens),
                },
                output=_response_payload,
                content=_response_payload.get("content"),
                usage=_response_payload.get("usage"),
                tool_calls=_response_payload.get("tool_calls"),
            )

        # Record budget usage after successful call
        try:
            from mas.runtime.contracts.budget_contract import BudgetContract
            _budget = self.plugins.get_plugin_by_type(BudgetContract)
            if _budget is not None and result is not None:
                _msgs = ctx.metadata.get("messages", messages)
                _budget.record_llm_call(_msgs, result, agent_id=self.agent_id)
        except Exception:
            pass

        return result

    def tool_call(self, tool_name: str, arguments: dict, **kwargs: Any) -> Any:
        """Invoke a tool via the registered ToolContract.

        Routes the call through the Mealy product 7-symbol envelope:
          tool_execute_start → governance_authorize → observability_pre_execute
          → [tool_provider.call_tool()] → tool_execute_execute
          → observability_post_execute → governance_validate → tool_execute_end
        """
        import time as _time
        from mas.runtime.core.mealy_machine import TransitionContext as _TC

        ctx = _TC(
            agent_id=self.agent_id,
            current_input="tool_execute_start",
            metadata={
                "tool_name": tool_name,
                "arguments": arguments,
                "tool_category": kwargs.get("tool_category", "data"),
            },
        )

        _tool_start = _time.perf_counter()
        _tool_error = False
        _trace_call_id = str(uuid.uuid4())
        _trace_parent_id = self._current_trace_parent()
        self._emit_trace_event(
            "tool_call_start",
            call_id=_trace_call_id,
            parent_call_id=_trace_parent_id,
            session_id=self._current_trace_session(),
            tool_name=tool_name,
            tool_category=kwargs.get("tool_category", "data"),
            arguments=arguments,
            input={"tool_name": tool_name, "arguments": arguments},
        )
        self._notify_observe_sdk(
            "pre_tool_call",
            {"arguments": arguments},
            run_id=self.config.get("run_id", "local"),
            session_id=self._current_trace_session(),
            tool_name=tool_name,
            tool_category=kwargs.get("tool_category", "data"),
        )

        def _do_call() -> Any:
            nonlocal _tool_error
            # Re-read arguments in case governance transformed them
            _args = ctx.metadata.get("arguments", arguments)
            try:
                return self.tool_provider.call_tool(tool_name, _args)
            except Exception:
                _tool_error = True
                raise
            finally:
                self.stats.record_tool_call(
                    tool_name,
                    (_time.perf_counter() - _tool_start) * 1000,
                    error=_tool_error,
                )

        try:
            result = self._mealy_product.execute_contract_call(
                contract_type="tool",
                operation="execute",
                execute_fn=_do_call,
                context=ctx,
            )
        except Exception as exc:
            self._notify_observe_sdk(
                "post_tool_call",
                {"result": {"status": "error", "error": str(exc)}},
                run_id=self.config.get("run_id", "local"),
                session_id=self._current_trace_session(),
                tool_name=tool_name,
                status="error",
            )
            self._emit_trace_event(
                "tool_call_end",
                call_id=_trace_call_id,
                parent_call_id=_trace_parent_id,
                session_id=self._current_trace_session(),
                tool_name=tool_name,
                tool_category=ctx.metadata.get("tool_category", kwargs.get("tool_category", "data")),
                arguments=ctx.metadata.get("arguments", arguments),
                input={"tool_name": tool_name, "arguments": ctx.metadata.get("arguments", arguments)},
                status="error",
                error=str(exc),
                duration_ms=round((_time.perf_counter() - _tool_start) * 1000, 3),
            )
            raise
        else:
            self._notify_observe_sdk(
                "post_tool_call",
                {"result": result},
                run_id=self.config.get("run_id", "local"),
                session_id=self._current_trace_session(),
                tool_name=tool_name,
                status="success",
            )
            self._emit_trace_event(
                "tool_call_end",
                call_id=_trace_call_id,
                parent_call_id=_trace_parent_id,
                session_id=self._current_trace_session(),
                tool_name=tool_name,
                tool_category=ctx.metadata.get("tool_category", kwargs.get("tool_category", "data")),
                arguments=ctx.metadata.get("arguments", arguments),
                input={"tool_name": tool_name, "arguments": ctx.metadata.get("arguments", arguments)},
                status="ok",
                duration_ms=round((_time.perf_counter() - _tool_start) * 1000, 3),
                output=result,
                result=result,
            )
            return result

    def memory_read(self, key: str, **kwargs: Any) -> Any:
        """Read from memory via MemoryContract; returns None if unavailable."""
        try:
            result = self.memory_provider.read_memory(key, **kwargs)
        except RuntimeError:
            result = None
        return result

    def memory_write(self, key: str, value: Any, **kwargs: Any) -> None:
        """Write to memory via MemoryContract; no-op if unavailable."""
        try:
            self.memory_provider.write_memory(key, {"value": value})
        except RuntimeError:
            pass

    def send_message(self, recipient_id: str, message: Any, **kwargs: Any) -> None:
        """Send a message to another agent via the transport bus."""
        if self.transport_bus is None:
            raise RuntimeError(
                f"send_message() called by '{self.agent_id}' but no transport bus is configured."
            )
        self.transport_bus.send(recipient_id, message)

    # -- User I/O helpers ------------------------------------------------

    def get_user_input(self, prompt: str) -> str:
        """Get input from user; only functional for entry agents."""
        if not self.is_entry_agent:
            return prompt
        return input(f"\n{prompt}: ")

    def send_user_output(self, message: str, message_type: str = "info") -> None:
        """Send output to user; only functional for entry agents."""
        if not self.is_entry_agent:
            return
        prefix_map = {"info": "i", "warning": "warn", "error": "error", "success": "ok", "debug": "debug"}
        prefix = prefix_map.get(message_type, "msg")
        logger.info("[%s] %s", prefix, message)

    # -- Prompt resolution -----------------------------------------------

    def _load_prompt_file(self, prompt_path: Path) -> Dict[str, Any]:
        try:
            return json.loads(prompt_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def _normalize_prompt_ref(self, ref: Dict[str, Any]) -> Dict[str, Any]:
        if not ref:
            return {}
        if ref.get("path"):
            return ref
        prompt_id = ref.get("id") or ref.get("prompt_id") or ref.get("name")
        if prompt_id and Path(str(prompt_id)).exists():
            return {"path": str(prompt_id)}
        return ref

    def _resolve_prompt_text(self, ref: Dict[str, Any]) -> str:
        normalized = self._normalize_prompt_ref(ref)
        prompt_path = normalized.get("path")
        if prompt_path:
            payload = self._load_prompt_file(Path(prompt_path))
            # Support all common prompt-content keys, including the explicit
            # "system_prompt" key used in cognitive-mas prompt JSON files.
            inline = (
                payload.get("system_prompt")
                or payload.get("prompt")
                or payload.get("text")
                or payload.get("content")
            )
            if inline:
                return str(inline)
            pid = payload.get("prompt_id") or payload.get("id")
            if pid:
                return self.prompt_provider.fetch_prompt({"id": str(pid)})
        # When no PromptContract is registered (e.g. spec.context dict format
        # where DefaultContextPlugin handles system prompt via context bands),
        # return empty — the context assembly pipeline will supply the prompt.
        provider = self.plugins.get_plugin_by_type(PromptContract)
        if not provider:
            return ""
        return provider.fetch_prompt(normalized)

    # -- Core execution loop ---------------------------------------------

    def _resolve_model_params(self) -> tuple[str, float, int]:
        """Resolve model name, temperature and max_tokens from the model registry or flat config."""
        model_id = self.config.get("model_id", "default")
        model_spec = self._models.get(model_id)
        if model_spec and model_spec.model:
            return model_spec.model, model_spec.temperature, model_spec.max_tokens
        # config may store llm_model=None explicitly after infra merge — treat as unset.
        llm_model = self.config.get("llm_model") or "gpt-4o-mini"
        return (
            llm_model,
            self.config.get("llm_temperature", 0.7),
            self.config.get("llm_max_tokens", 1500),
        )

    def _tool_spec_index(self) -> Dict[str, Dict[str, Any]]:
        return {
            spec["name"]: spec
            for spec in self.tool_provider.list_tools()
            if spec.get("name")
        }

    def _run_awaitable_sync(self, awaitable: Any) -> Any:
        """Run an awaitable from the sync runtime, even if a loop already exists."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(awaitable)

        result: Dict[str, Any] = {}
        error: Dict[str, BaseException] = {}

        def _runner() -> None:
            try:
                result["value"] = asyncio.run(awaitable)
            except BaseException as exc:  # noqa: BLE001
                error["value"] = exc

        thread = threading.Thread(target=_runner, name=f"await-{self.agent_id}", daemon=True)
        thread.start()
        thread.join()
        if "value" in error:
            raise error["value"]
        return result.get("value")

    def _consume_async_iter_sync(self, async_iterable: Any) -> List[Any]:
        async def _collect() -> List[Any]:
            return [item async for item in async_iterable]

        return self._run_awaitable_sync(_collect())

    def _emit_tool_event(self, tool_name: str, event: ToolEvent, tc: Dict[str, Any]) -> None:
        """Emit a tool event; no-op in simplified implementation."""
        pass

    def _normalize_tool_result(
        self,
        tool_name: str,
        raw_result: Any,
        tc: Dict[str, Any],
    ) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """Normalize inline, stream, session, and async tool results."""
        if inspect.isawaitable(raw_result):
            raw_result = self._run_awaitable_sync(raw_result)

        emitted_events: List[Dict[str, Any]] = []
        tool_spec = self._tool_spec_index().get(tool_name, {})
        declared_execution_mode = str(tool_spec.get("execution_mode") or "sync")
        declared_result_mode = str(tool_spec.get("result_mode") or "inline")

        if inspect.isasyncgen(raw_result):
            raw_result = self._consume_async_iter_sync(raw_result)

        if declared_result_mode == "stream" and isinstance(raw_result, list):
            events = [coerce_tool_event(item, idx) for idx, item in enumerate(raw_result)]
            for event in events:
                event_dict = event.to_dict()
                emitted_events.append(event_dict)
                self._emit_tool_event(tool_name, event, tc)
            envelope = ToolResultEnvelope.stream(
                events,
                execution_mode=(declared_execution_mode if declared_execution_mode != "sync" else "async"),
            )
            return envelope.to_dict(), emitted_events

        if is_tool_event_stream(raw_result):
            events = [coerce_tool_event(item, idx) for idx, item in enumerate(raw_result)]
            for event in events:
                event_dict = event.to_dict()
                emitted_events.append(event_dict)
                self._emit_tool_event(tool_name, event, tc)
            envelope = ToolResultEnvelope.stream(
                events,
                execution_mode=(declared_execution_mode if declared_execution_mode != "sync" else "async"),
            )
            return envelope.to_dict(), emitted_events

        if isinstance(raw_result, ToolResultEnvelope):
            normalized = raw_result.to_dict()
        elif isinstance(raw_result, dict) and raw_result.get("result_mode") in {"inline", "stream", "session"}:
            normalized = dict(raw_result)
        else:
            normalized = ToolResultEnvelope.inline(
                raw_result,
                execution_mode=declared_execution_mode,
            ).to_dict()

        normalized.setdefault("result_mode", declared_result_mode)
        normalized.setdefault("execution_mode", declared_execution_mode)
        normalized.setdefault("status", "ok")

        for idx, item in enumerate(normalized.get("events") or []):
            event = coerce_tool_event(item, idx)
            event_dict = event.to_dict()
            emitted_events.append(event_dict)
            self._emit_tool_event(tool_name, event, tc)
        if emitted_events:
            normalized["events"] = emitted_events

        if normalized.get("result_mode") == "inline" and "result" not in normalized:
            if isinstance(raw_result, dict) and "result_mode" not in raw_result:
                normalized["result"] = raw_result

        return normalized, emitted_events

    def _tool_result_message(self, tool_name: str, tool_result: Dict[str, Any]) -> str:
        """Build a compact summary injected back into the LLM loop."""
        mode = tool_result.get("result_mode", "inline")
        summary: Dict[str, Any] = {
            "status": tool_result.get("status", "ok"),
            "result_mode": mode,
            "execution_mode": tool_result.get("execution_mode", "sync"),
        }
        if mode == "inline":
            summary["result"] = tool_result.get("result")
        elif mode == "stream":
            summary["event_count"] = len(tool_result.get("events") or [])
            if "result" in tool_result:
                summary["result"] = tool_result.get("result")
        elif mode == "session":
            summary["session_id"] = tool_result.get("session_id")
            summary["session_status"] = tool_result.get("session_status", "open")
            summary["event_count"] = len(tool_result.get("events") or [])
            if "result" in tool_result:
                summary["result"] = tool_result.get("result")
        return f"ToolResult({tool_name}): {json.dumps(summary)}"

    @staticmethod
    def _log_messages(agent_id: str, messages: list, step: int) -> None:
        """Log the full message list sent to the LLM — one line per message, no encoding."""
        if not logger.isEnabledFor(logging.INFO):
            return
        logger.info("[%s] ── AGENT -> LLM (step %d) ──────────────────────", agent_id, step)
        for msg in messages:
            role = msg.get("role", "?")
            content = msg.get("content") or ""
            # tool messages: show name too
            name = msg.get("name", "")
            prefix = f"{role}({name})" if name else role
            # Print content as-is, indented, without any encoding
            if "\n" in content:
                for line in content.splitlines():
                    logger.info("[%s]   %-12s %s", agent_id, prefix, line)
                    prefix = ""  # only show role on first line
            else:
                logger.info("[%s]   %-12s %s", agent_id, prefix, content)

    def _execute_llm_loop(
        self,
        state: AgentState,
        messages: List[Dict[str, str]],  # mutated in-place
        model: str,
        temperature: float,
        max_tokens: int,
        user_prompt: str,
        steps: int,
        loop_start: int,
        allow_user_output: bool,
        session: ExecutionSession,  # Mealy layer session state (dp_state, token_usage, call tracking)
    ) -> tuple[
        str,                        # llm_content
        str,                        # last_user_message
        "Dict[str, Any] | None",    # tool_result
        List[Dict[str, Any]],       # tool_results
        List[Dict[str, Any]],       # tool_events
        "Exception | None",         # execution_error
    ]:
        """Run the LLM step loop using Mealy product machine.
        
        SIMPLIFIED IMPLEMENTATION: Delegates entirely to the Mealy product.
        The product machine handles:
        - DP pattern (ReAct, CoT, Plan-Execute, etc.)
        - Governance (budget, access control)
        - Transformation (prompt engineering, tool filtering)
        - Observability (event emission, tracing)
        
        Old hook-based implementation was 797 lines.
        New Mealy-based implementation: ~100 lines.
        """
        llm_content = ""
        last_user_message = ""
        tool_result: Dict[str, Any] | None = None
        tool_results: List[Dict[str, Any]] = []
        tool_events: List[Dict[str, Any]] = []
        execution_error: Exception | None = None

        # Initialise DP state once per loop (session-scoped)
        if self.pattern is not None and session.dp_state is None:
            session.dp_state = self.pattern.start({
                "user_message": user_prompt,
                "trace_id": self.config.get("run_id"),
                "task_id": self.config.get("task_id"),
                "session_id": session.session_id,
            })

        try:
            for step in range(loop_start, steps):
                state.step_index = step
                self.control.check_signals(state)

                if session.paused:
                    logger.info(
                        "[%s] session PAUSED at step %d — suspending loop",
                        self.agent_id, step,
                    )
                    break

                # Check DP termination before calling LLM
                if self.pattern is not None and session.dp_state is not None:
                    if not self.pattern.should_continue(session.dp_state):
                        logger.debug("[%s] DP says stop at step %d", self.agent_id, step)
                        break

                session.mealy_state = "reasoning"

                # Collect available tools (DP may suppress them, e.g. PlanExecute during PLAN)
                _available_tools = self.tool_provider.list_tools() if self.tool_provider.available else None

                # Delegate to llm_call (Mealy 7-symbol envelope)
                self._log_messages(self.agent_id, messages, step)
                try:
                    response = self.llm_call(
                        messages,
                        model=model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=_available_tools,
                    )
                except Exception as e:
                    logger.error("[%s] LLM call failed at step %d: %s", self.agent_id, step, e)
                    execution_error = e
                    break

                llm_content = response.content or ""
                _assistant_msg: Dict[str, Any] = {"role": "assistant", "content": llm_content}
                if response.tool_calls:
                    _assistant_msg["tool_calls"] = [
                        {
                            "id": tc.get("id", f"call_{step}"),
                            "type": "function",
                            "function": {
                                "name": tc.get("function", {}).get("name") or tc.get("name", ""),
                                "arguments": json.dumps(
                                    tc.get("function", {}).get("arguments")
                                    if isinstance(tc.get("function", {}).get("arguments"), dict)
                                    else tc.get("arguments", {})
                                ),
                            },
                        }
                        for tc in response.tool_calls
                    ]
                messages.append(_assistant_msg)

                # Log LLM exchange at INFO level
                _thinking = getattr(response, "thinking", None)
                if _thinking:
                    logger.info("[%s] LLM thinking: %s", self.agent_id, str(_thinking)[:80])
                logger.info("[%s] ── LLM -> AGENT (step %d) ──────────────────────", self.agent_id, step)
                for _line in llm_content.splitlines() or [llm_content]:
                    logger.info("[%s]   %s", self.agent_id, _line)

                # ── Native API tool calls (before text-based DP parsing) ────────
                # Models using OpenAI-style tool_calls return empty content; ReAct's
                # text parser would otherwise finalize with an empty answer.
                if response.tool_calls:
                    session.mealy_state = "acting"
                    for tc in response.tool_calls:
                        tool_name = tc.get("function", {}).get("name") or tc.get("name", "")
                        arguments = tc.get("function", {}).get("arguments") or tc.get("arguments", {})

                        if isinstance(arguments, str):
                            try:
                                arguments = json.loads(arguments)
                            except json.JSONDecodeError:
                                arguments = {}

                        logger.info("[%s] AGENT -> TOOL: %s(%s)", self.agent_id,
                                    tool_name, str(arguments)[:80])
                        try:
                            result = self.tool_call(tool_name, arguments)
                            tool_result = {"tool": tool_name, "result": result}
                            tool_results.append(tool_result)
                            _truncated_result = str(result)[:120]
                            logger.info("[%s] TOOL -> AGENT: %s → %s", self.agent_id,
                                        tool_name, _truncated_result)
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tc.get("id", f"call_{step}"),
                                "name": tool_name,
                                "content": str(result),
                            })
                        except Exception as e:
                            logger.error("[%s] Tool call failed: %s(%s) - %s",
                                       self.agent_id, tool_name, arguments, e)
                            messages.append({
                                "role": "tool",
                                "tool_call_id": tc.get("id", f"call_{step}"),
                                "name": tool_name,
                                "content": f"Error: {e}",
                            })
                    session.mealy_state = "observing"
                    continue

                # ── DP-driven dispatch (text-based tool / final parsing) ──────
                if self.pattern is not None and session.dp_state is not None:
                    action = self.pattern.next_action(session.dp_state, llm_content)

                    if action.action_type == "final":
                        # DP signals completion — use action content as final answer
                        if action.content:
                            llm_content = action.content
                        session.dp_state = self.pattern.on_action_result(
                            session.dp_state, action, llm_content
                        )
                        break

                    elif action.action_type == "internal":
                        # DP injects feedback (e.g. error recovery) — add as user msg and loop
                        if action.content:
                            messages.append({"role": "user", "content": action.content})
                        session.dp_state = self.pattern.on_action_result(
                            session.dp_state, action, action.content
                        )
                        continue

                    elif action.action_type == "tool" and action.tool_name:
                        session.mealy_state = "acting"
                        _tool_name = action.tool_name
                        _arguments = action.arguments or {}
                        logger.info("[%s] AGENT -> TOOL: %s(%s)", self.agent_id, _tool_name,
                                    str(_arguments)[:80])
                        try:
                            result = self.tool_call(_tool_name, _arguments)
                            tool_result = {"tool": _tool_name, "result": result}
                            tool_results.append(tool_result)
                            _truncated_result = str(result)[:120]
                            logger.info("[%s] TOOL -> AGENT: %s → %s", self.agent_id,
                                        _tool_name, _truncated_result)
                            messages.append({
                                "role": "tool",
                                "tool_call_id": f"dp_{step}",
                                "name": _tool_name,
                                "content": str(result),
                            })
                            session.dp_state = self.pattern.on_action_result(
                                session.dp_state, action, result
                            )
                        except Exception as e:
                            logger.error("[%s] DP tool call failed: %s(%s) - %s",
                                        self.agent_id, _tool_name, _arguments, e)
                            _available_tool_names = [
                                t.get("name", "") for t in (_available_tools or [])
                            ]
                            recovery_action = self.pattern.on_tool_error(
                                session.dp_state, _tool_name, e, _available_tool_names
                            )
                            if recovery_action.content:
                                messages.append({"role": "user", "content": recovery_action.content})
                            session.dp_state = self.pattern.on_action_result(
                                session.dp_state, recovery_action, str(e)
                            )
                        session.mealy_state = "observing"
                        continue

                    elif action.action_type == "llm_call":
                        # DP requests another LLM turn (e.g. synthesis)
                        session.dp_state = self.pattern.on_action_result(
                            session.dp_state, action, llm_content
                        )
                        continue

                    else:
                        # Unknown action — treat as final
                        break

                else:
                    # No tool calls and no DP → final response
                    break

        except KeyboardInterrupt:
            logger.info("[%s] Loop interrupted by user", self.agent_id)
            execution_error = KeyboardInterrupt("User interrupted")
        except Exception as e:
            logger.error("[%s] LLM loop raised an exception: %s", self.agent_id, e, exc_info=True)
            execution_error = e

        return llm_content, last_user_message, tool_result, tool_results, tool_events, execution_error
    def handle_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        from mas.runtime.execution.phases import RuntimePhase
        prev_phase = self.phase
        self.phase = RuntimePhase.EXECUTING
        try:
            return self._handle_task_inner(task)
        finally:
            self.phase = prev_phase if prev_phase == RuntimePhase.READY else RuntimePhase.READY

    def _handle_task_inner(self, task: Dict[str, Any]) -> Dict[str, Any]:
        payload = self.middleware.apply({"agent_id": self.agent_id, "task": task})

        # Resolve prompts
        prompt_ref = payload["task"].get("prompt_ref")
        if not prompt_ref and self.config.get("prompt_ref"):
            prompt_ref = {"path": self.config.get("prompt_ref")}
        system_prompt = self._resolve_prompt_text(prompt_ref)
        user_prompt = payload["task"].get("prompt", "")

        truncated = user_prompt if len(user_prompt) <= 50 else user_prompt[:50] + "..."
        logger.info("[%s] USER -> AGENT: %s", self.agent_id, truncated)

        # Step budget — when user-facing tools are available but no explicit
        # design pattern was configured, default to ReAct so the agent can
        # reason about tool results before answering.
        # Internal tools (e.g. delegate_task) don't count.
        if self.pattern is None:
            _user_tools = [
                t for t in self.tool_provider.list_tools()
                if t.get("tool_category") != "workflow_transition"
            ]
            if _user_tools:
                from mas.runtime.contracts.dp_factory import DPFactory
                self.register_plugin(DPFactory.create("react"))
                logger.debug("Auto-enabled ReAct pattern (tools present, no explicit pattern)")
        multi_step = self.pattern is not None
        max_steps = getattr(self.pattern, "max_steps", 5) if multi_step else 1

        # Agent state (for control plane / checkpointing)
        run_id = self.config.get("run_id", "local")
        _raw_session_id = (
            task.get("session_id")
            or (task.get("metadata") or {}).get("session_id")
            or str(uuid.uuid4())
        )
        state = AgentState(
            agent_id=self.agent_id,
            run_id=run_id,
            max_steps=max_steps,
            input_prompt=user_prompt,
        )

        _parent_exec_call_id = ""
        # Allow plugins to restore state
        try:
            # Propagate tracing context injected by the delegating agent via
            # task_payload["_tracing"] (set by tool_delegate / DelegateTaskTool)
            # so ObservabilityPlugin can set the correct parent_call_id on
            # execution_start without temporal-containment heuristics.
            _tracing = (payload["task"].get("_tracing") or {})
            _parent_exec_call_id = _tracing.get("parent_exec_call_id")
            _task_metadata = task.get("metadata") or {}
            
            # Mealy product handles pre_execution observability
            # (old hook-based implementation removed)
            
        except Exception as exc:
            logger.warning("Failed to restore state: %s", exc)

        # Checkpoint restoration: simplified (Mealy session machine handles persistence)
        _restored_session_dict = None

        # Bookkeeping
        user_response_emitted = False

        # Create or restore the Mealy-layer session for this invocation.
        # Sessions are keyed by session_id so the same agent process can handle
        # multiple concurrent sessions without dp_state cross-contamination.
        session = self._sessions.get(_raw_session_id)
        if session is None:
            # If we have a restored session dict from checkpoint, use it.
            if _restored_session_dict:
                try:
                    session = ExecutionSession.from_dict(_restored_session_dict)
                    session.session_id = _raw_session_id  # keep the requested ID
                    logger.info(
                        "[runtime] Restored ExecutionSession from checkpoint "
                        "(step=%d, messages=%d)",
                        session.step_index, len(session.messages),
                    )
                except Exception as e:
                    logger.warning("[runtime] Failed to restore session from checkpoint: %s", e)
                    session = None

            if session is None:
                session = ExecutionSession(
                    session_id=_raw_session_id,
                    agent_id=self.agent_id,
                    run_id=run_id,
                    max_steps=max_steps,
                    input_prompt=user_prompt,
                    delegated_context=payload["task"].get("context") or {},
                )
            self._sessions[_raw_session_id] = session
        else:
            # Resuming an existing session: refresh per-invocation fields.
            session.run_id = run_id
            session.max_steps = max_steps
            session.input_prompt = user_prompt
            session.touch()

        # Propagate session data to AgentState so hook plugins can correlate
        # spans and read the delegated context (e.g. IoapObservePlugin).
        state.session_id = session.session_id
        state.delegated_context = session.delegated_context
        _execution_call_id = str(uuid.uuid4())
        _execution_start = time.perf_counter()
        self._current_execution_call_id = _execution_call_id
        self._current_session_id = session.session_id
        self._emit_trace_event(
            "execution_start",
            call_id=_execution_call_id,
            parent_call_id=_parent_exec_call_id,
            session_id=session.session_id,
            task_id=task.get("task_id") or "",
            from_agent=task.get("from_agent") or "",
            input=user_prompt,
            task=payload["task"],
            delegated_context=session.delegated_context,
        )
        self._notify_observe_sdk(
            "pre_execution",
            {"state": state, "task": payload["task"]},
            run_id=run_id,
            session_id=session.session_id,
            parent_exec_call_id=_parent_exec_call_id,
            task_metadata=_task_metadata,
            app_spec=self.config.get("_app_spec") or {},
        )

        model, temperature, max_tokens = self._resolve_model_params()

        system_prompt_value = system_prompt or ""
        if not system_prompt_value and not user_prompt:
            response_payload = {
                "agent_id": self.agent_id,
                "status": "error",
                "content": "LLM prompt missing.",
                "tool_result": {"status": "error", "error": "LLM prompt missing."},
                "tool_results": [],
                "tool_events": [],
                "usage": session.token_usage,
            }
            self._emit_trace_event(
                "execution_end",
                call_id=_execution_call_id,
                parent_call_id=_parent_exec_call_id,
                session_id=session.session_id,
                status="error",
                output=response_payload["content"],
                response=response_payload,
                duration_ms=round((time.perf_counter() - _execution_start) * 1000, 3),
            )
            self._notify_observe_sdk(
                "post_execution",
                response_payload,
                run_id=run_id,
                session_id=session.session_id,
                parent_exec_call_id=_parent_exec_call_id,
                status="error",
                task_metadata=_task_metadata,
                app_spec=self.config.get("_app_spec") or {},
            )
            self._current_execution_call_id = ""
            self._current_session_id = ""
            return response_payload

        messages: List[Dict[str, str]] = [
            {"role": "system", "content": system_prompt_value},
        ]

        # If session was restored from checkpoint, inject its messages
        # instead of rebuilding from session store.  This gives us exact
        # continuation from the checkpoint step.
        if _restored_session_dict and session.messages:
            for msg in session.messages:
                if msg.get("role") != "system":
                    messages.append(msg)
            logger.info(
                "[runtime] Injected %d messages from checkpoint into LLM context",
                len(session.messages),
            )
        else:
            # Load conversation history from SessionContract when available.
            # This is what gives the LLM memory across successive handle_task() calls
            # for the same session_id (e.g. multi-turn chat, resumed delegation).
            # Without this, each call starts from scratch — the LLM is amnesiac.
            _session_store = self._session_store
            _session_state: Optional[SessionState] = None
            if _session_store is not None:
                _session_state = _session_store.load_session(
                    session_id=_raw_session_id,
                    contact_id=(task.get("contact_id") or (task.get("metadata") or {}).get("contact_id")),
                    source=(task.get("source") or (task.get("metadata") or {}).get("source") or "unknown"),
                )
                # Inject windowed history (system messages always kept; last N non-system turns).
                for turn in _session_state.windowed_history(n=20):
                    if turn.get("role") != "system":
                        messages.append({"role": turn["role"], "content": turn.get("content", "")})

        messages.append({"role": "user", "content": user_prompt})

        steps = max(1, max_steps)
        loop_start = (state.step_index + 1) if state.history else 0
        if loop_start >= steps and steps > 1:
            loop_start = steps  # skip loop, llm_content set below

        allow_user_output = self.is_entry_agent

        # L1 lifecycle: IDLE + USER_MESSAGE → REASONING
        _task_loop = AgentMainLoop.from_agent(self)
        _task_loop.send_event(Event(type=MealyInput.USER_MESSAGE, payload=task))

        llm_content, last_user_message, tool_result, tool_results, tool_events, execution_error = (
            self._execute_llm_loop(
                state=state,
                messages=messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                user_prompt=user_prompt,
                steps=steps,
                loop_start=loop_start,
                allow_user_output=allow_user_output,
                session=session,
            )
        )
        # L1 lifecycle: REASONING → AUDITING / ERROR / INTERRUPTED → TERMINATED
        if session.interrupt_reason:
            _outcome = MealyInput.INTERRUPT_SIGNAL
        elif execution_error:
            _outcome = MealyInput.ERROR_SIGNAL
        else:
            _outcome = MealyInput.LLM_RESPONSE
        _task_loop.send_event(Event(type=_outcome, payload={"content": llm_content}))
        if not execution_error and not session.interrupt_reason:
            _task_loop.send_event(Event(type=MealyInput.SHUTDOWN, payload=None))

        if loop_start >= steps and steps > 1 and not llm_content:
            llm_content = "Resumed execution already completed."

        # When an entry agent called send_to_caller, last_user_message was set.
        # Prefer it over the raw llm_content (which may be an intermediate reasoning step).
        if last_user_message.strip():
            llm_content = last_user_message

        _response_status = (
            "interrupted" if session.interrupt_reason
            else "error" if execution_error
            else "ok"
        )

        # Log final agent response at INFO level
        if llm_content.strip() and _response_status == "ok":
            logger.info("[%s] ── AGENT -> USER ──────────────────────────────────", self.agent_id)
            for _line in llm_content.splitlines() or [llm_content]:
                logger.info("[%s]   %s", self.agent_id, _line)

        response_payload = {
            "agent_id": self.agent_id,
            "status": _response_status,
            "content": llm_content,
            "tool_result": tool_result,
            "tool_results": tool_results,
            "tool_events": tool_events,
            "usage": session.token_usage,
        }
        if execution_error:
            response_payload["error"] = str(execution_error)
        if session.interrupt_reason:
            response_payload["interrupt_reason"] = session.interrupt_reason

        # User output handled by Mealy observability machine (old hook removed)
        # The observability machine emits events during llm_call/tool_call

        # Persist the completed turn to SessionContract so the next handle_task()
        # call can reload conversation history and the LLM retains context.
        # We record the minimal pair: user message + final assistant response.
        # Tool calls / tool results are part of the internal loop and are already
        # observable via the OTel trace; they are not duplicated here to keep
        # SessionState lightweight (conversation log, not execution log).
        if _session_state is not None and _session_store is not None and llm_content.strip():
            _session_state.append_turn("user", user_prompt)
            _session_state.append_turn("assistant", llm_content)
            try:
                _session_store.save_session(_session_state)
            except Exception as _exc:
                logger.warning("[%s] Failed to save session state: %s", self.agent_id, _exc)

        # Post-execution observability handled by Mealy product (old hook removed)
        # Spans are managed by the observability machine throughout the execution

        # Emit sys_stats trace event for extract_trace_stats pipeline step.
        if self.stats._enabled:
            _stats_snap = self.stats.snapshot()
            self.recorder.emit({
                "kind": "sys_stats",
                "agent_id": self.agent_id,
                "run_id": run_id,
                "stats": _stats_snap,
            })
            # File sink: write stats-<agent_id>.json alongside events.jsonl
            # so downstream pipeline steps can consume it as a typed artifact.
            if self._run_output_dir:
                import json as _json
                _stats_path = Path(self._run_output_dir) / "traces" / f"stats-{self.agent_id}.json"
                _stats_path.parent.mkdir(parents=True, exist_ok=True)
                _stats_path.write_text(
                    _json.dumps(_stats_snap, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )

        self._notify_observe_sdk(
            "post_execution",
            response_payload,
            run_id=run_id,
            session_id=session.session_id,
            parent_exec_call_id=_parent_exec_call_id,
            status=_response_status,
            task_metadata=_task_metadata,
            app_spec=self.config.get("_app_spec") or {},
        )
        self._emit_trace_event(
            "execution_end",
            call_id=_execution_call_id,
            parent_call_id=_parent_exec_call_id,
            session_id=session.session_id,
            status=_response_status,
            output=llm_content,
            response=response_payload,
            usage=session.token_usage,
            duration_ms=round((time.perf_counter() - _execution_start) * 1000, 3),
        )
        self._current_execution_call_id = ""
        self._current_session_id = ""
        return response_payload


# MasRuntime moved to mas_runtime.py for modularity
from .mas_runtime import MasRuntime  # noqa: F401

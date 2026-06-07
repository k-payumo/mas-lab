# LAYER: L5 — Agent Session  (OS analogue: Process + Address Space)
# -------------------------------------------------------------------
# AgentRuntime is the production orchestrator.  It wires together:
#   L1: AgentMainLoop + MealyMachine (via BaseAgent)
#   L2: HookPlane (phase-ordered SECURITY → TRANSFORMATION → OBSERVABILITY)
#   L3: Contracts (ToolContract, PromptContract, MemoryContract, …)
#   L4: Plugins (TypeA drivers, TypeB sub-Mealy, TypeC policy, TypeD patterns,
#               TypeE observability)
#
# §16.1 compliance: loop body delegates to BaseAgent.llm_call() / tool_call()
# so L4 plugins are decoupled from L5 internals.  Mealy machine lifecycle
# events are fired via AgentMainLoop.send_event() per task invocation.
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
from .contracts.dp_contract import DesignPatternContract, DPAction, DPPhase, AgentExecutor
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


class _RuntimeExecutor(AgentExecutor):
    """Private Level 2 executor wrapping an ``AgentRuntime`` instance.

    Handed to ``DesignPatternContract.run()`` so a DP can call the LLM and
    tools without going through the runtime's default Mealy-machine loop.
    The ``tool_results`` list accumulates every tool call made via this
    executor so the runtime can surface them in its return value.
    """

    def __init__(
        self,
        agent: "AgentRuntime",
        messages: "List[Dict[str, Any]]",
        model: str,
        temperature: "float | None",
        max_tokens: "int | None",
    ) -> None:
        self._agent = agent
        self._messages = messages
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self.tool_results: "List[Dict[str, Any]]" = []

    # --- AgentExecutor interface ---

    @property
    def available_tools(self) -> "List[Dict[str, Any]]":
        return self._agent.tool_provider.list_tools()

    @property
    def messages(self) -> "List[Dict[str, Any]]":
        return self._messages

    def call_llm(
        self,
        messages: "List[Dict[str, Any]] | None" = None,
        **kwargs: "Any",
    ) -> "LLMResponse":
        return self._agent.llm_call(
            messages if messages is not None else self._messages,
            model=kwargs.get("model", self._model),
            temperature=kwargs.get("temperature", self._temperature),
            max_tokens=kwargs.get("max_tokens", self._max_tokens),
            tools=kwargs.get("tools"),
        )

    def call_tool(self, tool_name: str, arguments: "Dict[str, Any]") -> "Any":
        result = self._agent.tool_call(tool_name, arguments)
        self.tool_results.append({"tool": tool_name, "result": result})
        return result


class _CompositeModelProvider:
    """Routes LLM calls to the registered ``ModelAccessContract`` plugin.

    Resolution order:
    1. ``model_id_or_name`` found in the model registry → use the declared
       provider with the spec's temperature/max_tokens.
    2. Unknown name → forward to the first available provider as a raw model
       name string (backward-compat for direct ``model_provider.complete()``
       calls that bypass ``AgentRuntime.llm_call()``).
    """

    def __init__(self, plugins: Any, models: "Dict[str, ModelSpec]") -> None:
        self._plugins = plugins
        self._models = models

    def list_models(self) -> "List[ModelSpec]":
        return list(self._models.values())

    @property
    def available(self) -> bool:
        providers = self._plugins.get_plugins_by_type(ModelAccessContract)
        return any(p.available for p in providers)

    def supports_tool_calling_for(self, model_id_or_name: str) -> bool:
        """Return True when the provider that would serve *model_id_or_name*
        declares native tool-calling support."""
        spec = self._models.get(model_id_or_name)
        if spec:
            try:
                provider = self._find_provider(spec.provider)
                return provider.supports_tool_calling
            except RuntimeError:
                return False
        # Fallback: first available provider
        for p in self._plugins.get_plugins_by_type(ModelAccessContract):
            if p.available:
                return p.supports_tool_calling
        return False

    def _find_provider(self, provider_id: str) -> "ModelAccessContract":
        for p in self._plugins.get_plugins_by_type(ModelAccessContract):
            if p.provider_id == provider_id and p.available:
                return p
        raise RuntimeError(
            f"No available ModelAccessContract for provider '{provider_id}'"
        )

    def complete(
        self,
        model_id_or_name: str,
        messages: "List[Dict[str, Any]]",
        temperature: "float | None" = None,
        max_tokens: "int | None" = None,
        tools: "Optional[List[Dict[str, Any]]]" = None,
    ) -> "LLMResponse":
        spec = self._models.get(model_id_or_name)
        if spec:
            provider = self._find_provider(spec.provider)
            return provider.complete(
                spec.model,
                messages,
                temperature if temperature is not None else spec.temperature,
                max_tokens if max_tokens is not None else spec.max_tokens,
                tools=tools,
            )
        # Fallback: treat as a raw model name and use the first available
        # provider.  This path fires when callers bypass llm_call() and
        # invoke model_provider.complete() directly with an unregistered name.
        providers = self._plugins.get_plugins_by_type(ModelAccessContract)
        for p in providers:
            if p.available:
                return p.complete(
                    model_id_or_name,
                    messages,
                    temperature if temperature is not None else _LLM_FALLBACK_TEMPERATURE,
                    max_tokens if max_tokens is not None else _LLM_FALLBACK_MAX_TOKENS,
                    tools=tools,
                )
        raise RuntimeError("No ModelAccessContract plugin available.")


class _CompositeToolProvider(ToolContract):
    """Aggregates all registered ``ToolContract`` plugins into a single interface."""

    def __init__(self, plugins: Any) -> None:
        self._plugins = plugins

    def list_tools(self) -> "List[Dict[str, Any]]":
        return self._plugins.collect_results("collect_tools")

    def call_tool(
        self, tool_name: str, arguments: "Dict[str, Any]"
    ) -> "Dict[str, Any]":
        result = self._plugins.execute_first_result(
            "execute_tool", tool_name=tool_name, arguments=arguments,
        )
        if result is None:
            raise ValueError(f"Tool '{tool_name}' not found or execution failed.")
        return result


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
        
        # Initialize Mealy product machine for governance, observability, and transformation
        # This replaces the HookPlane (L2) with a formal state machine composition.
        # Disabled by default; enabled by feature flag MAS_USE_MEALY_PRODUCT.
        self._mealy_product: Optional[Any] = None
        _enable_mealy = config.get("enable_mealy_product", False) or (
            os.environ.get("MAS_USE_MEALY_PRODUCT", "false").lower() == "true"
        )
        if _enable_mealy:
            try:
                from mas.runtime.core.mealy_product_integration import create_agent_product
                from mas.runtime.contracts.governance_machine import create_governance_machine
                from mas.runtime.contracts.observability_machine import create_observability_machine
                from mas.runtime.contracts.transformation_machine import create_transformation_machine
                
                self._mealy_product = create_agent_product(
                    governance_machine=create_governance_machine(),
                    observability_machine=create_observability_machine(),
                    transformation_machine=create_transformation_machine(),
                )
                logger.info(
                    "[%s] Mealy product machine initialized (governance, "
                    "observability, transformation)", self.agent_id
                )
            except Exception as e:
                logger.error(
                    "[%s] Failed to initialize Mealy product machine: %s. "
                    "Falling back to classic hooks.", self.agent_id, e, exc_info=True
                )
                self._mealy_product = None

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
        _hooks_applied: bool = False,
        **kwargs: Any,
    ) -> Any:
        """Issue an LLM completion via the registered ModelAccessContract."""
        logger.debug("[%s] llm_call: _mealy_product=%s, _hooks_applied=%s", self.agent_id, self._mealy_product, _hooks_applied)
        resolved_model, default_temp, default_max = self._resolve_model_params()
        final_model = model or resolved_model
        final_temperature = temperature if temperature is not None else default_temp
        final_max_tokens = max_tokens if max_tokens is not None else default_max

        # Execute Mealy pre-LLM BEFORE the _hooks_applied shortcut
        # This ensures Mealy governance & transformation run regardless of hook bypass
        if self._mealy_product:
            try:
                from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
                mealy_input = select_input_for_checkpoint("pre_llm_call")
                hook_context = {"agent_id": self.agent_id}
                hook_data = {
                    "messages": messages,
                    "model": final_model,
                }
                ctx = context_from_hook(hook_context, hook_data)
                ctx.current_input = mealy_input
                
                product_result = self._mealy_product.step(mealy_input, ctx)
                logger.debug("[%s] Mealy pre_llm_call result: %s", self.agent_id, product_result)
                
                # Log Mealy transitions at INFO level for observability
                logger.info("[%s] ⏱ pre_llm_call (3 machines):", self.agent_id)
                for machine_id, (state, output) in product_result.items():
                    logger.info("[%s]   %s: → %s", self.agent_id, machine_id, state)
            except Exception as e:
                logger.warning("[%s] Mealy product execution failed, falling back to hooks: %s", self.agent_id, e)

        if _hooks_applied:
            response = self.model_provider.complete(
                final_model,
                messages,
                final_temperature,
                final_max_tokens,
                tools=tools,
            )
            
            # Execute Mealy post-LLM even in the hooks-applied shortcut path
            if self._mealy_product:
                try:
                    from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
                    mealy_input = select_input_for_checkpoint("post_llm_call")
                    hook_context = {"agent_id": self.agent_id}
                    post_data = {
                        "content": response.content,
                        "usage": response.usage,
                        "tool_calls": response.tool_calls,
                        "model": final_model,
                    }
                    if hasattr(response, 'thinking') and response.thinking:
                        post_data["thinking"] = response.thinking
                    ctx = context_from_hook(hook_context, post_data)
                    ctx.current_input = mealy_input
                    
                    product_result = self._mealy_product.step(mealy_input, ctx)
                    logger.debug("[%s] Mealy post_llm_call result: %s", self.agent_id, product_result)
                    
                    # Log Mealy transitions at INFO level for observability
                    logger.info("[%s] ⏱ post_llm_call (3 machines):", self.agent_id)
                    for machine_id, (state, output) in product_result.items():
                        logger.info("[%s]   %s: → %s", self.agent_id, machine_id, state)
                except Exception as e:
                    logger.warning("[%s] Mealy product post-LLM execution failed: %s", self.agent_id, e)
            
            return response

        hook_context = {"agent_id": self.agent_id}
        all_tools = self.tool_provider.list_tools()
        hook_data = {
            "messages": messages,
            "model": final_model,
            "available_tools": all_tools,
        }
        
        # Execute Mealy product machine (governance, observability, transformation) if enabled
        if self._mealy_product:
            try:
                from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
                mealy_input = select_input_for_checkpoint("pre_llm_call")
                ctx = context_from_hook(hook_context, hook_data)
                ctx.current_input = mealy_input
                
                product_result = self._mealy_product.step(mealy_input, ctx)
                logger.debug("[%s] Mealy pre_llm_call result: %s", self.agent_id, product_result)
                
                # Log Mealy transitions at INFO level for observability
                logger.info("[%s] ⏱ pre_llm_call (3 machines):", self.agent_id)
                for machine_id, (state, output) in product_result.items():
                    logger.info("[%s]   %s: → %s", self.agent_id, machine_id, state)
            except Exception as e:
                logger.warning("[%s] Mealy product execution failed, falling back to hooks: %s", self.agent_id, e)
        # T5: compute tool activation provenance metadata
        _tools_after_list = (hook_data or {}).get("available_tools", [])
        _tools_after = {t["name"] for t in _tools_after_list}
        _filtered_out = _tools_before - _tools_after
        if _filtered_out or any(t.get("_provenance") for t in _tools_after_list):
            if hook_data is None:
                hook_data = {}
            hook_data["_tool_activation_metadata"] = {
                "eligible_count": len(_tools_before),
                "selected_count": len(_tools_after),
                "filtered_out": sorted(_filtered_out),
                "provenance_map": {
                    t["name"]: t.get("_provenance", "unknown")
                    for t in _tools_after_list
                },
            }
        # Fire post_context_assembly for observability plugins (LLMCall spans).
        # This hook is read-only — plugins MUST NOT mutate the payload.
        _ctx_asm_data = {
            "messages": (hook_data or {}).get("messages", messages),
            "model": (hook_data or {}).get("model", final_model),
        }
        self.plugins.execute_hooks("post_context_assembly", _ctx_asm_data, **hook_context)

        # ResourceEmulationPlugin may have injected a cached response via pre_llm_call.
        _cached_llm = (hook_data or {}).get("_cached_response")
        if _cached_llm is not None:
            logger.debug("[%s] LLM cache HIT (call_llm path)", self.agent_id)
            response = _cached_llm
        else:
            import time as _time
            _llm_start = _time.perf_counter()
            _llm_error = False
            try:
                response = self.model_provider.complete(
                    (hook_data or {}).get("model", final_model),
                    (hook_data or {}).get("messages", messages),
                    final_temperature,
                    final_max_tokens,
                    tools=tools,
                )
            except Exception:
                _llm_error = True
                raise
            finally:
                _llm_elapsed = (_time.perf_counter() - _llm_start) * 1000
                _llm_model = (hook_data or {}).get("model", final_model)
                _usage = {} if _llm_error else getattr(response, "usage", {}) or {}
                self.stats.record_llm_call(
                    _llm_model,
                    _llm_elapsed,
                    prompt_tokens=_usage.get("prompt_tokens", 0) if isinstance(_usage, dict) else getattr(_usage, "prompt_tokens", 0),
                    completion_tokens=_usage.get("completion_tokens", 0) if isinstance(_usage, dict) else getattr(_usage, "completion_tokens", 0),
                    originator="agent",
                    error=_llm_error,
                )
        # Record budget usage via typed contract (not hook bus).
        try:
            from mas.runtime.contracts.budget_contract import BudgetContract
            _budget = self.plugins.get_plugin_by_type(BudgetContract)
            if _budget is not None:
                _budget.record_llm_call(
                    (hook_data or {}).get("messages", messages),
                    response,
                    **hook_context,
                )
        except Exception:
            pass
        post_data = {
            "content": response.content,
            "usage": response.usage,
            "tool_calls": response.tool_calls,
            "model": final_model,
        }
        if response.thinking:
            post_data["thinking"] = response.thinking
        
        # Execute Mealy product machine post-LLM (observability, fail-open)
        if self._mealy_product:
            try:
                from mas.runtime.core.plugin_adapter import select_input_for_checkpoint, context_from_hook
                mealy_input = select_input_for_checkpoint("post_llm_call")
                ctx = context_from_hook(hook_context, post_data)
                ctx.current_input = mealy_input
                
                product_result = self._mealy_product.step(mealy_input, ctx)
                logger.debug("[%s] Mealy post_llm_call result: %s", self.agent_id, product_result)
                
                # Log Mealy transitions at INFO level for observability
                logger.info("[%s] ⏱ post_llm_call (3 machines):", self.agent_id)
                for machine_id, (state, output) in product_result.items():
                    logger.info("[%s]   %s: → %s", self.agent_id, machine_id, state)
            except Exception as e:
                logger.warning("[%s] Mealy product post-LLM execution failed: %s", self.agent_id, e)
        
        post_data = self.plugins.execute_hooks("post_llm_call", post_data, **hook_context)
        if post_data:
            response.content = post_data.get("content", response.content)
            response.usage = post_data.get("usage", response.usage)
            response.tool_calls = post_data.get("tool_calls", response.tool_calls)
            if "thinking" in post_data:
                response.thinking = post_data.get("thinking")
        return response

    def tool_call(self, tool_name: str, arguments: dict, _hooks_applied: bool = False, **kwargs: Any) -> Any:
        """Invoke a tool via the registered ToolContract."""
        if _hooks_applied:
            return self.tool_provider.call_tool(tool_name, arguments)

        hook_context = {
            "tool_name": tool_name,
            "agent_id": self.agent_id,
            "tool_category": kwargs.get("tool_category", "data"),
        }
        hook_data = {"arguments": arguments}
        hook_data = self.plugins.execute_hooks("pre_tool_call", hook_data, **hook_context)
        import time as _time
        _tool_start = _time.perf_counter()
        _tool_error = False
        try:
            result = self.tool_provider.call_tool(
                tool_name,
                (hook_data or {}).get("arguments", arguments),
            )
        except Exception:
            _tool_error = True
            raise
        finally:
            self.stats.record_tool_call(
                tool_name,
                (_time.perf_counter() - _tool_start) * 1000,
                error=_tool_error,
            )
        post_data = self.plugins.execute_hooks(
            "post_tool_call",
            {"result": result},
            **hook_context,
        )
        return (post_data or {}).get("result", result)

    def memory_read(self, key: str, **kwargs: Any) -> Any:
        """Read from memory via MemoryContract; returns None if unavailable."""
        hook_data = self.plugins.execute_hooks(
            "pre_memory_read",
            {"key": key, "query": kwargs},
            agent_id=self.agent_id,
        )
        final_key = (hook_data or {}).get("key", key)
        final_query = (hook_data or {}).get("query", kwargs)
        try:
            result = self.memory_provider.read_memory(final_key, **final_query)
        except RuntimeError:
            result = None
        post_data = self.plugins.execute_hooks(
            "post_memory_read",
            result,
            agent_id=self.agent_id,
            key=final_key,
            status="success",
        )
        return result if post_data is None else post_data

    def memory_write(self, key: str, value: Any, **kwargs: Any) -> None:
        """Write to memory via MemoryContract; no-op if unavailable."""
        hook_data = self.plugins.execute_hooks(
            "pre_memory_store",
            {"key": key, "value": value, "metadata": kwargs},
            agent_id=self.agent_id,
            memory_type=key,
        )
        final_value = value
        if isinstance(hook_data, dict):
            final_value = hook_data.get("value", value)
        try:
            self.memory_provider.write_memory(key, {"value": final_value})
            self.plugins.execute_hooks(
                "post_memory_store",
                {"key": key, "value": final_value},
                agent_id=self.agent_id,
                memory_type=key,
                status="success",
            )
        except RuntimeError:
            pass

    def send_message(self, recipient_id: str, message: Any, **kwargs: Any) -> None:
        """Send a message to another agent via the transport bus."""
        if self.transport_bus is None:
            raise RuntimeError(
                f"send_message() called by '{self.agent_id}' but no transport bus is configured."
            )
        event = {
            "source_agent_id": self.agent_id,
            "target_agent_id": recipient_id,
            "message_type": kwargs.get("message_type", "direct"),
            "task": message,
            "context": kwargs,
        }
        self.plugins.execute_hooks("pre_agent_communication", event)
        self.transport_bus.send(recipient_id, message)
        event["status"] = "sent"
        self.plugins.execute_hooks("post_agent_communication", event)

    # -- User I/O helpers ------------------------------------------------

    def get_user_input(self, prompt: str) -> str:
        if not self.is_entry_agent:
            return prompt
        raw_input = input(f"\n{prompt}: ")
        hook_data = self.plugins.execute_hooks(
            "user_input",
            {"prompt": prompt, "input": raw_input, "source": "user"},
            prompt=prompt,
            source="user",
            agent_id=self.agent_id,
        )
        if isinstance(hook_data, dict):
            return str(hook_data.get("input", raw_input))
        return raw_input

    def send_user_output(self, message: str, message_type: str = "info") -> None:
        payload = self.plugins.execute_hooks(
            "user_output",
            {
                "message": message,
                "message_type": message_type,
                "delivery_mode": "direct_user" if self.is_entry_agent else "delegated_agent_output",
            },
            event_type="delegated_agent_output" if not self.is_entry_agent else "user_output",
            agent_id=self.agent_id,
            message_type=message_type,
        )
        final_payload = payload if isinstance(payload, dict) else {"message": message, "message_type": message_type}
        if not self.is_entry_agent:
            return
        prefix_map = {"info": "i", "warning": "warn", "error": "error", "success": "ok", "debug": "debug"}
        final_type = final_payload.get("message_type", message_type)
        prefix = prefix_map.get(final_type, "msg")
        logger.info("[%s] %s", prefix, final_payload.get('message', message))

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
        if model_spec:
            return model_spec.model, model_spec.temperature, model_spec.max_tokens
        return (
            self.config.get("llm_model", "gpt-4"),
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
        self.plugins.execute_hooks(
            "tool_event",
            event.to_dict(),
            tool_name=tool_name,
            agent_id=self.agent_id,
            run_id=tc.get("run_id"),
            step=tc.get("step"),
            session_id=tc.get("session_id"),
            tool_category=tc.get("tool_category", "data"),
            event_name=event.name,
            is_delegation=tc.get("is_delegation", False),
        )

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
        """Run the LLM step loop and return its outputs.

        ``messages`` is mutated in-place.  ``state.step_index`` and
        ``session.dp_state``, ``session.token_usage``, and call tracking on
        ``session`` are all updated during execution.
        """
        llm_content = ""
        last_user_message = ""
        tool_result: Dict[str, Any] | None = None
        tool_results: List[Dict[str, Any]] = []
        tool_events: List[Dict[str, Any]] = []
        execution_error: Exception | None = None
        # Fallback: last internal reasoning content in case the loop exhausts steps
        # without producing a "final" action (e.g. CoT plan runs out of max_steps).
        _last_content_fallback: str = ""

        # Level 2 IoC: DesignPatternContract.run() returns NotImplemented by default
        # ("use the standard Mealy loop below").  Override it in a DP subclass to
        # gain full control of LLM + tool dispatch.
        if self.pattern is not None:
            _l2_executor = _RuntimeExecutor(self, messages, model, temperature, max_tokens)
            _l2_result = self.pattern.run({"user_message": user_prompt}, _l2_executor)
            if _l2_result is not NotImplemented and _l2_result is not None:
                return (str(_l2_result), "", None, _l2_executor.tool_results, [], None)

        try:
            for step in range(loop_start, steps):
                state.step_index = step
                self.control.check_signals(state)

                # PAUSED check — the session may have been suspended externally
                # (debugger / HITL).  Break gracefully without emitting an error.
                if session.paused:
                    logger.info(
                        "[%s] session PAUSED at step %d — suspending loop",
                        self.agent_id, step,
                    )
                    break

                session.mealy_state = "reasoning"

                # LLM call (via plugin) — expose live DPState so observability plugins can read
                # current_phase / dp_id directly (Classe C — no inference).
                # dp_state is session-scoped so concurrent sessions stay isolated.
                state.dp_state = session.dp_state
                # Expose the full ExecutionSession so plugins can inspect
                # pending calls, Mealy state, and call type without guesswork.
                state.execution_session = session
                hook_context = {"step": step, "agent_id": self.agent_id, "state": state, "session_id": session.session_id}
                hook_data = {
                    "messages": messages,
                    "model": model,
                    # Expose tool list so design-pattern plugins can include it
                    # in the system prompt and prevent the LLM from hallucinating
                    # tools that don't exist.
                    "available_tools": self.tool_provider.list_tools(),
                }
                hook_data = self.plugins.execute_hooks("pre_llm_call", hook_data, **hook_context)
                final_messages = hook_data.get("messages", messages) if hook_data else messages
                final_model = hook_data.get("model", model) if hook_data else model

                # Fire post_context_assembly for observability plugins (LLMCall spans).
                _ctx_asm_data = {
                    "messages": final_messages,
                    "model": final_model,
                }
                self.plugins.execute_hooks("post_context_assembly", _ctx_asm_data, **hook_context)

                # Log the last message added to the context (single truncated line).
                _last_msg = final_messages[-1] if final_messages else {}
                _last_content = _last_msg.get("content") or ""
                if isinstance(_last_content, list):  # multi-part content arrays (some providers)
                    _last_content = " ".join(
                        p.get("text", "") for p in _last_content if isinstance(p, dict)
                    )
                _preview = _last_content.replace("\n", " ").strip()
                _preview = _preview if len(_preview) <= 120 else _preview[:120] + "…"
                logger.info("[%s] AGENT -> LLM [%d/%d]: %s", self.agent_id, step + 1, steps, _preview)

                if not self.model_provider.available:
                    logger.error(
                        "[%s] LLM unavailable — no model access plugin is ready. "
                        "Check your flavour.yaml (api_base, api_key_env) and "
                        "that the env var holding your API key is set.",
                        self.agent_id,
                    )
                    llm_content = "LLM unavailable: no model access plugin is ready."
                    break

                # ResourceEmulationPlugin (or legacy cache) may have pre-supplied
                # a cached response via hook_data.  Checking here avoids the live
                # LLM call on cache hits while preserving the full hook chain
                # (budget checks, instrumentation, etc.) for both paths.
                _cached_resp = hook_data.get("_cached_response") if hook_data else None

                # Build OpenAI-format tool specs for native function calling so the
                # model fills in arguments structurally (no JSON-in-text parsing).
                # Only pass tools= when the active provider declares support for it.
                _available_tools = hook_data.get("available_tools", []) if hook_data else []
                _use_native_tools = (
                    bool(_available_tools)
                    and self.model_provider.supports_tool_calling_for(final_model)
                )

                _native_tools = (
                    [
                        {
                            "type": "function",
                            "function": {
                                "name": t["name"],
                                "description": t.get("description", ""),
                                "parameters": _normalize_tool_params(
                                    t.get(
                                        "parameters",
                                        t.get("input_schema", {}),
                                    )
                                ),
                            },
                        }
                        for t in _available_tools
                    ]
                    if _use_native_tools else None
                )

                if _cached_resp is not None:
                    response = _cached_resp
                    logger.debug("[%s] LLM cache HIT  step=%d", self.agent_id, step + 1)
                else:
                    response = self.llm_call(
                        final_messages,
                        model=final_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        tools=_native_tools,
                        _hooks_applied=True,
                    )
                    # Record budget usage via typed contract (not hook bus).
                    # check_llm_call was already fired by ctx_assembler above.
                    try:
                        from mas.runtime.contracts.budget_contract import BudgetContract
                        _budget_loop = self.plugins.get_plugin_by_type(BudgetContract)
                        if _budget_loop is not None:
                            _budget_loop.record_llm_call(final_messages, response, **hook_context)
                    except Exception:
                        pass
                content = response.content
                step_usage = response.usage
                # Build a readable one-liner: prepend "[tool_calls: …]" when the
                # model returned structured calls instead of plain text (content
                # is intentionally empty in that case).
                _tc_part = ""
                if response.tool_calls:
                    _tc_names = ", ".join(tc["name"] for tc in response.tool_calls)
                    _tc_part = f"[tool_calls: {_tc_names}] "
                truncated_content = content if len(content) <= 150 else content[:150] + "..."
                logger.info("[%s] LLM -> AGENT: %s%s", self.agent_id, _tc_part, truncated_content)
                # Full content visible at -vv (DEBUG).
                logger.debug("[%s] LLM -> AGENT (full): %s", self.agent_id, content or "(empty)")

                hook_data = {"content": content, "usage": step_usage, "tool_calls": response.tool_calls, "model": final_model}
                if response.thinking:
                    hook_data["thinking"] = response.thinking
                # Include cumulative_usage so budget_threshold policies can evaluate total spend
                hook_data["cumulative_usage"] = dict(session.token_usage)
                hook_data = self.plugins.execute_hooks("post_llm_call", hook_data, **hook_context)
                content = hook_data.get("content", content) if hook_data else content

                # Accumulate usage into session (session-scoped, not agent-scoped)
                for k in session.token_usage:
                    session.token_usage[k] += step_usage.get(k, 0)

                # Native tool calling (OpenAI function-calling): execute structured tool_calls
                # without text parsing and loop back so the model synthesises a final answer.
                if response.tool_calls:
                    # Append assistant turn with tool_calls in OpenAI wire format.
                    messages.append({
                        "role": "assistant",
                        "content": response.content or None,
                        "tool_calls": [
                            {
                                "id": _tc["id"],
                                "type": "function",
                                "function": {
                                    "name": _tc["name"],
                                    "arguments": json.dumps(_tc["arguments"]),
                                },
                            }
                            for _tc in response.tool_calls
                        ],
                    })
                    _tool_cat_idx: Dict[str, str] = {
                        t["name"]: t.get("tool_category", "data")
                        for t in self.tool_provider.list_tools()
                    }
                    # Open barrier for all N tool calls dispatched in this step.
                    # Each call will register its result; after the loop the barrier
                    # is closed and the results are available in dispatch order.
                    # barrier_id is a stable UUID propagated into every tool_call_start
                    # KG event so the trajectory renderer can identify co-dispatched
                    # calls from the KG without relying on timestamp proximity.
                    n_calls = len(response.tool_calls)
                    barrier_id = session.open_barrier([tc["id"] for tc in response.tool_calls])
                    # COLLECTING when N > 1 parallel calls in flight; ACTING for single.
                    session.parallel_pending = n_calls
                    session.mealy_state = "collecting" if n_calls > 1 else "acting"

                    # --- Pre-hooks (sequential — hooks may share state/locks) ---
                    _prepared: List[Dict[str, Any]] = []
                    for _tc_data in response.tool_calls:
                        _tc_name = _tc_data["name"]
                        _tc_args = _tc_data["arguments"]
                        _tc_id = _tc_data["id"]
                        _tc_is_delegation = _tc_name.startswith("delegate_to_")
                        _tc_ctx = {
                            "tool_name": _tc_name,
                            "agent_id": self.agent_id,
                            "run_id": state.run_id,
                            "step": step,
                            "session_id": session.session_id,
                            "tool_category": _tool_cat_idx.get(_tc_name, "data"),
                            "is_delegation": _tc_is_delegation,
                            "state": state,
                            # barrier_id is non-None only when N>1 co-dispatched calls.
                            # The observability plugin embeds it in tool_call_start events
                            # so the KG explicitly marks which calls form a parallel group.
                            "barrier_id": barrier_id if n_calls > 1 else None,
                        }
                        _tc_pending = session.dispatch_call(
                            _tc_name,
                            CallType.DELEGATION if _tc_is_delegation else CallType.TOOL,
                            _tc_args,
                            call_id=_tc_id,
                        )
                        _hd = {"arguments": _tc_args}
                        try:
                            _hd = self.plugins.execute_hooks("pre_tool_call", _hd, **_tc_ctx)
                        except Exception as _pre_exc:
                            from mas.runtime.contracts.base import PolicySkip
                            if isinstance(_pre_exc, PolicySkip):
                                _skip_result = _pre_exc.synthetic_result
                                _skip_str = str(_skip_result)
                                logger.info(
                                    "[%s] GOVERNANCE SKIP for '%s' (policy=%s) → injecting synthetic: %s",
                                    self.agent_id, _tc_name, _pre_exc.policy_name, _skip_str[:200],
                                )
                                messages.append({
                                    "role": "tool",
                                    "tool_call_id": _tc_id,
                                    "content": _skip_str,
                                })
                                session.resolve_call(_tc_pending.call_id, _skip_result)
                                n_calls -= 1
                                session.parallel_pending = max(0, session.parallel_pending - 1)
                                continue
                            raise
                        _exec_args = _hd.get("arguments", _tc_args) if _hd else _tc_args
                        _prepared.append({
                            "tc_data": _tc_data,
                            "tc_name": _tc_name,
                            "tc_id": _tc_id,
                            "tc_is_delegation": _tc_is_delegation,
                            "tc_ctx": _tc_ctx,
                            "exec_args": _exec_args,
                            "pending_call": _tc_pending,
                        })
                        _tc_call_label = "DELEGATION" if _tc_is_delegation else "TOOL"
                        _args_str = str(_exec_args)
                        _args_preview = _args_str if len(_args_str) <= 200 else _args_str[:200] + "\u2026"
                        logger.info("[%s] AGENT -> %s (%s): %s", self.agent_id, _tc_call_label, _tc_name, _args_preview)

                    # --- Parallel execution (I/O-bound: threads are appropriate) ---
                    def _exec_tool(item: Dict[str, Any]) -> Any:
                        try:
                            return self.tool_call(item["tc_name"], item["exec_args"], _hooks_applied=True)
                        except (ValueError, KeyError) as _exc:
                            known_tools = [t["name"] for t in self.tool_provider.list_tools()]
                            logger.warning(
                                "[%s] tool '%s' not found (available: %s)",
                                self.agent_id, item["tc_name"], known_tools,
                            )
                            return {"status": "error", "error": str(_exc)}

                    _results: Dict[str, Any] = {}
                    if n_calls == 1:
                        item = _prepared[0]
                        _results[item["tc_id"]] = _exec_tool(item)
                    else:
                        with concurrent.futures.ThreadPoolExecutor(
                            max_workers=n_calls, thread_name_prefix=f"tools-{self.agent_id}"
                        ) as _pool:
                            _futs = {
                                _pool.submit(_exec_tool, item): item
                                for item in _prepared
                            }
                            for _fut in concurrent.futures.as_completed(_futs):
                                _item = _futs[_fut]
                                try:
                                    _results[_item["tc_id"]] = _fut.result()
                                except Exception as _exc:
                                    _results[_item["tc_id"]] = {"status": "error", "error": str(_exc)}
                                session.parallel_pending -= 1

                    # --- Post-hooks + message assembly (sequential, original order) ---
                    for item in _prepared:
                        _tc_name = item["tc_name"]
                        _tc_id = item["tc_id"]
                        _tc_is_delegation = item["tc_is_delegation"]
                        _tc_ctx = item["tc_ctx"]
                        _tc_pending = item["pending_call"]
                        _tc_call_label = "DELEGATION" if _tc_is_delegation else "TOOL"
                        _tc_raw_result = _results.get(_tc_id, {"status": "error", "error": "no result"})
                        _tc_result, _tc_emitted_events = self._normalize_tool_result(
                            _tc_name,
                            _tc_raw_result,
                            _tc_ctx,
                        )
                        tool_events.extend(_tc_emitted_events)
                        tool_result = _tc_result

                        session.resolve_call(_tc_pending.call_id, _tc_result)
                        session.add_barrier_result(_tc_pending.call_id, _tc_result)

                        _hd = {"result": _tc_result}
                        _hd = self.plugins.execute_hooks("post_tool_call", _hd, **_tc_ctx)
                        _tc_result = _hd.get("result", _tc_result) if _hd else _tc_result

                        logger.info(
                            "[%s] %s (%s) -> AGENT: %s",
                            self.agent_id, _tc_call_label, _tc_name,
                            str(_tc_result) if len(str(_tc_result)) <= 300 else str(_tc_result)[:300] + "\u2026",
                        )
                        tool_results.append({"tool": _tc_name, "result": _tc_result})
                        _result_str = self._tool_result_message(_tc_name, _tc_result)
                        if len(_result_str) > 2000:
                            _result_str = _result_str[:2000] + "...(truncated)"
                        messages.append({
                            "role": "tool",
                            "tool_call_id": _tc_id,
                            "content": _result_str,
                        })

                        # Provenance: every tool result that enters the context
                        # window is a context part and must go through the same
                        # ContextContract as static injections.  Emit a full
                        # context_part_contributed event so the L4 provenance
                        # chain is complete regardless of access mechanism
                        # (tool_call vs. deterministic injection).
                        # tool_result_injected is kept for backward compatibility
                        # but carries no additional information beyond what the
                        # context_part_contributed already records.
                        if self.recorder is not None:
                            _cpc_ts = time.time()
                            _token_est = len(_result_str) // 4  # ~4 chars/token approximation
                            _tc_status = _tc_result.get("status", "ok") if isinstance(_tc_result, dict) else "ok"
                            self.recorder.emit({
                                "kind": "context_part_contributed",
                                "agent_id": self.agent_id,
                                "timestamp": _cpc_ts,
                                # part identity
                                "part_id": _tc_id,
                                "source": _tc_name,
                                "section_id": f"tool_result/{_tc_name}/{step}",
                                # L4 provenance ontology
                                "retrieval": "dynamic",
                                "decision": "llm:stochastic",
                                "source_type": "delegation" if _tc_is_delegation else "tool",
                                "access_mechanism": "tool_call",
                                "cause": "llm",
                                "cause_type": "stochastic",
                                # placement in the context window
                                "placement": "tool_result",
                                "token_estimate": _token_est,
                                "retained": True,
                                "content": _result_str,
                                # traceability links
                                "tool_call_id": _tc_id,
                                "step": step,
                                "status": _tc_status,
                                "barrier_id": barrier_id if n_calls > 1 else None,
                                "is_delegation": _tc_is_delegation,
                                # actor chain: LLM caused the tool call; runtime injected the result
                                "actor": "llm",
                                "via": "tool_call",
                                "trigger": "tool_call_end",
                            })
                            # Keep tool_result_injected for backward compatibility.
                            self.recorder.emit({
                                "kind": "tool_result_injected",
                                "agent_id": self.agent_id,
                                "timestamp": _cpc_ts,
                                "tool_call_id": _tc_id,
                                "tool_name": _tc_name,
                                "mechanism": "tool_call",
                                "source_type": "tool",
                                "step": step,
                                "is_delegation": _tc_is_delegation,
                                "status": _tc_status,
                                "barrier_id": barrier_id if n_calls > 1 else None,
                            })

                    # All N calls complete — close the barrier.  The ordered results
                    # are available for observability/plugins; the Mealy BARRIER_COMPLETE
                    # transition signals that the acting step is fully resolved.
                    if n_calls == 1:
                        session.parallel_pending = 0
                    if session.barrier_satisfied():
                        _barrier_results = session.close_barrier()
                        session.mealy_state = "reasoning"
                        logger.debug(
                            "[%s] barrier closed (%d results): %s",
                            self.agent_id,
                            len(_barrier_results),
                            [r["call_id"] for r in _barrier_results],
                        )
                    # Generic termination signal: when the model returns finish_reason
                    # "stop" (or Anthropic "end_turn") alongside tool_calls, it signals
                    # that the current turn is its last — it does not expect another LLM
                    # call after receiving the tool results.  This prevents infinite
                    # re-entry loops where the model re-reads its own MANDATORY WORKFLOW
                    # prompt and restarts from step 1.
                    _fr = getattr(response, "finish_reason", None)
                    if _fr in ("stop", "end_turn") and response.content and response.content.strip():
                        logger.info(
                            "[%s] finish_reason=%r with non-empty content — treating as final turn",
                            self.agent_id, _fr,
                        )
                        llm_content = response.content
                        break

                    # Terminal-tool detection (native path): send_to_caller is the single
                    # explicit termination signal for all agents.  The agent does not need to
                    # know whether it is an entry agent or a sub-agent; the runtime routes
                    # the result to the correct endpoint via allow_user_output (is_entry_agent).
                    # Transport-agnostic: works with Local, gRPC, HTTP.
                    _terminal_sent = None
                    for _ti in _prepared:
                        if _ti["tc_name"] == "send_to_caller":
                            _tr = _results.get(_ti["tc_id"], {})
                            if isinstance(_tr, dict):
                                if _tr.get("content"):
                                    _terminal_sent = str(_tr["content"])
                                elif (
                                    _tr.get("result_mode") == "inline"
                                    and isinstance(_tr.get("result"), dict)
                                    and _tr["result"].get("content")
                                ):
                                    _terminal_sent = str(_tr["result"]["content"])
                                break
                    if _terminal_sent:
                        llm_content = _terminal_sent
                        if allow_user_output:
                            last_user_message = llm_content
                        logger.info(
                            "[%s] send_to_caller in native path — explicit termination",
                            self.agent_id,
                        )
                        break

                    # Level 1 IoC: advance DP phase after native tool batch.
                    if self.pattern is not None and session.dp_state is not None:
                        if session.dp_state.current_phase == DPPhase.DECIDE:
                            session.dp_state.current_phase = DPPhase.ACT
                        _batch_results = [r["result"] for r in tool_results[-len(response.tool_calls):]]
                        _batch_names = ",".join(
                            r["tool"] for r in tool_results[-len(response.tool_calls):]
                        )
                        _dp_act = DPAction(
                            action_type="tool",
                            phase=DPPhase.ACT,
                            tool_name=_batch_names,
                        )
                        session.dp_state = self.pattern.on_action_result(
                            session.dp_state, _dp_act, _batch_results
                        )
                        if not self.pattern.should_continue(session.dp_state):
                            logger.info(
                                "[%s] DP.should_continue() -> False "
                                "(step=%d, phase=%s) — breaking loop",
                                self.agent_id,
                                session.dp_state.step_id,
                                session.dp_state.current_phase.value,
                            )
                            llm_content = content or _last_content_fallback
                            break
                    # ---------------------------------------------------------------
                    continue  # loop back to LLM with tool results in context

                # --- Empty-response guard ---
                # When the LLM returns empty content (e.g. transient model refusal,
                # finish_reason='stop' with no tokens) and there are remaining steps,
                # nudge the model to respond rather than silently propagating empty.
                if not content.strip():
                    remaining = steps - step - 1
                    if remaining > 0 and self.pattern is not None:
                        logger.warning(
                            "[%s] LLM returned empty content at step %d/%d — nudging to continue",
                            self.agent_id, step + 1, steps,
                        )
                        messages.append({"role": "user", "content": (
                            "Your previous response was empty. "
                            "Please provide your analysis or call the next required tool now."
                        )})
                        continue
                    elif not content.strip():
                        # No steps left or single-shot: surface as error
                        execution_error = RuntimeError(
                            f"LLM returned empty response for agent '{self.agent_id}' "
                            f"(model={final_model!r}, finish_reason='stop'). "
                            "Check the model availability or prompt configuration."
                        )
                        llm_content = (
                            f"[Error] The language model returned an empty response. "
                            f"Please retry or check the model configuration (model={final_model!r})."
                        )
                        break

                # --- Token-limit truncation guard ---
                # finish_reason=='length' means the model hit max_tokens mid-generation.
                # Feeding truncated content into the pattern loop causes a silent loop:
                # the pattern classifies the incomplete response as 'internal' (no verdict
                # line found), pushes an "Internal Step" nudge, and re-calls the LLM which
                # again hits the token limit — repeating until max_steps.
                # Guard: warn loudly and break with the truncated content so the caller can
                # observe the issue rather than silently exhausting all steps.
                if getattr(response, "finish_reason", None) == "length":
                    logger.warning(
                        "[%s] finish_reason='length' at step %d/%d — response was truncated at "
                        "max_tokens (model=%r). Returning truncated content to prevent loop. "
                        "Increase max_tokens in the agent model spec to fix this.",
                        self.agent_id, step + 1, steps, final_model,
                    )
                    llm_content = content
                    break

                # --- Single-shot mode (no pattern) ---
                if self.pattern is None:
                    llm_content = content
                    break

                # --- Pattern-driven loop ---
                # dp_state lives on the session — not on the agent — so parallel
                # sessions each maintain their own independent DP execution state.
                if session.dp_state is None:
                    session.dp_state = self.pattern.start({"user_message": user_prompt})

                action = self.pattern.next_action(session.dp_state, content)
                if not action:
                    llm_content = content
                    break

                if action.action_type == "final":
                    llm_content = str(action.content or "")
                    trunc = llm_content if len(llm_content) <= 200 else llm_content[:200] + "..."
                    logger.info("[%s] AGENT -> USER: %s", self.agent_id, trunc)
                    break

                if action.action_type == "internal":
                    if action.content:
                        logger.info("[%s] AGENT (reasoning): %s", self.agent_id, action.content)
                        # When the pattern detected a "waiting" intermediate response,
                        # push the LLM to continue calling remaining tools immediately.
                        is_waiting = action.metadata.get("intermediate") if action.metadata else False
                        if is_waiting:
                            messages.append({"role": "user", "content": (
                                f"Intermediate reasoning noted. "
                                f"You still have tools available. "
                                f"Call the next required agent tool NOW using the JSON call format."
                            )})
                        else:
                            messages.append({"role": "user", "content": f"Internal Step: {action.content}"})
                        _last_content_fallback = action.content
                    continue

                # --- Tool dispatch (uniform - all tools via ToolContract) ---
                tool_name = str(action.tool_name or "")
                arguments = action.arguments or {}
                args_str = str(arguments)
                # Delegation tools use the "delegate_to_" prefix (DelegationContract.TOOL_PREFIX).
                # The state machine distinguishes TOOL_CALL from DELEGATION_CALL via this flag.
                _is_delegation = tool_name.startswith("delegate_to_")
                _call_label = "DELEGATION" if _is_delegation else "TOOL"
                _args_preview = args_str if len(args_str) <= 200 else args_str[:200] + "…"
                logger.info("[%s] AGENT -> %s (%s): %s", self.agent_id, _call_label, tool_name, _args_preview)
                logger.debug("[%s] AGENT -> %s (%s) full args: %s", self.agent_id, _call_label, tool_name, args_str)

                # Preserve the LLM's reasoning in conversation history so the model
                # retains context of prior steps during the synthesis phase.
                if content and content.strip():
                    messages.append({"role": "assistant", "content": content})

                effective_tool = tool_name or "noop"
                _tool_cat_idx: Dict[str, str] = {
                    t["name"]: t.get("tool_category", "data")
                    for t in self.tool_provider.list_tools()
                }
                tc = {
                    "tool_name": effective_tool,
                    "agent_id": self.agent_id,
                    "run_id": state.run_id,
                    "step": step,
                    "session_id": session.session_id,
                    "tool_category": _tool_cat_idx.get(effective_tool, "data"),
                    # Mealy output disambiguation: plugins can check is_delegation to apply
                    # different governance policies for tool calls vs agent delegations.
                    "is_delegation": _is_delegation,
                    # Expose state so post_tool_call plugins can read dp_state.current_phase.
                    # Note: on_action_result is a DesignPatternContract interface method used
                    # by compliance tests and reference_dps; the runtime manages its own loop
                    # and does not call it directly.
                    "state": state,
                }

                # Register the outbound call so governance/observability can audit it
                # and so future barrier logic (N-way parallel) can track completions.
                _pending_call = session.dispatch_call(
                    effective_tool,
                    CallType.DELEGATION if _is_delegation else CallType.TOOL,
                    arguments,
                )
                hook_data = {"arguments": arguments}
                try:
                    hook_data = self.plugins.execute_hooks("pre_tool_call", hook_data, **tc)
                except Exception as _pre_hook_exc:
                    from mas.runtime.contracts.base import PolicySkip
                    if isinstance(_pre_hook_exc, PolicySkip):
                        _skip = _pre_hook_exc
                        _skip_result = _skip.synthetic_result
                        _skip_str = str(_skip_result)
                        logger.info(
                            "[%s] GOVERNANCE SKIP for '%s' (policy=%s) → injecting synthetic: %s",
                            self.agent_id, effective_tool, _skip.policy_name, _skip_str[:200],
                        )
                        # Inject synthetic result as a tool message so the LLM sees it
                        _tc_id = tc.get("tool_call_id") or tc.get("id", "")
                        messages.append({
                            "role": "tool",
                            "tool_call_id": _tc_id,
                            "content": _skip_str,
                        })
                        session.resolve_call(_pending_call.call_id, _skip_result)
                        continue
                    raise  # re-raise non-PolicySkip hook errors
                updated_args = hook_data.get("arguments", arguments) if hook_data else arguments

                try:
                    raw_tool_result = self.tool_call(
                        effective_tool,
                        updated_args,
                        _hooks_applied=True,
                    )
                except (ValueError, KeyError) as tool_exc:
                    # Delegate error recovery to the design pattern (first-class
                    # contract operation: on_tool_error -> ERROR_RECOVERY -> DECIDE).
                    # If no pattern is active, fall back to ad-hoc feedback.
                    known_tools = [t["name"] for t in self.tool_provider.list_tools()]
                    logger.warning(
                        "[%s] tool '%s' not found (available: %s)",
                        self.agent_id, effective_tool, known_tools,
                    )
                    if self.pattern is not None and session.dp_state is not None:
                        recovery = self.pattern.on_tool_error(
                            session.dp_state, effective_tool, tool_exc, known_tools
                        )
                        feedback = recovery.content or f"ToolError: {tool_exc}"
                    else:
                        feedback = (
                            f"ToolError: tool '{effective_tool}' not found ({tool_exc}). "
                            f"Available tools: {known_tools}."
                        )
                    messages.append({"role": "user", "content": feedback})
                    continue

                tool_result, emitted_events = self._normalize_tool_result(
                    effective_tool,
                    raw_tool_result,
                    tc,
                )
                tool_events.extend(emitted_events)
                session.resolve_call(_pending_call.call_id, tool_result)
                result_str = str(tool_result)
                _result_preview = result_str if len(result_str) <= 300 else result_str[:300] + "…"
                logger.info("[%s] %s (%s) -> AGENT: %s", self.agent_id, _call_label, effective_tool, _result_preview)
                logger.debug("[%s] %s (%s) -> AGENT (full): %s", self.agent_id, _call_label, effective_tool, result_str)

                hook_data = {"result": tool_result}
                hook_data = self.plugins.execute_hooks("post_tool_call", hook_data, **tc)
                tool_result = hook_data.get("result", tool_result) if hook_data else tool_result

                # Level 1 IoC: notify DP of tool result (text path).
                if self.pattern is not None and session.dp_state is not None:
                    _dp_act_text = DPAction(
                        action_type="tool",
                        phase=session.dp_state.current_phase,
                        tool_name=effective_tool,
                    )
                    session.dp_state = self.pattern.on_action_result(
                        session.dp_state, _dp_act_text, tool_result
                    )

                # send_to_caller is the single explicit termination signal (system tool).
                # Break immediately — no further LLM turn needed, no ToolResult injected.
                # allow_user_output = is_entry_agent: entry agents automatically fire the
                # user_output hook so callers receive the response via their transport
                # (WebSocket, HTTP, CLI). The agent does not need to know its role.
                _TERMINAL_TOOLS = {"send_to_caller"}
                if effective_tool in _TERMINAL_TOOLS and isinstance(tool_result, dict):
                    sent = ""
                    if tool_result.get("content"):
                        sent = str(tool_result.get("content", ""))
                    elif (
                        tool_result.get("result_mode") == "inline"
                        and isinstance(tool_result.get("result"), dict)
                    ):
                        sent = str(tool_result["result"].get("content", ""))
                    if sent:
                        llm_content = sent
                        if allow_user_output:
                            last_user_message = llm_content
                        logger.info(
                            "[%s] %s — explicit termination, breaking loop",
                            self.agent_id, effective_tool,
                        )
                        tool_results.append({"tool": effective_tool, "result": tool_result})
                        break

                tool_results.append({"tool": effective_tool, "result": tool_result})
                # Truncate the result injected back into messages to prevent context
                # overflow when specialist agents return long reports.  The full
                # result is still available in tool_results for downstream use.
                _result_str = self._tool_result_message(effective_tool, tool_result)
                _MAX_RESULT_CHARS = 2000
                if len(_result_str) > _MAX_RESULT_CHARS:
                    _result_str = _result_str[:_MAX_RESULT_CHARS] + "...(truncated)"
                messages.append({"role": "user", "content": _result_str})

        except BudgetInterrupt as exc:
            # Soft policy stop (budget ceiling with on_exhausted="interrupt").
            # Route to INTERRUPTED rather than ERROR: partial result is preserved.
            logger.info(
                "[%s] run interrupted by budget policy: %s",
                self.agent_id, exc,
            )
            session.interrupt(str(exc))
            # Return whatever content we have so far (may be empty on first step).
            if not llm_content:
                llm_content = _last_content_fallback or f"Run interrupted: {exc}"

        except BudgetExhausted as exc:
            # Hard budget stop (raise / abort modes) — treated as an error.
            logger.error(
                "[%s] LLM loop raised an exception: %s",
                self.agent_id, exc,
                exc_info=True,
            )
            execution_error = exc
            llm_content = f"LLM call failed: {exc}"
            tool_result = {"status": "error", "error": str(exc)}

        except Exception as exc:
            # Always surface exceptions — use ERROR + full traceback so they are
            # visible at any verbosity level and not silently swallowed.
            logger.error(
                "[%s] LLM loop raised an exception: %s",
                self.agent_id, exc,
                exc_info=True,
            )
            execution_error = exc
            llm_content = f"LLM call failed: {exc}"
            tool_result = {"status": "error", "error": str(exc)}

        # If the loop exhausted its steps without a "final" action, use the last
        # recorded internal reasoning content as a fallback response.
        if not llm_content and _last_content_fallback:
            llm_content = _last_content_fallback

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

        # Allow plugins to restore state
        try:
            # Propagate tracing context injected by the delegating agent via
            # task_payload["_tracing"] (set by tool_delegate / DelegateTaskTool)
            # so ObservabilityPlugin can set the correct parent_call_id on
            # execution_start without temporal-containment heuristics.
            _tracing = (payload["task"].get("_tracing") or {})
            _parent_exec_call_id = _tracing.get("parent_exec_call_id")
            _task_metadata = task.get("metadata") or {}
            hook_data = self.plugins.execute_hooks(
                "pre_execution", {"state": state},
                agent_id=self.agent_id, run_id=run_id,
                # Always pass the effective runtime session_id so observability
                # plugins can generate stable session UUID mappings independent
                # of run_id / benchmark context.
                session_id=_raw_session_id,
                app_spec=self.config.get("_app_spec") or {},
                task_metadata=_task_metadata,
                task_source=task.get("source"),
                task_contact_id=task.get("contact_id"),
                **( {"parent_exec_call_id": _parent_exec_call_id}
                    if _parent_exec_call_id else {}),
            )
            if hook_data and "state" in hook_data:
                state = hook_data["state"]
        except Exception as exc:
            logger.warning("Failed to restore state: %s", exc)

        # Checkpoint restoration: if the pre_execution hook restored a session
        # dict (from CheckpointPlugin), extract it for later use.
        _restored_session_dict = (hook_data or {}).get("_restored_session") if hook_data else None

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

        model, temperature, max_tokens = self._resolve_model_params()

        system_prompt_value = system_prompt or ""
        if not system_prompt_value and not user_prompt:
            return {
                "agent_id": self.agent_id,
                "status": "error",
                "content": "LLM prompt missing.",
                "tool_result": {"status": "error", "error": "LLM prompt missing."},
                "tool_results": [],
                "tool_events": [],
                "usage": session.token_usage,
            }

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
        response_payload = {
            "agent_id": self.agent_id,
            "status": _response_status,
            "content": llm_content,
            "tool_result": tool_result,
            "tool_results": tool_results,
            "tool_events": tool_events,
            "usage": session.token_usage,
        }
        if session.interrupt_reason:
            response_payload["interrupt_reason"] = session.interrupt_reason

        if allow_user_output and llm_content.strip() and not user_response_emitted:
            self.plugins.execute_hooks(
                "user_output", llm_content,
                event_type="user_response",
                agent_id=self.agent_id,
            )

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

        # post_execution: signal that handle_task() has completed.  Plugins
        # that open spans in on_pre_execution (e.g. IoapObservePlugin) rely on
        # this hook to close them reliably regardless of success/error.
        self.plugins.execute_hooks(
            "post_execution", response_payload,
            agent_id=self.agent_id, run_id=run_id,
            is_entry_agent=self.is_entry_agent,
        )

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

        return response_payload


class MasRuntime:
    """Multi-agent system runtime.

    Brings together config, agents, transport, and orchestration.
    MCP and other protocol integrations are handled ONLY via plugins.

    The optional *flavour* argument accepts a
    ``mas.runtime.manifest.flavour_manifest.FlavourManifest`` instance that
    governs deployment-level concerns (LLM endpoint, transport mode, mocking
    policy, telemetry backend) independently of the per-agent structural
    manifests.  When provided, its ``spec.llm`` block is the authoritative
    source for model/endpoint/key; per-agent ``llm_model`` fields are used as
    fallback only when the flavour declares no model.
    """

    def __init__(
        self,
        config: Dict[str, Any],
        config_path: str,
        flavour: "Any | None" = None,
        run_output_dir: Optional[str] = None,
        run_seed: int = 0,
    ) -> None:
        self._run_seed = run_seed
        base_dir = Path(config_path).parent

        # Telemetry path resolution (from config, overridable via env)
        telemetry_cfg = config.get("mas", {}).get("telemetry", {}).get("path", "output/events.jsonl")
        telemetry_override = os.getenv("MAS_TELEMETRY_PATH", "").strip()
        # run_output_dir: prefer explicit constructor param; fall back to env var for
        # subprocess / legacy callers that still set RUN_OUTPUT_DIR.
        run_output_dir = run_output_dir or os.getenv("RUN_OUTPUT_DIR", "").strip() or ""
        if telemetry_override:
            telemetry_path = Path(telemetry_override)
            if not telemetry_path.is_absolute():
                telemetry_path = base_dir / telemetry_path
        elif run_output_dir:
            telemetry_path = Path(run_output_dir) / "traces" / "events.jsonl"
        else:
            telemetry_path = base_dir / telemetry_cfg

        feed_path_value = config.get("mas", {}).get("ui_feed_path") or os.getenv("UI_FEED_PATH")
        if feed_path_value:
            feed_path = Path(feed_path_value).expanduser()
            if not feed_path.is_absolute():
                feed_path = base_dir / feed_path
            # UI_FEED_PATH may be a root directory (e.g. "lab-output/").
            # In that case resolve the per-run file from RUN_OUTPUT_DIR.
            if feed_path.suffix != ".jsonl" or feed_path.is_dir():
                if run_output_dir:
                    feed_path = Path(run_output_dir) / "logs" / "ui_feed.jsonl"
                else:
                    feed_path = feed_path / "logs" / "ui_feed.jsonl"
        elif run_output_dir:
            # Default: when a run directory is provided, agent logs always land
            # in <run_dir>/logs/ — no external env var required.
            feed_path = Path(run_output_dir) / "logs" / "ui_feed.jsonl"
        else:
            feed_path = None

        # Recorder: NullRecorder when MAS_NO_LOG=1, otherwise EventRecorder.
        _no_log = os.getenv("MAS_NO_LOG", "").strip() in ("1", "true", "yes")
        if _no_log:
            self.recorder = PluginFactory.create("mas.plugin.observability.null_recorder")
            logger.debug("Event recording disabled (MAS_NO_LOG=1)")
        else:
            self.recorder = PluginFactory.create(
                "mas.plugin.observability.recorder",
                output_path=telemetry_path,
                feed_path=feed_path,
            )

        self.config = config
        self.base_dir = base_dir
        self.flavour = flavour
        self._run_output_dir: Optional[str] = run_output_dir  # for observability path resolution
        # Pass run_dir explicitly — FileBasedControlPlane no longer needs to
        # fall back to os.getenv("RUN_OUTPUT_DIR") when called from MasRuntime.
        self.control = FileBasedControlPlane(
            Path(run_output_dir) if run_output_dir else self.base_dir / "output",
        )
        self.middleware = PluginFactory.create(
            "mas.plugin.observability.middleware",
            handlers=self._build_middleware(config),
        )
        # Discover third-party design patterns declared via entry_points.
        DPFactory.discover()
        # Generate a unique run_id for this MasRuntime instance.  Passed to
        # LocalToolProvider so all agents in this run share the same tool
        # package namespace (same _scene), while different runs are isolated.
        import uuid as _uuid
        self._tool_run_id: str = str(_uuid.uuid4())
        self.agents = self._build_agents(config, base_dir, flavour)
        # Transport as plugin — protocol driven by flavour.agent_comm.protocol
        self.bus = self._build_transport(flavour)
        self.bus.attach_mas(self.agents)
        for agent in self.agents.values():
            agent.transport_bus = self.bus

        # Workflow contract — execution topology (dynamic vs supervised…)
        self.workflow = self._build_workflow(config)

    def is_enabled(self, key: str, default: bool = False) -> bool:
        capabilities = self.config.get("capabilities", {})
        return bool(capabilities.get(key, default))

    def subscribe_eval_normalizer(self, normalizer: "Any") -> None:
        """Attach a live evaluation normalizer to all agents.

        Called by mas-lab (demo server, benchmark pipeline) **after** the
        runtime is constructed but **before** ``run()`` is called.  The
        normalizer receives raw hook events from every agent in real-time.

        The ``normalizer`` must implement the ``BasePlugin`` interface.
        Callers are responsible for wiring their eval plugin into it::

            from mas.lab.evaluation.events import JsonlNormalizer
            from my_app.evaluations.ioc_eval_plugin import IoCEvalPlugin

            eval_plugin = IoCEvalPlugin()
            normalizer = JsonlNormalizer()
            normalizer.subscribe(eval_plugin)
            runtime.subscribe_eval_normalizer(normalizer)
        """
        for agent in self.agents.values():
            agent.register_plugin(normalizer, name="live_eval", priority=-1)
        logger.debug("Live eval normalizer attached to %d agents", len(self.agents))

    def build_task(self, prompt: str | None, prompt_ref_id: str | None) -> Dict[str, Any]:
        task: Dict[str, Any] = {}
        if prompt_ref_id:
            task["prompt_ref"] = {"id": prompt_ref_id}
        if prompt:
            task["prompt"] = prompt
        return task

    def _build_transport(self, flavour: Optional["FlavourManifest"]) -> Any:
        """Construct the correct transport plugin from *flavour.agent_comm*.

        Protocol mapping:
        - ``local`` / unset → :class:`LocalTransportPlugin`
        - ``grpc``   → :class:`GRPCTransportPlugin` (requires grpcio)
        - ``hybrid`` → :class:`HybridTransportPlugin` (local + selective gRPC)

        The ``agents`` map in ``flavour.agent_comm`` is loaded into the plugin
        for grpc / hybrid modes so no Python code changes are needed to route
        a given agent over gRPC — just update the flavour file.
        """
        if flavour is None:
            logger.debug("[transport] no flavour → LocalTransportPlugin")
            return PluginFactory.create("mas.plugin.transport.local")

        protocol = (flavour.agent_comm.protocol or "local").lower()
        addresses: Dict[str, str] = dict(flavour.agent_comm.agents or {})

        if protocol == "grpc":
            try:
                bus = PluginFactory.create("mas.plugin.transport.grpc")
                for agent_id, addr in addresses.items():
                    bus.register_agent(agent_id, addr)  # type: ignore[attr-defined]
                logger.debug("[transport] GRPCTransportPlugin (agents=%s)", list(addresses))
                return bus
            except ImportError:
                logger.warning(
                    "[transport] grpcio not installed — falling back to LocalTransportPlugin. "
                    "Install with: pip install 'agent-runtime[grpc]'"
                )
                return PluginFactory.create("mas.plugin.transport.local")

        if protocol == "hybrid":
            try:
                hybrid = PluginFactory.create("mas.plugin.transport.hybrid")
                for agent_id, addr in addresses.items():
                    hybrid.register_remote(agent_id, addr)
                logger.debug("[transport] HybridTransportPlugin (remotes=%s)", list(addresses))
                return hybrid
            except ImportError:
                logger.warning(
                    "[transport] grpcio not installed — falling back to LocalTransportPlugin. "
                    "Install with: pip install 'agent-runtime[grpc]'"
                )
                return PluginFactory.create("mas.plugin.transport.local")

        logger.debug("[transport] LocalTransportPlugin")
        return PluginFactory.create("mas.plugin.transport.local")

    def _build_middleware(self, config: Dict[str, Any]) -> List[Callable[[Dict[str, Any]], Dict[str, Any]]]:
        handlers: List[Callable[[Dict[str, Any]], Dict[str, Any]]] = []

        def check_abort(payload: Dict[str, Any]) -> Dict[str, Any]:
            temp_state = AgentState(
                agent_id=payload.get("agent_id", "unknown"),
                run_id="local",
                step_index=0,
            )
            self.control.check_signals(temp_state)
            return payload

        handlers.append(check_abort)

        def audit(payload: Dict[str, Any]) -> Dict[str, Any]:
            self.recorder.emit({"type": "audit", "payload": payload})
            return payload

        for item in config.get("middleware", []):
            if item["type"] == "audit":
                handlers.append(audit)
        return handlers

    # ------------------------------------------------------------------
    # Context / prompt plugin registration (extracted from _build_agents)
    # ------------------------------------------------------------------

    def _register_context_plugins(
        self,
        agent: "AgentRuntime",
        agent_id: str,
        *,
        spec_context: "dict | None",
        role_instructions: str,
        instructions_ref: str,
        system_prompt: str,
        manifest_dir: "str | Path",
        base_dir: Path,
    ) -> None:
        """Register prompt and context providers for a single agent.

        Three paths (mirrors builder.py step 5):
          A) spec_context dict → DefaultContextPlugin (per-section tracked parts)
          B) role_instructions / system_prompt → ManifestPromptProvider + RoleInstructionsProvider
          C) fallback → FilePromptProvider (legacy JSON deployments)
        """
        has_prompt = role_instructions or instructions_ref or system_prompt

        if spec_context:
            # Path A — each section becomes a tracked ContextPart.
            from mas.library.standard.plugins.context.default import DefaultContextPlugin
            agent.register_plugin(
                DefaultContextPlugin(sections=spec_context, manifest_dir=str(manifest_dir)),
                name="default_context", priority=95,
            )
            if has_prompt:
                self._register_manifest_prompt(
                    agent, role_instructions, instructions_ref, system_prompt, manifest_dir,
                )

        elif has_prompt:
            # Path B — legacy: prompt provider + bridge to ContextContract.
            prompt_provider = self._register_manifest_prompt(
                agent, role_instructions, instructions_ref, system_prompt, manifest_dir,
            )
            from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider
            agent.register_plugin(
                RoleInstructionsProvider(prompt_provider=prompt_provider, pinned=True),
                name="role_instructions_ctx", priority=95,
            )

        else:
            # Path C — no YAML prompt source.
            agent.register_plugin(
                PluginFactory.create("mas.plugin.prompt.file_provider", base_dir=base_dir),
                name="file_prompt_provider", priority=100,
            )

    @staticmethod
    def _register_manifest_prompt(
        agent: "AgentRuntime",
        role_instructions: str,
        instructions_ref: str,
        system_prompt: str,
        manifest_dir: "str | Path",
    ) -> "Any":
        """Build and register a ManifestPromptProvider; return the instance."""
        from mas.runtime.assembly.builder import ManifestPromptProvider

        role_spec: dict = {}
        if role_instructions:
            role_spec["instructions"] = role_instructions
        if instructions_ref:
            role_spec["instructions_ref"] = instructions_ref

        spec_dict: dict = {}
        if role_spec:
            spec_dict["role"] = role_spec
        if system_prompt:
            spec_dict["system_prompt"] = system_prompt

        provider = ManifestPromptProvider({"spec": spec_dict}, manifest_dir=manifest_dir)
        agent.register_plugin(provider, name="manifest_prompt_provider", priority=100)
        return provider

    # ------------------------------------------------------------------ helpers

    def _resolve_agent_refs(self, agent_cfg: dict, base_dir: Path) -> None:
        """Resolve file-reference fields in agent config to absolute paths."""
        for key in ("skills_ref", "tools_ref", "prompt_ref"):
            if agent_cfg.get(key):
                agent_cfg[key] = str(resolve_ref(base_dir, agent_cfg[key]))
        agent_cfg["skills_enabled"] = self.is_enabled("skills", True)

    def _register_agent_llm(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        flavour: "Any | None",
    ) -> None:
        """Register the LLM/model plugin for this agent (flavour-aware)."""
        if flavour is not None and flavour.use_mock:
            llm_plugin = PluginFactory.create("mas.plugin.model.mock")
            agent.register_plugin(llm_plugin, name="mock_llm", priority=100)
            logger.debug("[%s] LLM: mock (flavour=%s)", agent_id, flavour.name)
            return

        if flavour is not None and (prov := flavour.select_provider("llm")):
            from mas.runtime.secrets import resolve_secret as _resolve_secret
            api_key = _resolve_secret(prov.api_key_env) if prov.api_key_env else ""
            if not api_key:
                logger.warning(
                    "[%s] API key %r not resolved — LLM calls may fail "
                    "with 401 errors. Check env vars or secrets provider.",
                    agent_id, prov.api_key_env or "(none)",
                )
            llm_plugin = PluginFactory.create("mas.plugin.model.openai", api_base=prov.api_base, api_key=api_key)
            agent_cfg["llm_model"] = prov.llm_model
            agent_cfg["llm_api_base"] = prov.api_base
            agent_cfg["llm_temperature"] = flavour.llm.temperature
            agent_cfg["llm_max_tokens"] = flavour.llm.max_tokens
            agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
            logger.debug(
                f"[{agent_id}] LLM: {prov.llm_model} @ {prov.api_base} "
                f"(provider={prov.id} locality={prov.locality} flavour={flavour.name})"
            )
            return

        if flavour is not None and flavour.has_llm:
            from mas.runtime.secrets import resolve_secret as _resolve_secret
            api_key = _resolve_secret(flavour.llm.api_key_env)
            if not api_key:
                logger.warning(
                    "[%s] API key %r not resolved — LLM calls may fail "
                    "with 401 errors. Check env vars or secrets provider.",
                    agent_id, flavour.llm.api_key_env,
                )
            llm_plugin = PluginFactory.create(
                "mas.plugin.model.openai",
                api_base=flavour.llm.api_base,
                api_key=api_key,
            )
            if flavour.llm.model:
                agent_cfg["llm_model"] = flavour.llm.model
            elif not agent_cfg.get("llm_model"):
                agent_cfg["llm_model"] = flavour.llm.model
            agent_cfg["llm_api_base"] = flavour.llm.api_base
            agent_cfg["llm_temperature"] = flavour.llm.temperature
            agent_cfg["llm_max_tokens"] = flavour.llm.max_tokens
            agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
            _effective_model = agent_cfg.get("llm_model") or flavour.llm.model
            logger.debug("[%s] LLM: %s @ %s (flavour=%s)", agent_id, _effective_model, flavour.llm.api_base, flavour.name)
            return

        # No flavour or flavour has no model — fall back to per-agent config.
        _infra = getattr(flavour, "infra", None) if flavour else None
        llm_model = agent_cfg.get("llm_model")
        if llm_model and _infra:
            llm_model = _infra.models.resolve(llm_model)
            agent_cfg["llm_model"] = llm_model
        if not llm_model:
            raise RuntimeError(
                f"[{agent_id}] No LLM model configured — neither the flavour "
                f"nor the agent manifest provides a model. "
                f"Set spec.providers[*].llm_model in your flavour YAML "
                f"(e.g. labs/.../flavours/outshift.yaml) or add "
                f"spec.models[*].model to the agent manifest.",
            )
        llm_plugin = PluginFactory.create(
            "mas.plugin.model.openai",
            api_base=agent_cfg.get("llm_api_base"),
        )
        agent.register_plugin(llm_plugin, name="openai_llm", priority=100)
        logger.debug(
            "[%s] LLM: %s @ %s (api_key_env=%s)",
            agent_id, llm_model, agent_cfg.get("llm_api_base", "default"),
            agent_cfg.get("api_key_env", "OPENAI_API_KEY"),
        )

    def _register_agent_dp(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        base_dir: Path,
    ) -> None:
        """Register the design pattern plugin unless this is an orchestrator agent."""
        pattern_framework = agent_cfg.get("pattern_framework", "react")
        if pattern_framework == "orchestrator":
            return
        from mas.runtime.contracts.dp_factory import DPFactory
        try:
            _dp_plugin_path = agent_cfg.get("dp_plugin_path")
            if _dp_plugin_path:
                _agent_dir = Path(agent_cfg.get("_agent_dir", str(base_dir)))
                _dp_resolved = Path(_dp_plugin_path)
                if not _dp_resolved.is_absolute():
                    _dp_resolved = (_agent_dir / _dp_resolved).resolve()
                logger.warning(
                    "[%s] Loading external design pattern plugin '%s' from %s",
                    agent_id, pattern_framework, _dp_resolved,
                )
                DPFactory.register_from_path(str(_dp_resolved), pattern_framework)
            _dp_params = agent_cfg.get("pattern_params", {})
            pattern = DPFactory.create(pattern_framework, **(_dp_params or {}))
            agent.register_plugin(pattern, name=f"pattern_{pattern_framework}", priority=50)
        except Exception as dp_exc:
            logger.error(
                "[%s] could not load DP '%s': %s",
                agent_id, pattern_framework, dp_exc, exc_info=True,
            )

    def _register_agent_tools(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        base_dir: Path,
    ) -> None:
        """Register tool providers (legacy JSON manifest + OASF spec_tools)."""
        tools_ref = agent_cfg.get("tools_ref", "")
        if tools_ref:
            tool_provider = PluginFactory.create(
                "mas.plugin.tool.local_provider",
                tools_ref=tools_ref,
                tools_remove=list(agent_cfg.get("tools_remove") or []),
                run_id=self._tool_run_id,
            )
            agent.register_plugin(tool_provider, name="local_tools", priority=60)

        spec_tools = agent_cfg.get("spec_tools")
        if spec_tools is None:
            return
        tools_remove: set = set(agent_cfg.get("tools_remove") or [])
        if tools_remove and spec_tools:
            spec_tools = [
                t for t in spec_tools
                if (
                    (isinstance(t, dict) and t.get("name") not in tools_remove)
                    or (isinstance(t, str) and t not in tools_remove)
                )
            ]
            if tools_remove:
                removed = tools_remove - {(t.get("name") if isinstance(t, dict) else t) for t in spec_tools}
                if removed:
                    logger.debug("[%s] tools_remove: dropped %s from spec_tools", agent_id, sorted(removed))
        if not spec_tools:
            return
        agent_dir = agent_cfg.get("_agent_dir", str(base_dir))
        from mas.runtime.assembly.builder import _build_manifest_tool_provider
        try:
            _string_tools = [t for t in spec_tools if isinstance(t, str)]
            _dict_tools = [t for t in spec_tools if isinstance(t, dict)]
            if _string_tools:
                _fm = self.flavour
                _providers = getattr(_fm, "tool_providers", {}) if _fm else {}
                from mas.runtime.tools import resolve_standard_tool
                for _tname in _string_tools:
                    _tp = _providers.get(_tname)
                    if not _tp:
                        _tp = resolve_standard_tool(_tname)
                    if _tp:
                        _dict_tools.append({
                            "module_path": _tp.get("module"),
                            "class_name": _tp.get("class_name"),
                            "params": _tp.get("params", {}),
                        })
                    else:
                        logger.warning(
                            "[%s] tool '%s' not in tool_providers or standard library — skipped",
                            agent_id, _tname,
                        )
                spec_tools = _dict_tools
            tool_provider = _build_manifest_tool_provider(spec_tools, Path(agent_dir))
            agent.register_plugin(tool_provider, name="spec_tools", priority=60)
        except Exception as te:
            logger.warning("[%s] failed to load spec_tools: %s", agent_id, te)

    def _register_agent_skills(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
    ) -> None:
        """Register the skills plugin if a skills directory is configured."""
        skills_dir = agent_cfg.get("skills_dir")
        if not skills_dir:
            return
        try:
            build_skill_plugin = PluginFactory.resolve_class("mas.plugin.skill.builder")
            sk = self.flavour.skills if self.flavour else None
            backend = sk.backend if sk else "auto"
            embed_model = embed_api_base = embed_api_key = None
            if sk and backend != "keyword":
                _embed_prov = (
                    self.flavour.select_provider("embed")
                    if self.flavour and self.flavour.providers
                    else None
                )
                if _embed_prov:
                    embed_model   = _embed_prov.embed_model
                    embed_api_base = _embed_prov.api_base
                    embed_api_key  = (
                        os.environ.get(_embed_prov.api_key_env, "")
                        if _embed_prov.api_key_env
                        else ""
                    )
                    logger.debug(
                        f"[{agent_id}] embed: {embed_model} @ {embed_api_base} "
                        f"(provider={_embed_prov.id} locality={_embed_prov.locality})"
                    )
                else:
                    embed_model    = sk.embed_model
                    embed_api_base = sk.embed_api_base or self.flavour.llm.api_base
                    key_env        = sk.embed_api_key_env or self.flavour.llm.api_key_env
                    embed_api_key  = os.environ.get(key_env)
            include_patterns = agent_cfg.get("skills_include") or None
            exclude_patterns = agent_cfg.get("skills_exclude") or None
            skill_plugin = build_skill_plugin(
                skills_dir=skills_dir,
                backend=backend,
                embed_model=embed_model,
                embed_api_base=embed_api_base,
                embed_api_key=embed_api_key,
                include_patterns=include_patterns,
                exclude_patterns=exclude_patterns,
            )
            filter_info = ""
            if include_patterns:
                filter_info += f" include={include_patterns}"
            if exclude_patterns:
                filter_info += f" exclude={exclude_patterns}"
            logger.debug("[%s] skills loaded (backend=%r) from %s%s", agent_id, backend, skills_dir, filter_info)
            agent.register_plugin(skill_plugin, name="skills", priority=70)
        except Exception as se:
            logger.warning("[%s] failed to load skills: %s", agent_id, se, exc_info=True)

    def _register_agent_cache(self, agent: AgentRuntime, agent_id: str) -> None:
        """Register the LLM cache plugin when the llm_cache capability is enabled."""
        _cache_enabled = (
            self.is_enabled("llm_cache", False)
            or bool(os.getenv("MAS_LLM_CACHE_DIR", "").strip())
        )
        if not _cache_enabled:
            return
        cache_root_env = os.getenv("MAS_LLM_CACHE_DIR", "").strip()
        try:
            cache_plugin = PluginFactory.create(
                "mas.plugin.resource.emulation",
                cache_root=Path(cache_root_env) if cache_root_env else None,
                seed=self._run_seed,
            )
            agent.register_plugin(cache_plugin, name="llm_cache", priority=1)
            logger.debug("[%s] LLM cache plugin registered (seed=%d)", agent_id, self._run_seed)
        except Exception as exc:
            logger.warning("[%s] llm_cache enabled but plugin unavailable: %s", agent_id, exc)

    def _register_agent_ontology(self, agent: AgentRuntime, agent_id: str) -> None:
        """Register the ontology alignment plugin when enabled."""
        if not self.is_enabled("ontology_alignment", False):
            return
        _module_path: str = (
            self.config.get("capabilities", {})
            .get("ontology_alignment_module", "")
            .strip()
        )
        if not _module_path:
            logger.warning(
                "[%s] ontology_alignment enabled but 'capabilities.ontology_alignment_module' "
                "is not set — skipping.  Set it to a fully-qualified class path such as "
                "'my_project.plugins.OntologyInjectorPlugin'.",
                agent_id,
            )
            return
        try:
            _parts = _module_path.rsplit(".", 1)
            if len(_parts) != 2:
                raise ImportError(
                    f"'ontology_alignment_module' must be 'pkg.module.ClassName', got {_module_path!r}"
                )
            _mod = importlib.import_module(_parts[0])
            _cls = getattr(_mod, _parts[1])
            agent.register_plugin(_cls(), name="ontology_injector", priority=10)
            logger.debug("[%s] ontology injector plugin registered (%s)", agent_id, _module_path)
        except Exception as _oe:
            logger.warning("[%s] failed to load ontology plugin %r: %s", agent_id, _module_path, _oe)

    def _register_agent_faults(self, agent: AgentRuntime, agent_id: str) -> None:
        """Register fault injection plugins when fault_* capabilities are declared."""
        _fault_caps = {
            k for k, v in self.config.get("capabilities", {}).items()
            if (k.startswith("fault_") or k == "mitm") and v
        }
        if not _fault_caps:
            return
        try:
            from cognitive_lib import load_fault_plugins  # noqa: PLC0415  # type: ignore[import]
            for _i, _fp in enumerate(
                load_fault_plugins(self.config.get("capabilities", {}))
            ):
                agent.register_plugin(_fp, name=f"fault_plugin_{_i}", priority=20)
                logger.debug(
                    "[%s] fault plugin registered: %s",
                    agent_id, getattr(_fp, "plugin_id", type(_fp).__name__),
                )
        except ImportError as _e:
            raise RuntimeError(
                f"[{agent_id}] fault_* capabilities declared "
                f"({sorted(_fault_caps)}) but cognitive_lib is not installed. "
                f"Install it with: uv pip install -e cognitive-mas/libs"
            ) from _e

    def _register_agent_plugins(
        self,
        agent: AgentRuntime,
        agent_id: str,
        agent_cfg: dict,
        base_dir: Path,
    ) -> None:
        """Instantiate and register declarative plugin definitions from the agent config."""
        for _pdef in list(agent_cfg.get("plugins") or []):
            if not _pdef.get("enabled", True):
                continue
            _p_mod = _pdef.get("module_path")
            _p_cls = _pdef.get("class_name")
            if not _p_mod and _pdef.get("type"):
                _type_str = _pdef["type"]
                if ":" in _type_str:
                    _p_mod, _p_cls = _type_str.rsplit(":", 1)
            if not _p_mod or not _p_cls:
                logger.warning("[%s] plugins entry missing module_path/class_name — skipped: %s", agent_id, _pdef)
                continue
            _params = _pdef.get("params") or _pdef.get("config") or {}
            _p_priority: int = _pdef.get("priority", 80)
            try:
                _is_file_path = (
                    _p_mod.endswith(".py")
                    or "/" in _p_mod
                    or _p_mod.startswith(".")
                )
                if _is_file_path:
                    _agent_dir = Path(agent_cfg.get("_agent_dir", str(base_dir)))
                    _module_path = Path(_p_mod)
                    if not _module_path.is_absolute():
                        _module_path = (_agent_dir / _module_path).resolve()
                    if not _module_path.exists():
                        raise FileNotFoundError(f"Plugin module not found: {_module_path}")
                    _unique = f"mas_runtime_dynamic_plugin_{agent_id}_{_p_cls}_{abs(hash(str(_module_path)))}"
                    _spec = importlib.util.spec_from_file_location(_unique, str(_module_path))
                    if _spec is None or _spec.loader is None:
                        raise ImportError(f"Cannot load module spec from {_module_path}")
                    _plug_mod = importlib.util.module_from_spec(_spec)
                    _spec.loader.exec_module(_plug_mod)
                else:
                    _plug_mod = importlib.import_module(_p_mod)
                _plug_cls = getattr(_plug_mod, _p_cls)
                _plug_inst = _plug_cls(**_params)
                _plug_name = _pdef.get("name") or _p_cls
                agent.register_plugin(_plug_inst, name=_plug_name, priority=_p_priority)
                logger.debug("[%s] declarative plugin registered: %s.%s", agent_id, _p_mod, _p_cls)
            except Exception as _plug_err:
                logger.error("[%s] failed to load declarative plugin %s.%s: %s", agent_id, _p_mod, _p_cls, _plug_err)

    def _wire_agent_memory(self, agent: AgentRuntime, agent_id: str) -> None:
        """Wire MemoryContract backend to all plugins that consume it."""
        try:
            from mas.runtime.contracts.memory_contract import MemoryContract as _MC
            _all_plugin_instances = [e.instance for e in agent.plugins.get_plugins()]
            _mem_backend = next((p for p in _all_plugin_instances if isinstance(p, _MC)), None)
            if _mem_backend is None:
                return
            for _plg in _all_plugin_instances:
                if hasattr(_plg, "_memory") and getattr(_plg, "_memory", None) is None:
                    if not isinstance(_plg, _MC):
                        _plg._memory = _mem_backend
                        logger.debug("[%s] wired %s → %s", agent_id,
                                     type(_plg).__name__, type(_mem_backend).__name__)
                if hasattr(_plg, "_tool_instances"):
                    for _tool_inst in _plg._tool_instances:
                        if hasattr(_tool_inst, "_memory") and getattr(_tool_inst, "_memory", None) is None:
                            _tool_inst._memory = _mem_backend
                            logger.debug("[%s] wired tool %s → %s", agent_id,
                                         type(_tool_inst).__name__, type(_mem_backend).__name__)
        except Exception as _wire_err:
            logger.warning("[%s] memory wiring failed: %s", agent_id, _wire_err)

    def _seed_agent_memory(
        self, agent: AgentRuntime, agent_id: str, agent_cfg: Dict[str, Any]
    ) -> None:
        """Seed the agent's memory backend from spec.memory_seed items.

        Called after _wire_agent_memory so the MemoryContract backend is
        already registered and wired.  Each item must have a ``content`` key;
        ``source`` is optional metadata.  Silently no-ops when no memory
        backend is present or no seeds are defined.
        """
        seed_items = agent_cfg.get("memory_seed")
        if not seed_items:
            return
        try:
            from mas.runtime.contracts.memory_contract import MemoryContract as _MC
            _all_plugins = [e.instance for e in agent.plugins.get_plugins()]
            _mem_backend = next((p for p in _all_plugins if isinstance(p, _MC)), None)
            if _mem_backend is None:
                logger.debug("[%s] memory_seed defined but no MemoryContract backend found", agent_id)
                return
            if not hasattr(_mem_backend, "index_document"):
                logger.debug("[%s] memory backend has no index_document — skipping seed", agent_id)
                return
            _seeded = 0
            for item in seed_items:
                content = item.get("content", "")
                if not content:
                    continue
                source = item.get("source", "seed")
                doc_id = item.get("key") or None
                _mem_backend.index_document(source, content, doc_id=doc_id)
                _seeded += 1
            logger.debug("[%s] seeded %d memory items", agent_id, _seeded)
        except Exception as _se:
            logger.warning("[%s] memory seed failed: %s", agent_id, _se)

    def _wire_agent_context_assembler(self, agent: AgentRuntime, agent_id: str) -> None:
        """Auto-register ContextAssemblerPlugin when ContextContract providers are present."""
        try:
            from mas.runtime.contracts.context_contract import ContextContract as _CC
            _all_plugins = [e.instance for e in agent.plugins.get_plugins()]
            _has_assembler = any(type(p).__name__ == "ContextAssemblerPlugin" for p in _all_plugins)
            _has_ctx_providers = any(isinstance(p, _CC) for p in _all_plugins)
            if _has_ctx_providers and not _has_assembler:
                from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin as _CAP
                agent.register_plugin(_CAP(), name="context_assembler", priority=90)
                logger.debug("[%s] auto-registered ContextAssemblerPlugin", agent_id)
        except Exception as _ctx_err:
            logger.warning("[%s] context assembler auto-register failed: %s", agent_id, _ctx_err)

    def _wire_delegation(
        self,
        agents: Dict[str, AgentRuntime],
        config: Dict[str, Any],
    ) -> None:
        """Second pass: wire LocalAgentDelegate for broker/orchestrator agents."""
        workflow_cfg = config.get("workflow", {})
        if not workflow_cfg:
            return
        try:
            from mas.runtime.manifest.workflow import WorkflowSpec
            from mas.runtime.manifest.agent_manifest import AgentCard
            from mas.runtime.contracts.delegation_contract import LocalAgentDelegate

            workflow = WorkflowSpec.from_dict(workflow_cfg)
            for node in workflow.nodes:
                if not node.delegates_to:
                    continue
                broker = agents.get(node.agent_id)
                if broker is None:
                    continue

                agent_infos = []
                for delegate_id in node.delegates_to:
                    delegate_cfg = next(
                        (a for a in config.get("agents", []) if a["id"] == delegate_id), {}
                    )
                    agent_infos.append(AgentCard(
                        agent_id=delegate_id,
                        name=delegate_cfg.get("name", delegate_id),
                        description=delegate_cfg.get(
                            "description", f"Specialist agent: {delegate_id}"
                        ),
                    ))

                def _make_factory(_agents: Dict[str, "AgentRuntime"]) -> Any:
                    def factory(agent_id: str, _manifest: Any = None) -> "AgentRuntime":
                        return _agents[agent_id]
                    return factory

                delegation = LocalAgentDelegate(
                    orchestrator_agent_id=node.agent_id,
                    agent_infos=agent_infos,
                    agent_factory=_make_factory(agents),
                )
                broker.register_plugin(
                    delegation, name="delegation", priority=55
                )

                try:
                    WorkflowPromptInjector = PluginFactory.resolve_class(
                        "mas.plugin.prompt.workflow_injector"
                    )
                except Exception:
                    from mas.library.standard.plugins.workflow_prompt_injector import (  # noqa: PLC0415
                        WorkflowPromptInjector,
                    )
                broker.register_plugin(
                    WorkflowPromptInjector(agent_infos=agent_infos),
                    name="delegation_context",
                    priority=56,
                )

                logger.info(
                    "[%s] delegation wired -> %s",
                    node.agent_id,
                    node.delegates_to,
                )
        except Exception as exc:
            logger.warning("Could not wire delegation plugins: %s", exc)

    def _build_agents(
        self,
        config: Dict[str, Any],
        base_dir: Path,
        flavour: "Any | None" = None,
    ) -> Dict[str, AgentRuntime]:
        agents = {}
        entry_agent_id = config.get("mas", {}).get("entry_agent")
        mas_id: str = config.get("mas", {}).get("id") or ""
        # Provide observability plugins with a stable, serializable snapshot of
        # the full application spec (manifest + resolved runtime config).
        app_spec_snapshot = json.loads(json.dumps(config, default=str))

        for agent_cfg in config.get("agents", []):
            agent_cfg = dict(agent_cfg)
            agent_cfg["_app_spec"] = app_spec_snapshot
            agent_id = agent_cfg["id"]
            self._resolve_agent_refs(agent_cfg, base_dir)
            agent = AgentRuntime(
                agent_id=agent_id,
                config=agent_cfg,
                recorder=self.recorder,
                middleware=self.middleware,
                control=self.control,
                is_entry_agent=(agent_id == entry_agent_id),
            )
            # Propagate run output directory so per-agent stats sidecar
            # (stats-<agent_id>.json) gets written next to events.jsonl.
            agent._run_output_dir = self._run_output_dir
            self._register_context_plugins(
                agent, agent_id,
                spec_context=agent_cfg.get("spec_context"),
                role_instructions=agent_cfg.get("role_instructions", ""),
                instructions_ref=agent_cfg.get("role_instructions_ref", ""),
                system_prompt=agent_cfg.get("system_prompt", ""),
                manifest_dir=agent_cfg.get("_agent_dir") or base_dir,
                base_dir=base_dir,
            )
            self._register_agent_llm(agent, agent_id, agent_cfg, flavour)
            # NOTE: design-pattern auto-registration is performed by
            # AgentRuntime.__init__ from agent_cfg['pattern_framework'].
            # Re-registering here would violate the 'dp' contract cardinality
            # (exactly_one). Only invoke if the agent did not auto-register
            # (e.g. external dp_plugin_path scenarios where load order matters).
            if agent.pattern is None:
                self._register_agent_dp(agent, agent_id, agent_cfg, base_dir)
            self._register_agent_tools(agent, agent_id, agent_cfg, base_dir)
            self._register_agent_skills(agent, agent_id, agent_cfg)
            from mas.runtime.observability_setup import register_observability_plugins
            register_observability_plugins(
                agent=agent,
                agent_id=agent_id,
                entry_agent_id=entry_agent_id,
                mas_id=mas_id,
                recorder=self.recorder,
                flavour=flavour,
                run_output_dir=self._run_output_dir,
                plugin_factory=PluginFactory,
            )
            self._register_agent_cache(agent, agent_id)
            self._register_agent_ontology(agent, agent_id)
            self._register_agent_faults(agent, agent_id)
            self._register_agent_plugins(agent, agent_id, agent_cfg, base_dir)
            self._wire_agent_memory(agent, agent_id)
            self._seed_agent_memory(agent, agent_id, agent_cfg)
            self._wire_agent_context_assembler(agent, agent_id)
            # Assembly complete for this agent
            from mas.runtime.execution.phases import RuntimePhase
            agent.phase = RuntimePhase.READY
            agents[agent_id] = agent

        self._wire_delegation(agents, config)
        return agents

    def _build_workflow(
        self,
        config: Dict[str, Any],
    ) -> "WorkflowContract":
        """Instantiate the configured WorkflowContract plugin.

        Reads ``config["mas"]["workflow"]`` (default ``"dynamic"``).  Accepts
        an extra ``config["mas"]["workflow_config"]`` dict that is passed as
        keyword arguments to the constructor.

        Implementations are discovered via ``WorkflowContract._REGISTRY``,
        which each plugin populates at import time via
        ``WorkflowContract.register_impl(name, cls)``.  We import the
        built-in plugins here to ensure they are registered before calling
        ``build()``.

        Local workflow plugins can be loaded from the filesystem by adding
        a ``workflow.plugin`` key in the MAS manifest::

            workflow:
              type: physics_research
              plugin: ./plugins/physics_research_workflow.py
              entry: orchestrator

        The plugin file must call ``WorkflowContract.register_impl(name, cls)``
        at module scope.
        """
        from mas.runtime.contracts.workflow_contract import WorkflowContract
        # Import and explicitly register built-in implementations.
        # Explicit register_impl calls make the dependency obvious and prevent
        # a maintainer from silently removing these as "unused imports".
        DynamicWorkflow = PluginFactory.resolve_class("mas.plugin.workflow.dynamic")
        SupervisedWorkflow = PluginFactory.resolve_class("mas.plugin.workflow.supervised")
        WorkflowContract.register_impl("dynamic", DynamicWorkflow)
        WorkflowContract.register_impl("supervised", SupervisedWorkflow)

        # Load local workflow plugin from filesystem if specified.
        workflow_spec = config.get("workflow", {})
        if isinstance(workflow_spec, dict):
            plugin_path_str = workflow_spec.get("plugin")
            if plugin_path_str:
                plugin_path = Path(plugin_path_str)
                if not plugin_path.is_absolute():
                    plugin_path = (self.base_dir / plugin_path).resolve()
                if plugin_path.exists():
                    import importlib.util
                    _unique = f"mas_workflow_plugin_{abs(hash(str(plugin_path)))}"
                    _spec = importlib.util.spec_from_file_location(_unique, str(plugin_path))
                    if _spec and _spec.loader:
                        _mod = importlib.util.module_from_spec(_spec)
                        _spec.loader.exec_module(_mod)
                        logger.info("[workflow] loaded local plugin from %s", plugin_path)
                    else:
                        logger.warning("[workflow] cannot load module spec from %s", plugin_path)
                else:
                    logger.warning("[workflow] plugin file not found: %s", plugin_path)

        name = (workflow_spec.get("type") if isinstance(workflow_spec, dict) else None) or "dynamic"
        kwargs = config.get("mas", {}).get("workflow_config") or {}
        return WorkflowContract.build(name, **kwargs)

    def run(
        self,
        prompt: str | None = None,
        prompt_ref_id: str | None = None,
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        """Run the MAS for one user request via the configured WorkflowContract.

        The execution topology (dynamic vs supervised, etc.) is
        determined by ``config["mas"]["workflow"]`` — not by which DP the
        orchestrator uses.  Any DP works with any workflow.
        """
        # Only apply the entry_prompt_id default when no direct prompt is given.
        effective_ref = prompt_ref_id
        if effective_ref is None and prompt is None:
            effective_ref = self.config.get("mas", {}).get("entry_prompt_id", "coord-v1")
        task = self.build_task(prompt, effective_ref)
        if session_id:
            task["session_id"] = session_id
        return self.workflow.run(self, task)

    def run_autonomous(self, initial_prompt: str | None = None) -> None:
        """Run in autonomous mode — process an optional initial prompt then
        poll the inbox directory for subsequent JSON messages.

        Each message file must contain ``{"prompt": "..."}``.
        The loop is stopped with a single Ctrl-C (SIGINT).
        """
        logger.info("[MAS] Autonomous mode started — agents initialized and waiting")

        if initial_prompt:
            logger.info("[MAS] Processing initial prompt: %s", initial_prompt)
            self.run(initial_prompt)

        run_output = self._run_output_dir or os.getenv("RUN_OUTPUT_DIR")
        if not run_output:
            logger.warning("[MAS] run_output_dir not set — message queue disabled")
            inbox = None
        else:
            inbox = Path(run_output) / "inbox"
            inbox.mkdir(exist_ok=True, parents=True)
            logger.info("[MAS] Watching inbox: %s", inbox)

        try:
            while True:
                if inbox and inbox.exists():
                    for msg_file in sorted(inbox.glob("*.json")):
                        try:
                            content = msg_file.read_text(encoding="utf-8")
                            msg_file.unlink()
                            data = json.loads(content)
                            prompt = data.get("prompt")
                            if prompt:
                                logger.info("[MAS] Processing message: %s", prompt)
                                self.run(prompt)
                        except KeyboardInterrupt:
                            # Re-raise so the outer handler terminates the loop.
                            # Swallowing it here would make Ctrl-C during a task
                            # silently resume polling instead of stopping the process.
                            raise
                        except Exception as e:
                            logger.error("[MAS] Failed to process message %s: %s", msg_file, e)
                time.sleep(0.5)
        except KeyboardInterrupt:
            logger.info("[MAS] Autonomous mode stopped")

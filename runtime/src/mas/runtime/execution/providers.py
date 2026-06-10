"""Composite providers — route contract calls to registered plugins.

These providers implement the SUBSTRATE layer: they aggregate multiple
plugins implementing the same contract into a single unified interface.

Architecture:
    Agent Manifest spec.models[]  →  CompositeModelProvider  →  ModelContract plugins
    Agent Manifest spec.tools[]   →  CompositeToolProvider   →  ToolContract plugins

The providers themselves are stateless routers — all state lives in the
underlying contract plugins (which are instantiated from manifests).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from mas.runtime.contracts import ToolContract
from mas.runtime.contracts.model_contract import LLMResponse, ModelContract, ModelSpec

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# Fallback LLM defaults used only when the raw-model-name branch fires
# (i.e. the caller passed a model string that is not in the model registry).
LLM_FALLBACK_TEMPERATURE: float = 0.7
LLM_FALLBACK_MAX_TOKENS: int = 1500


class CompositeModelProvider:
    """Routes LLM calls to the registered ``ModelContract`` plugin.

    Resolution order:
    1. ``model_id_or_name`` found in the model registry → use the declared
       provider with the spec's temperature/max_tokens.
    2. Unknown name → forward to the first available provider as a raw model
       name string (backward-compat for direct ``model_provider.complete()``
       calls that bypass ``AgentRuntime.llm_call()``).
    """

    def __init__(self, plugins: Any, models: Dict[str, ModelSpec]) -> None:
        self._plugins = plugins
        self._models = models

    def list_models(self) -> List[ModelSpec]:
        return list(self._models.values())

    @property
    def available(self) -> bool:
        providers = self._plugins.get_plugins_by_type(ModelContract)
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
        for p in self._plugins.get_plugins_by_type(ModelContract):
            if p.available:
                return p.supports_tool_calling
        return False

    def _find_provider(self, provider_id: str) -> ModelContract:
        for p in self._plugins.get_plugins_by_type(ModelContract):
            if p.provider_id == provider_id and p.available:
                return p
        raise RuntimeError(
            f"No available ModelContract for provider '{provider_id}'"
        )

    def complete(
        self,
        model_id_or_name: str,
        messages: List[Dict[str, Any]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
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
        providers = self._plugins.get_plugins_by_type(ModelContract)
        for p in providers:
            if p.available:
                return p.complete(
                    model_id_or_name,
                    messages,
                    temperature if temperature is not None else LLM_FALLBACK_TEMPERATURE,
                    max_tokens if max_tokens is not None else LLM_FALLBACK_MAX_TOKENS,
                    tools=tools,
                )
        raise RuntimeError("No ModelContract plugin available.")


class CompositeToolProvider(ToolContract):
    """Aggregates all registered ``ToolContract`` plugins into a single interface."""

    def __init__(self, plugins: Any) -> None:
        self._plugins = plugins

    @property
    def available(self) -> bool:
        """True when at least one tool is registered."""
        return bool(self.list_tools())

    def list_tools(self) -> List[Dict[str, Any]]:
        return self._plugins.collect_results("collect_tools")

    def call_tool(
        self, tool_name: str, arguments: Dict[str, Any],
    ) -> Dict[str, Any]:
        result = self._plugins.execute_first_result(
            "execute_tool", tool_name=tool_name, arguments=arguments,
        )
        if result is None:
            raise ValueError(f"Tool '{tool_name}' not found or execution failed.")
        return result

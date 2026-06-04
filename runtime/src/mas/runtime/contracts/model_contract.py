"""Model Contract — declarative model specs + model access abstraction.

Parallel to tools:
    tools     → ToolContract (list + execute)
    models    → ModelContract (list + complete)

Manifest declares models (what) and model_access (how):

    spec:
      models:
        - id: "main"
          model: "gpt-4"
          provider: "openai"
          temperature: 0.7
          max_tokens: 1500
        - id: "fast"
          model: "llama-3"
          provider: "ollama"

      model_access:
        - provider: "openai"
          module_path: "mas.runtime.plugins.llm_openai"
          class_name: "OpenAIModelAccess"
          params:
            api_key_env: "OPENAI_API_KEY"
        - provider: "ollama"
          module_path: "mas.runtime.plugins.llm_ollama"
          class_name: "OllamaModelAccess"
          params:
            base_url: "http://localhost:11434"

The runtime looks up a model by id, resolves the provider, and dispatches:

    response = self.model_provider.complete("main", messages)

Hook points:
    collect_models  — aggregates model specs from all ModelContract plugins
    (pre_llm_call / post_llm_call remain in the runtime, around the complete() call)
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.base import CapabilityContract, Cardinality  # L3->L3


@dataclass
class LLMResponse:
    """Standard response from a model completion call."""

    content: str
    usage: Dict[str, int] = field(default_factory=lambda: {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    })
    # Native tool calls returned by the model (OpenAI function-calling format).
    # Each item: {"id": str, "name": str, "arguments": dict}
    tool_calls: Optional[List[Dict[str, Any]]] = None
    # Extended thinking / chain-of-thought reasoning text returned by the model
    # (Claude extended thinking, DeepSeek reasoning_content, etc.).
    # None when the model does not produce a thinking trace.
    thinking: Optional[str] = None
    # OpenAI-compatible finish reason: "stop" | "tool_calls" | "length" | "content_filter" | None.
    # "stop"       → model considers the turn complete (even if tool_calls is also set).
    # "tool_calls" → model expects tool results before producing a final answer.
    # Used by the runtime to exit the native tool-call loop when the model signals
    # it is done (finish_reason=="stop") rather than waiting for another LLM turn.
    finish_reason: Optional[str] = None


@dataclass
class ModelSpec:
    """Declarative description of an available model.

    Analogous to a tool descriptor returned by ``on_collect_tools``.
    Carries full capability metadata so the runtime can route multimodal
    content to capable models and strip unsupported modalities for others.
    """

    id: str                  # logical name: "main", "fast", "evaluation"
    model: str               # concrete model name: "gpt-4", "llama-3"
    provider: str            # access backend: "openai", "ollama", "mock"
    temperature: float = 0.7
    max_tokens: int = 1500

    # ── Modality capabilities ──────────────────────────────────────────
    modalities: List[str] = field(default_factory=lambda: ["text"])
    """Supported input modalities: 'text', 'image', 'audio', 'video', 'file'."""

    output_modalities: List[str] = field(default_factory=lambda: ["text"])
    """Supported output modalities: 'text', 'image', 'audio'."""

    # ── Feature flags ──────────────────────────────────────────────────
    supports_tool_calling: bool = False
    supports_streaming: bool = False
    supports_realtime: bool = False
    supports_vision: bool = False
    """True if the model can process image content parts."""

    supports_audio: bool = False
    """True if the model can process audio content parts."""

    supports_file_input: bool = False
    """True if the model can process file/document content parts."""

    supports_image_output: bool = False
    """True if the model can generate images."""

    supports_json_mode: bool = False
    """True if the model supports structured JSON output."""

    # ── Context window ─────────────────────────────────────────────────
    context_window: Optional[int] = None
    """Maximum context window in tokens (e.g. 128000 for GPT-4o)."""

    max_output_tokens: Optional[int] = None
    """Maximum output tokens per completion."""

    # ── Pricing (per 1M tokens, for budget tracking) ───────────────────
    input_cost_per_mtok: Optional[float] = None
    output_cost_per_mtok: Optional[float] = None

    metadata: Dict[str, Any] = field(default_factory=dict)

    def supports_modality(self, modality: str) -> bool:
        """Check if the model supports a specific input modality."""
        if modality == "image":
            return self.supports_vision or "image" in self.modalities
        if modality == "audio":
            return self.supports_audio or "audio" in self.modalities
        return modality in self.modalities

    def to_dict(self) -> Dict[str, Any]:
        data = {
            "id": self.id,
            "model": self.model,
            "provider": self.provider,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "modalities": self.modalities,
            "output_modalities": self.output_modalities,
            "supports_tool_calling": self.supports_tool_calling,
            "supports_streaming": self.supports_streaming,
            "supports_realtime": self.supports_realtime,
            "supports_vision": self.supports_vision,
            "supports_audio": self.supports_audio,
            "supports_file_input": self.supports_file_input,
            "supports_image_output": self.supports_image_output,
            "supports_json_mode": self.supports_json_mode,
        }
        if self.context_window is not None:
            data["context_window"] = self.context_window
        if self.max_output_tokens is not None:
            data["max_output_tokens"] = self.max_output_tokens
        if self.input_cost_per_mtok is not None:
            data["input_cost_per_mtok"] = self.input_cost_per_mtok
        if self.output_cost_per_mtok is not None:
            data["output_cost_per_mtok"] = self.output_cost_per_mtok
        if self.metadata:
            data["metadata"] = self.metadata
        return data

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ModelSpec":
        return cls(
            id=d.get("id", ""),
            model=d.get("model", ""),
            provider=d.get("provider", ""),
            temperature=d.get("temperature", 0.7),
            max_tokens=d.get("max_tokens", 1500),
            modalities=d.get("modalities", ["text"]),
            output_modalities=d.get("output_modalities", ["text"]),
            supports_tool_calling=d.get("supports_tool_calling", False),
            supports_streaming=d.get("supports_streaming", False),
            supports_realtime=d.get("supports_realtime", False),
            supports_vision=d.get("supports_vision", False),
            supports_audio=d.get("supports_audio", False),
            supports_file_input=d.get("supports_file_input", False),
            supports_image_output=d.get("supports_image_output", False),
            supports_json_mode=d.get("supports_json_mode", False),
            context_window=d.get("context_window"),
            max_output_tokens=d.get("max_output_tokens"),
            input_cost_per_mtok=d.get("input_cost_per_mtok"),
            output_cost_per_mtok=d.get("output_cost_per_mtok"),
            metadata=d.get("metadata", {}),
        )


# ---------------------------------------------------------------------------
# Model Catalog — well-known model capability registry
# ---------------------------------------------------------------------------


class ModelCatalog:
    """Registry of well-known model capabilities.

    Lookup by model name prefix to determine capabilities without
    querying the provider.  The catalog is populated with common
    models at import time; users can extend it via ``register()``.

    Usage::

        spec = ModelCatalog.lookup("gpt-4o")
        if spec and spec.supports_vision:
            # send image content parts
            ...
    """

    _registry: Dict[str, ModelSpec] = {}
    _lock = threading.Lock()

    @classmethod
    def register(cls, spec: ModelSpec) -> None:
        """Register a model spec by its model name."""
        with cls._lock:
            cls._registry[spec.model] = spec

    @classmethod
    def lookup(cls, model_name: str) -> Optional[ModelSpec]:
        """Look up a model spec by exact name or longest-prefix match.

        Returns ``None`` if no match is found (unknown model).
        """
        with cls._lock:
            # Exact match first
            if model_name in cls._registry:
                return cls._registry[model_name]
            # Longest prefix match (e.g. "gpt-4o-mini-2024" matches "gpt-4o-mini" not "gpt-4o")
            best_key = ""
            best_spec = None
            for key, spec in cls._registry.items():
                if model_name.startswith(key) and len(key) > len(best_key):
                    best_key = key
                    best_spec = spec
            return best_spec

    @classmethod
    def supports_vision(cls, model_name: str) -> bool:
        """Quick check: does this model support vision/image input?"""
        spec = cls.lookup(model_name)
        return spec.supports_vision if spec else False

    @classmethod
    def supports_audio(cls, model_name: str) -> bool:
        """Quick check: does this model support audio input?"""
        spec = cls.lookup(model_name)
        return spec.supports_audio if spec else False

    @classmethod
    def context_window(cls, model_name: str) -> Optional[int]:
        """Look up context window size, or None if unknown."""
        spec = cls.lookup(model_name)
        return spec.context_window if spec else None

    @classmethod
    def list_models(cls) -> List[ModelSpec]:
        """Return all registered model specs."""
        with cls._lock:
            return list(cls._registry.values())


# ---------------------------------------------------------------------------
# Pre-populated catalog — well-known models (Apr 2026)
# ---------------------------------------------------------------------------

def _populate_catalog() -> None:
    _models = [
        # ── OpenAI ─────────────────────────────────────────────────
        ModelSpec(id="gpt-4o", model="gpt-4o", provider="openai",
                  context_window=128_000, max_output_tokens=16_384,
                  modalities=["text", "image", "audio"], output_modalities=["text", "audio"],
                  supports_vision=True, supports_audio=True, supports_tool_calling=True,
                  supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=2.50, output_cost_per_mtok=10.00),
        ModelSpec(id="gpt-4o-mini", model="gpt-4o-mini", provider="openai",
                  context_window=128_000, max_output_tokens=16_384,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True,
                  supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=0.15, output_cost_per_mtok=0.60),
        ModelSpec(id="gpt-4.1", model="gpt-4.1", provider="openai",
                  context_window=1_047_576, max_output_tokens=32_768,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True,
                  supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=2.00, output_cost_per_mtok=8.00),
        ModelSpec(id="gpt-4.1-mini", model="gpt-4.1-mini", provider="openai",
                  context_window=1_047_576, max_output_tokens=32_768,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True,
                  supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=0.40, output_cost_per_mtok=1.60),
        ModelSpec(id="gpt-4.1-nano", model="gpt-4.1-nano", provider="openai",
                  context_window=1_047_576, max_output_tokens=32_768,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True,
                  supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=0.10, output_cost_per_mtok=0.40),
        ModelSpec(id="o4-mini", model="o4-mini", provider="openai",
                  context_window=200_000, max_output_tokens=100_000,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True,
                  supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=1.10, output_cost_per_mtok=4.40),
        ModelSpec(id="o3", model="o3", provider="openai",
                  context_window=200_000, max_output_tokens=100_000,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True,
                  supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=2.00, output_cost_per_mtok=8.00),
        # ── Anthropic ──────────────────────────────────────────────
        ModelSpec(id="claude-sonnet-4", model="claude-sonnet-4", provider="anthropic",
                  context_window=200_000, max_output_tokens=16_000,
                  modalities=["text", "image", "file"], output_modalities=["text"],
                  supports_vision=True, supports_file_input=True,
                  supports_tool_calling=True, supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=3.00, output_cost_per_mtok=15.00),
        ModelSpec(id="claude-opus-4", model="claude-opus-4", provider="anthropic",
                  context_window=200_000, max_output_tokens=32_000,
                  modalities=["text", "image", "file"], output_modalities=["text"],
                  supports_vision=True, supports_file_input=True,
                  supports_tool_calling=True, supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=15.00, output_cost_per_mtok=75.00),
        ModelSpec(id="claude-3-5-sonnet", model="claude-3-5-sonnet", provider="anthropic",
                  context_window=200_000, max_output_tokens=8_192,
                  modalities=["text", "image", "file"], output_modalities=["text"],
                  supports_vision=True, supports_file_input=True,
                  supports_tool_calling=True, supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=3.00, output_cost_per_mtok=15.00),
        ModelSpec(id="claude-3-5-haiku", model="claude-3-5-haiku", provider="anthropic",
                  context_window=200_000, max_output_tokens=8_192,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True,
                  supports_tool_calling=True, supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=0.80, output_cost_per_mtok=4.00),
        # ── Google ─────────────────────────────────────────────────
        ModelSpec(id="gemini-2.5-pro", model="gemini-2.5-pro", provider="google",
                  context_window=1_048_576, max_output_tokens=65_536,
                  modalities=["text", "image", "audio", "video", "file"],
                  output_modalities=["text"],
                  supports_vision=True, supports_audio=True, supports_file_input=True,
                  supports_tool_calling=True, supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=1.25, output_cost_per_mtok=10.00),
        ModelSpec(id="gemini-2.5-flash", model="gemini-2.5-flash", provider="google",
                  context_window=1_048_576, max_output_tokens=65_536,
                  modalities=["text", "image", "audio", "video", "file"],
                  output_modalities=["text"],
                  supports_vision=True, supports_audio=True, supports_file_input=True,
                  supports_tool_calling=True, supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=0.15, output_cost_per_mtok=0.60),
        ModelSpec(id="gemini-2.0-flash", model="gemini-2.0-flash", provider="google",
                  context_window=1_048_576, max_output_tokens=8_192,
                  modalities=["text", "image", "audio", "video"],
                  output_modalities=["text", "image", "audio"],
                  supports_vision=True, supports_audio=True, supports_image_output=True,
                  supports_tool_calling=True, supports_streaming=True, supports_json_mode=True,
                  input_cost_per_mtok=0.10, output_cost_per_mtok=0.40),
        # ── Meta (via proxy) ────────────────────────────────────────
        ModelSpec(id="llama-4-maverick", model="llama-4-maverick", provider="meta",
                  context_window=1_048_576, max_output_tokens=32_768,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True, supports_streaming=True),
        ModelSpec(id="llama-4-scout", model="llama-4-scout", provider="meta",
                  context_window=512_000, max_output_tokens=32_768,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True, supports_streaming=True),
        ModelSpec(id="llama-3.3", model="llama-3.3", provider="meta",
                  context_window=128_000, max_output_tokens=4_096,
                  modalities=["text"], output_modalities=["text"],
                  supports_tool_calling=True, supports_streaming=True),
        # ── Mistral ────────────────────────────────────────────────
        ModelSpec(id="mistral-large", model="mistral-large", provider="mistral",
                  context_window=128_000, max_output_tokens=4_096,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True, supports_tool_calling=True, supports_streaming=True,
                  supports_json_mode=True),
        # ── Local / Ollama ─────────────────────────────────────────
        ModelSpec(id="llava", model="llava", provider="ollama",
                  context_window=4_096, max_output_tokens=2_048,
                  modalities=["text", "image"], output_modalities=["text"],
                  supports_vision=True),
    ]
    for spec in _models:
        ModelCatalog.register(spec)

_populate_catalog()


class ModelContract(CapabilityContract):

    contract_id = "model"
    cardinality = Cardinality.EXACTLY_ONE
    """Contract for model access providers.

    Parallel to ToolContract:
      ToolContract    →  on_collect_tools()  +  on_execute_tool()
      ModelContract  →  on_collect_models()  +  complete()

    Each plugin declares a ``provider_id`` (e.g. "openai", "ollama", "mock")
    and implements ``complete()`` for that backend.
    """

    provider_id: str = ""  # Subclasses MUST set this

    # -- Hook-based discovery (parallel to on_collect_tools) -------------

    def on_collect_models(self, **kwargs) -> List[Dict[str, Any]]:
        """Hook: report which provider this plugin serves.

        Returns a list of descriptors, typically one per plugin instance:
        ``[{"provider": "openai", "available": True, ...}]``
        """
        return [{
            "provider": self.provider_id,
            "available": self.available,
        }]

    # -- Completion interface --------------------------------------------

    def complete(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """Run a chat completion and return a uniform response.

        Args:
            tools: Optional OpenAI-format tool specs
                   ``[{"type": "function", "function": {"name": ..., ...}}]``.
                   When provided the model may return ``tool_calls`` in
                   ``LLMResponse.tool_calls`` instead of (or in addition to)
                   plain text content.
        """
        raise NotImplementedError

    @property
    def supports_tool_calling(self) -> bool:
        """Whether this backend supports the ``tools=`` API parameter.

        Providers that implement OpenAI-compatible function calling should
        override this to return ``True``.  The runtime uses this flag to
        decide whether to use native tool calling or fall back to text-based
        dispatch.
        """
        return False

    @property
    def available(self) -> bool:
        """Whether this backend is ready to serve requests."""
        return False


# Backward-compatible alias used by runtime.py
ModelAccessContract = ModelContract



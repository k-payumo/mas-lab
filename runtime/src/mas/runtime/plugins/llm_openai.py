"""OpenAI-compatible model access plugin.

Works with any endpoint that exposes the OpenAI chat/completions API
(OpenAI, Azure, vLLM, LiteLLM proxy, Vertex AI gateway, etc.).

Manifest ``spec.model_access`` entry:
    - provider: "openai"
      module_path: "mas.runtime.plugins.llm_openai"
      class_name: "OpenAIModelAccess"
      params:
        api_key_env: "OPENAI_API_KEY"
        api_base: "https://api.openai.com/v1"   # optional
"""

from __future__ import annotations

import json
import logging
import os
import ssl
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.model_contract import ModelAccessContract, LLMResponse
from mas.runtime.secrets import resolve_secret

logger = logging.getLogger(__name__)

# Lazy import: openai may not be installed in every environment.
_openai_module = None


def _ssl_verify() -> ssl.SSLContext | str | bool:
    """Return an SSL verify context suitable for httpx.

    Resolution order:
      1. ``SSL_CERT_FILE`` / ``SSL_CERT_DIR`` env vars → honour user override
      2. ``truststore`` → delegates to the OS native cert store
         (macOS Security.framework, Windows CryptoAPI, Linux system store).
         This is the only approach that works behind corporate SSL-inspecting
         proxies (e.g. Cisco Secure Access) whose CA lives in the OS keychain.
      3. ``certifi`` → Mozilla root store (transitive dep of httpx)
      4. ``True`` → httpx default (typically fails on standalone Python)
    """
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return True  # let httpx use the env-var-configured certs
    try:
        import truststore
        ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        return ctx
    except ImportError:
        pass
    try:
        import certifi
        return certifi.where()
    except ImportError:
        return True


def _get_openai():
    global _openai_module
    if _openai_module is None:
        import openai as _mod

        # ----- Python 3.14 deadlock workaround (openai SDK) ---------------
        # The OpenAI client exposes .chat, .embeddings, etc. via
        # functools.cached_property.  On first access each property triggers
        # a lazy ``import openai.resources.<submodule>``.  Python 3.14
        # tightened the per-module import lock (_ModuleLock) making it
        # non-reentrant; when two async coroutines in the same event-loop
        # thread hit two different cached_property accessors concurrently
        # for the first time, the lock detects a circular wait and raises
        # ``_frozen_importlib._DeadlockError``.  Eagerly importing the
        # parent ``openai.resources`` here — while still single-threaded —
        # populates sys.modules so the cached_property paths never trigger
        # an import at all.
        # See: https://github.com/python/cpython/issues/105858
        # ------------------------------------------------------------------
        import openai.resources  # noqa: F401

        _openai_module = _mod
    return _openai_module


def _extract_usage(obj: Any) -> Dict[str, int]:
    """Extract token usage from an OpenAI response object."""
    usage = getattr(obj, "usage", None)
    if usage is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    return {
        "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
        "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
    }


class OpenAIModelAccess(ModelAccessContract):
    """Model access via the OpenAI SDK (any compatible endpoint).

    Prefix caching
    --------------
    Passer ``enable_prefix_cache=True`` pour annoter automatiquement les
    messages ``system`` avec ``cache_control: {"type": "ephemeral"}``,
    activant le prompt-prefix caching Anthropic (via beta header) ou
    Gemini (context caching). Les économies sont loggées depuis le champ
    ``usage.cache_read_input_tokens`` retourné par l'API.

    Manifest example :
        params:
          enable_prefix_cache: true
          cache_min_tokens: 1024   # ne pas cacher les préfixes trop courts
    """


    plugin_id  = "openai_model@v1"
    implements = ['model_access']
    provider_id = "openai"
    _api_base_warned: bool = False

    def __init__(
        self,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        api_key_env: str = "OPENAI_API_KEY",
        enable_prefix_cache: bool = False,
        cache_min_tokens: int = 1024,
        thinking_budget: int = 1024,
    ) -> None:
        super().__init__()
        self._api_base = api_base
        self._api_key = api_key or resolve_secret(api_key_env)
        self._client = None
        self._enable_prefix_cache = enable_prefix_cache
        self._cache_min_tokens = cache_min_tokens
        # When >0, extended thinking is requested for every LLM call.
        # LiteLLM standardises this across Claude and Gemini providers.
        self._thinking_budget = thinking_budget
        # Running totals for savings estimation
        self._cache_stats: Dict[str, int] = {
            "calls": 0,
            "cache_creation_tokens": 0,
            "cache_read_tokens": 0,
            "normal_tokens": 0,
        }

    # -- BasePlugin lifecycle --------------------------------------------

    def attach_agent(self, agent: Any) -> None:
        super().attach_agent(agent)
        if not self._api_base:
            self._api_base = self.config.get("llm_api_base")
        if not self._api_base:
            # Env-var fallback — standard OpenAI SDK convention (first non-empty wins):
            #   OPENAI_BASE_URL   — SDK v1+ standard; must include /v1
            #   OPENAI_API_BASE   — legacy LiteLLM / SDK v0 convention
            self._api_base = os.getenv("OPENAI_BASE_URL") or os.getenv("OPENAI_API_BASE")
            if self._api_base:
                logger.debug("api_base resolved from env: %s", self._api_base)
        if not self._api_base:
            if not OpenAIModelAccess._api_base_warned:
                OpenAIModelAccess._api_base_warned = True
                logger.warning(
                    "No api_base configured for LLM — will use the OpenAI default "
                    "endpoint (api.openai.com/v1). If this is unexpected, check that "
                    "your flavour or infra_refs set spec.llm.api_base and that "
                    "infra resolution succeeded (config/infra/)."
                )
        if not self._api_key:
            key_env = self.config.get("api_key_env", "OPENAI_API_KEY")
            self._api_key = resolve_secret(key_env)

    @property
    def available(self) -> bool:
        try:
            _get_openai()
        except Exception:
            return False
        return bool(
            self._api_key
            or self._api_base
            or self.config.get("llm_api_base")
            or os.getenv("OPENAI_BASE_URL")
            or os.getenv("OPENAI_API_BASE")
        )

    # -- Prefix cache helpers ------------------------------------------

    def _annotate_prefix_cache(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Return a copy of messages with cache_control on system messages.

        Only annotates if enable_prefix_cache is True. The annotation is
        compatible with Anthropic prompt caching (beta) and Gemini context
        caching via OpenAI-compatible proxies. Providers that don't support
        this field silently ignore the extra key.
        """
        if not self._enable_prefix_cache:
            return messages
        result = []
        for msg in messages:
            if msg.get("role") == "system":
                content = msg.get("content", "")
                # Rough token estimate: supports both str and multimodal list
                if isinstance(content, str):
                    estimated_tokens = len(content) // 4
                elif isinstance(content, list):
                    # Multimodal: estimate from text parts + fixed costs for media
                    from mas.runtime.contracts.content_types import estimate_content_tokens
                    estimated_tokens = estimate_content_tokens(content)
                else:
                    estimated_tokens = 0
                if estimated_tokens >= self._cache_min_tokens:
                    msg = {**msg, "cache_control": {"type": "ephemeral"}}
                    logger.debug(
                        f"prefix_cache: annotated system message (~{estimated_tokens} tokens)"
                    )
            result.append(msg)
        return result

    def _update_cache_stats(self, usage: Dict[str, int], raw_usage: Any) -> None:
        """Extract cache hit/miss tokens from API response usage object."""
        self._cache_stats["calls"] += 1
        self._cache_stats["normal_tokens"] += usage.get("prompt_tokens", 0)
        # Anthropic returns these fields; other providers may not
        cache_creation = int(getattr(raw_usage, "cache_creation_input_tokens", 0) or 0)
        cache_read = int(getattr(raw_usage, "cache_read_input_tokens", 0) or 0)
        self._cache_stats["cache_creation_tokens"] += cache_creation
        self._cache_stats["cache_read_tokens"] += cache_read
        if cache_creation or cache_read:
            logger.debug(
                f"prefix_cache: creation={cache_creation} read={cache_read} "
                f"(saved ~{cache_read} tokens at ~10% rate)"
            )

    def cache_savings_summary(self) -> Dict[str, Any]:
        """Return a summary of prefix cache savings for the current session."""
        stats = self._cache_stats
        total_prompt = stats["normal_tokens"]
        cache_read = stats["cache_read_tokens"]
        # Anthropic bills cache reads at 10% of normal rate
        saved_tokens = cache_read * 0.9
        fraction = saved_tokens / total_prompt if total_prompt else 0.0
        return {
            **stats,
            "estimated_saved_tokens": int(saved_tokens),
            "savings_fraction": round(fraction, 3),
        }

    # -- ModelAccessContract implementation ------------------------------

    def complete(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        openai = _get_openai()
        # httpx timeout: 60 s connect, 120 s read — prevents silent hangs
        import httpx
        http_client = httpx.Client(
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=5.0),
            verify=_ssl_verify(),
        )
        client = openai.OpenAI(base_url=self._api_base, api_key=self._api_key, http_client=http_client)
        messages = self._annotate_prefix_cache(messages)

        call_kwargs: Dict[str, Any] = {}
        if tools:
            call_kwargs["tools"] = tools
            call_kwargs["tool_choice"] = "auto"
        if self._thinking_budget > 0:
            # Only send the thinking param for models that support it.
            # Azure OpenAI, plain OpenAI, and vLLM reject unknown extra_body fields.
            _thinking_providers = ("claude", "anthropic", "vertex_ai/gemini", "gemini")
            _supports_thinking = any(model.lower().startswith(p) for p in _thinking_providers)
            if _supports_thinking:
                # LiteLLM unified format — works for Claude (bedrock/anthropic) and
                # Gemini (vertex_ai) without provider-specific branching.
                # Must go through extra_body: the OpenAI SDK rejects unknown top-level kwargs.
                call_kwargs["extra_body"] = {
                    "thinking": {
                        "type": "enabled",
                        "budget_tokens": self._thinking_budget,
                    }
                }

        logger.debug(
            "[llm] request  model=%s  messages=%d  tools=%d  max_tokens=%d  temp=%s",
            model, len(messages), len(tools or []), max_tokens, temperature,
        )
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            **call_kwargs,
        )
        choice = resp.choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        content = choice.message.content or ""
        raw_tool_calls = getattr(choice.message, "tool_calls", None)
        logger.debug(
            "[llm] response finish_reason=%r  content_len=%d  tool_calls=%s",
            finish_reason,
            len(content),
            [tc.function.name for tc in raw_tool_calls] if raw_tool_calls else [],
        )
        if not content and not raw_tool_calls:
            logger.warning(
                f"LLM returned empty content (finish_reason={finish_reason!r}, "
                f"tool_calls=none, model={model!r}) — retrying once with max_tokens doubled"
            )
            # Retry once: some providers occasionally emit an empty first response.
            retry_messages = list(messages) + [{
                "role": "user",
                "content": (
                    "Your previous response was empty. Return a non-empty response now. "
                    "If a tool is needed, emit the tool call. Otherwise provide the requested content directly."
                ),
            }]
            retry_resp = client.chat.completions.create(
                model=model,
                messages=retry_messages,
                temperature=temperature,
                max_tokens=max_tokens * 2,
                **call_kwargs,
            )
            retry_choice = retry_resp.choices[0]
            content = retry_choice.message.content or ""
            raw_tool_calls = getattr(retry_choice.message, "tool_calls", None)
            if not content and not raw_tool_calls:
                retry_finish = getattr(retry_choice, "finish_reason", None)
                logger.error(
                    f"LLM returned empty content on retry "
                    f"(finish_reason={retry_finish!r}, model={model!r}). "
                    "The model may be unavailable or the prompt may have been refused."
                )
            usage = _extract_usage(retry_resp)
            if self._enable_prefix_cache:
                self._update_cache_stats(usage, getattr(retry_resp, "usage", None))
        else:
            usage = _extract_usage(resp)
            if self._enable_prefix_cache:
                self._update_cache_stats(usage, getattr(resp, "usage", None))

        # Parse native tool calls into normalised format.
        parsed_tool_calls: Optional[List[Dict[str, Any]]] = None
        if raw_tool_calls:
            parsed_tool_calls = []
            for tc in raw_tool_calls:
                try:
                    args = json.loads(tc.function.arguments)
                except (json.JSONDecodeError, AttributeError):
                    args = {}
                parsed_tool_calls.append({
                    "id": tc.id,
                    "name": tc.function.name,
                    "arguments": args,
                })

        # Extract extended thinking / reasoning content when present.
        # Supported formats:
        #   - Claude extended thinking:  choice.message.thinking  (str)
        #   - DeepSeek-R1 via litellm:   choice.message.reasoning_content  (str)
        #   - Anthropic content blocks:  [{"type": "thinking", "thinking": "..."}]
        # Use whichever choice object supplied the final content (retry takes precedence).
        msg_obj = locals().get("retry_choice", choice).message
        thinking: Optional[str] = (
            getattr(msg_obj, "thinking", None)
            or getattr(msg_obj, "reasoning_content", None)
        )
        if thinking is None:
            # Anthropic content-block format: list of typed blocks
            raw_content = getattr(msg_obj, "content", None)
            if isinstance(raw_content, list):
                thinking_blocks = [
                    b.get("thinking") or b.get("text", "")
                    for b in raw_content
                    if isinstance(b, dict) and b.get("type") == "thinking"
                ]
                if thinking_blocks:
                    thinking = "\n\n".join(thinking_blocks)

        return LLMResponse(
            content=content,
            usage=usage,
            tool_calls=parsed_tool_calls,
            thinking=thinking,
            finish_reason=finish_reason,
        )

    @property
    def supports_tool_calling(self) -> bool:
        return True

    # -- Async interface -------------------------------------------------

    async def complete_async(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """Async LLM call using ``openai.AsyncOpenAI``.

        Signature mirrors ``complete()`` but uses a non-blocking HTTP client,
        allowing concurrent fan-out via ``asyncio.gather()``.
        """
        openai = _get_openai()
        import httpx
        http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=5.0),
            verify=_ssl_verify(),
        )
        client = openai.AsyncOpenAI(
            base_url=self._api_base,
            api_key=self._api_key,
            http_client=http_client,
        )

        messages = self._annotate_prefix_cache(messages)

        call_kwargs: Dict[str, Any] = {}
        if tools:
            call_kwargs["tools"] = tools
            call_kwargs["tool_choice"] = "auto"
        if self._thinking_budget > 0:
            _thinking_providers = ("claude", "anthropic", "vertex_ai/gemini", "gemini")
            _supports_thinking = any(model.lower().startswith(p) for p in _thinking_providers)
            if _supports_thinking:
                call_kwargs["extra_body"] = {
                    "thinking": {
                        "type": "enabled",
                        "budget_tokens": self._thinking_budget,
                    }
                }

        logger.debug(
            "[llm-async] request  model=%s  messages=%d  tools=%d  max_tokens=%d  temp=%s",
            model, len(messages), len(tools or []), max_tokens, temperature,
        )

        try:
            resp = await client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **call_kwargs,
            )
        finally:
            await http_client.aclose()

        choice = resp.choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        content = choice.message.content or ""
        raw_tool_calls = getattr(choice.message, "tool_calls", None)

        logger.debug(
            "[llm-async] response finish_reason=%r  content_len=%d  tool_calls=%s",
            finish_reason, len(content),
            [tc.function.name for tc in raw_tool_calls] if raw_tool_calls else [],
        )

        usage = _extract_usage(resp)
        if self._enable_prefix_cache:
            self._update_cache_stats(usage, getattr(resp, "usage", None))

        # Parse native tool calls into normalised format.
        parsed_tool_calls: Optional[List[Dict[str, Any]]] = None
        if raw_tool_calls:
            parsed_tool_calls = []
            for tc in raw_tool_calls:
                try:
                    args = json.loads(tc.function.arguments)
                except (json.JSONDecodeError, AttributeError):
                    args = {}
                parsed_tool_calls.append({
                    "id": tc.id,
                    "name": tc.function.name,
                    "arguments": args,
                })

        # Extract extended thinking / reasoning content
        msg_obj = choice.message
        thinking: Optional[str] = (
            getattr(msg_obj, "thinking", None)
            or getattr(msg_obj, "reasoning_content", None)
        )
        if thinking is None:
            raw_content = getattr(msg_obj, "content", None)
            if isinstance(raw_content, list):
                thinking_blocks = [
                    b.get("thinking") or b.get("text", "")
                    for b in raw_content
                    if isinstance(b, dict) and b.get("type") == "thinking"
                ]
                if thinking_blocks:
                    thinking = "\n\n".join(thinking_blocks)

        return LLMResponse(
            content=content,
            usage=usage,
            tool_calls=parsed_tool_calls,
            thinking=thinking,
            finish_reason=finish_reason,
        )

    @property
    def available(self) -> bool:
        try:
            _get_openai()
            return True
        except ImportError:
            return False


# Backward compat alias
OpenAILLMPlugin = OpenAIModelAccess

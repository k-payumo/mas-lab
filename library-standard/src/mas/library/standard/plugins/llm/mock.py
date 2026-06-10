"""Mock / cache-first model access plugin.

Used for:
- ``mock`` mode: returns only cached responses (no network).
- ``cache`` mode: checks cache first, falls back to a wrapped real access plugin.
- ``cache_write``: stores live responses for future replays.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.library.standard.mock_llm import (
    load_cache,
    lookup_response,
    resolve_cache_path,
    store_response,
)
from mas.runtime.contracts.model_contract import LLMResponse, ModelContract

logger = logging.getLogger(__name__)

_ZERO_USAGE: Dict[str, int] = {
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "total_tokens": 0,
}


class MockModelAccess(ModelContract):
    """Model access that serves cached/mock responses.

    Parameters
    ----------
    cache_path : str | Path | None
        Explicit path to the cache JSON file.
    fallback : ModelContract | None
        Optional live access plugin used in *cache-first* mode.
    cache_write : bool
        Whether to persist fallback responses into the cache.
    cache_write_mode : str
        ``"overwrite"`` (default) or ``"append"``.
    """

    provider_id = "mock"

    def __init__(
        self,
        cache_path: Optional[str | Path] = None,
        fallback: Optional[ModelContract] = None,
        cache_write: bool = False,
        cache_write_mode: str = "overwrite",
    ) -> None:
        super().__init__()
        self._cache_path = resolve_cache_path(str(cache_path) if cache_path else None)
        self._fallback = fallback
        self._cache_write = cache_write
        self._cache_write_mode = cache_write_mode
        self._cache_data: Dict[str, Any] | None = None

    def _get_cache(self) -> Dict[str, Any]:
        if self._cache_data is None:
            self._cache_data = load_cache(self._cache_path)
        return self._cache_data

    @staticmethod
    def _last_user_text(messages: List[Dict[str, Any]]) -> str:
        for msg in reversed(messages):
            if msg.get("role") != "user":
                continue
            content = msg.get("content", "")
            if isinstance(content, list):
                parts = [
                    p.get("text", "")
                    for p in content
                    if isinstance(p, dict) and p.get("type") == "text"
                ]
                return " ".join(parts).strip()
            return str(content).strip()
        return ""

    @classmethod
    def _offline_response(cls, messages: List[Dict[str, Any]]) -> str:
        """Return a deterministic mock answer for offline/CI runs."""
        text = cls._last_user_text(messages)
        normalized = text.replace(" ", "").lower()
        if normalized in {"whatis2+2?", "whatis2+2", "2+2?", "2+2"}:
            return "4"
        if text:
            return f"[mock-llm] Received: {text}"
        return "[mock-llm] Ready."

    # -- ModelContract implementation ------------------------------

    def complete(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        # 1. Try cache
        cache = self._get_cache()
        content, usage, _ = lookup_response(cache, model, messages)
        if content:
            return LLMResponse(
                content=content,
                usage={
                    "prompt_tokens": int(usage.get("prompt_tokens", 0) or 0),
                    "completion_tokens": int(usage.get("completion_tokens", 0) or 0),
                    "total_tokens": int(usage.get("total_tokens", 0) or 0),
                },
            )

        # 2. Fallback to live access (cache-first mode)
        if self._fallback and self._fallback.available:
            response = self._fallback.complete(model, messages, temperature, max_tokens, tools=tools)
            if self._cache_write:
                store_response(
                    self._cache_path,
                    model,
                    messages,
                    response.content,
                    response.usage,
                    mode=self._cache_write_mode,
                )
            return response

        # 3. No cache hit, no fallback — deterministic offline response
        return LLMResponse(
            content=self._offline_response(messages),
            usage=_ZERO_USAGE.copy(),
        )

    @property
    def available(self) -> bool:
        return True


# Backward compat alias
MockLLMPlugin = MockModelAccess

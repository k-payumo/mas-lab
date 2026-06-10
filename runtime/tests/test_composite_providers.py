"""Tests for composite model/tool provider routing."""

from __future__ import annotations

from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from mas.runtime.contracts.model_contract import LLMResponse, ModelAccessContract
from mas.runtime.contracts.tool_contract import ToolContract
from mas.runtime.core.composite_providers import CompositeModelProvider, CompositeToolProvider


class _StubModel(ModelAccessContract):
    provider_id = "stub"

    def __init__(self, ready: bool = True) -> None:
        self._ready = ready

    @property
    def available(self) -> bool:
        return self._ready

    def complete(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        temperature: float,
        max_tokens: int,
        tools: List[Dict[str, Any]] | None = None,
    ) -> LLMResponse:
        return LLMResponse(content="ok", model=model)


class _StubTool(ToolContract):
    def get_name(self) -> str:
        return "echo"

    def get_description(self) -> str:
        return "echo tool"

    def execute(self, **kwargs: Any) -> Dict[str, Any]:
        return {"echo": kwargs}


def _plugin_registry(*plugins: Any) -> MagicMock:
    registry = MagicMock()

    def _by_type(contract_type: type) -> list[Any]:
        return [p for p in plugins if isinstance(p, contract_type)]

    registry.get_plugins_by_type.side_effect = _by_type
    registry.collect_results.return_value = [
        {"name": "echo", "description": "echo tool", "parameters": {}}
    ]
    registry.execute_first_result.return_value = {"echo": {"x": 1}}
    return registry


def test_composite_model_provider_available_when_backend_ready() -> None:
    plugins = _plugin_registry(_StubModel(ready=True))
    provider = CompositeModelProvider(plugins, models={})
    assert provider.available is True


def test_composite_model_provider_unavailable_when_no_backend() -> None:
    plugins = _plugin_registry(_StubModel(ready=False))
    provider = CompositeModelProvider(plugins, models={})
    assert provider.available is False


def test_composite_tool_provider_available_when_tools_exist() -> None:
    plugins = _plugin_registry(_StubTool())
    provider = CompositeToolProvider(plugins)
    assert provider.available is True


def test_composite_tool_provider_unavailable_when_empty() -> None:
    plugins = MagicMock()
    plugins.collect_results.return_value = []
    provider = CompositeToolProvider(plugins)
    assert provider.available is False


def test_tool_contract_available_default() -> None:
    tool = _StubTool()
    assert tool.available is True

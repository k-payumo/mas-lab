"""Tests for OpenAI tool schema normalization."""
from __future__ import annotations

from mas.runtime.contracts.tool_contract import normalize_tools_for_openai


def test_normalize_flat_tool_spec():
    tools = [{
        "name": "knowledge_base",
        "description": "Search the web",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    }]
    out = normalize_tools_for_openai(tools)
    assert out is not None
    assert out[0]["type"] == "function"
    assert out[0]["function"]["name"] == "knowledge_base"
    assert out[0]["function"]["parameters"]["required"] == ["query"]


def test_normalize_passes_through_openai_format():
    already = [{
        "type": "function",
        "function": {"name": "x", "description": "d", "parameters": {"type": "object"}},
    }]
    assert normalize_tools_for_openai(already) == already


def test_normalize_empty_returns_none():
    assert normalize_tools_for_openai([]) is None
    assert normalize_tools_for_openai(None) is None

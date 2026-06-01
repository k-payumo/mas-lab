"""Tests for memory tools: resolve_standard_tool + MemoryToolProvider wiring.

Covers the bug where:
  - resolve_standard_tool("memory-search") returned None (hyphen not normalized)
  - resolve_standard_tool("memory_search") returned MemoryGetTool (first
    alphabetical class), silently dropping memory_store
  - The agent could never call memory_store → "remember this" requests failed
"""
from __future__ import annotations

import pytest

from mas.runtime.tools import resolve_standard_tool, MemoryToolProvider
from mas.runtime.tools.memory_search_tool import MemoryStoreTool, MemoryGetTool


# ---------------------------------------------------------------------------
# resolve_standard_tool
# ---------------------------------------------------------------------------

class TestResolveStandardTool:
    """resolve_standard_tool must return MemoryToolProvider for memory-search."""

    def test_memory_search_hyphen(self):
        """'memory-search' (overlay syntax) must resolve to MemoryToolProvider."""
        result = resolve_standard_tool("memory-search")
        assert result is not None, "'memory-search' was not resolved (returned None)"
        assert result["class_name"] == "MemoryToolProvider", (
            f"Expected MemoryToolProvider, got {result['class_name']}. "
            "Resolving to MemoryGetTool or MemorySearchTool silently drops memory_store."
        )

    def test_memory_search_underscore(self):
        """'memory_search' (underscore variant) also resolves to MemoryToolProvider."""
        result = resolve_standard_tool("memory_search")
        assert result is not None
        assert result["class_name"] == "MemoryToolProvider"

    def test_web_search_hyphen(self):
        """'web-search' (hyphenated) resolves correctly via normalization."""
        result = resolve_standard_tool("web-search")
        assert result is not None, "'web-search' was not resolved"

    def test_calculator(self):
        """Baseline: calculator still resolves."""
        result = resolve_standard_tool("calculator")
        assert result is not None
        assert "Calculator" in result["class_name"]

    def test_unknown_tool(self):
        """Unknown tool names return None without error."""
        assert resolve_standard_tool("no-such-tool-xyz") is None


# ---------------------------------------------------------------------------
# MemoryToolProvider — exposes all three memory tools
# ---------------------------------------------------------------------------

class TestMemoryToolProvider:
    """MemoryToolProvider must expose memory_search, memory_get, AND memory_store."""

    def setup_method(self):
        self.provider = MemoryToolProvider()

    def test_collect_tools_exposes_three_tools(self):
        tools = self.provider.on_collect_tools()
        names = {t["name"] for t in tools}
        assert names == {"memory_search", "memory_get", "memory_store"}, (
            f"Expected all three memory tools, got: {names}"
        )

    def test_memory_store_tool_present(self):
        """memory_store must be listed — it's what 'remember this' calls."""
        tools = self.provider.on_collect_tools()
        store = next((t for t in tools if t["name"] == "memory_store"), None)
        assert store is not None, "memory_store not in on_collect_tools() — 'remember this' will fail"

    def test_memory_store_without_backend_returns_error(self):
        """Without a wired backend, memory_store returns an error dict (not an exception)."""
        result = self.provider.on_execute_tool("memory_store", {"content": "test fact"})
        assert result is not None
        assert "error" in result

    def test_memory_get_without_backend_returns_error(self):
        result = self.provider.on_execute_tool("memory_get", {"key": "user_preferences"})
        assert result is not None
        assert "error" in result

    def test_unknown_tool_returns_none(self):
        """on_execute_tool returns None for unknown tool names."""
        result = self.provider.on_execute_tool("nonexistent_tool", {})
        assert result is None


# ---------------------------------------------------------------------------
# MemoryToolProvider — end-to-end with in-memory SemanticMemoryPlugin
# ---------------------------------------------------------------------------

class TestMemoryToolProviderWithBackend:
    """Full round-trip: store a fact, then retrieve it."""

    @pytest.fixture
    def provider_with_backend(self):
        from mas.library.standard.plugins.memory.memory_semantic import SemanticMemoryPlugin
        backend = SemanticMemoryPlugin()  # in-memory SQLite, no embeddings
        backend._ensure_initialized()
        provider = MemoryToolProvider(memory_plugin=backend)
        return provider

    def test_store_and_retrieve(self, provider_with_backend):
        """memory_store followed by memory_search finds the stored fact."""
        p = provider_with_backend

        # Store a fact
        result = p.on_execute_tool("memory_store", {
            "content": "The user's favourite city is Vienna",
            "source": "user_preference",
        })
        assert result is not None
        assert result.get("status") == "stored", f"memory_store failed: {result}"

        # Retrieve it
        search_result = p.on_execute_tool("memory_search", {"query": "favourite city"})
        assert search_result is not None
        assert search_result.get("count", 0) > 0, (
            "memory_search returned 0 results after memory_store — storage not working"
        )
        texts = [r["text"] for r in search_result.get("results", [])]
        assert any("Vienna" in t for t in texts), f"Stored fact not found in results: {texts}"

    def test_store_replaces_existing(self, provider_with_backend):
        """Storing twice with the same content is idempotent (same doc_id via SHA-256)."""
        p = provider_with_backend
        r1 = p.on_execute_tool("memory_store", {"content": "User is vegetarian"})
        r2 = p.on_execute_tool("memory_store", {"content": "User is vegetarian"})
        assert r1["status"] == "stored"
        assert r2["status"] == "stored"
        assert r1["doc_id"] == r2["doc_id"], "Same content should yield same doc_id"

    def test_memory_wiring_propagates_to_children(self, provider_with_backend):
        """Setting ._memory on provider propagates to internal search/get/store tools."""
        from mas.library.standard.plugins.memory.memory_semantic import SemanticMemoryPlugin
        new_backend = SemanticMemoryPlugin()
        new_backend._ensure_initialized()

        provider = MemoryToolProvider()  # no backend initially
        assert provider._search._memory is None
        assert provider._store._memory is None

        provider._memory = new_backend  # triggers setter propagation

        assert provider._search._memory is new_backend
        assert provider._get._memory is new_backend
        assert provider._store._memory is new_backend

"""Tests for resource emulation, fault injection, and infra backend plugins.

Covers:
- ResourceEmulationPlugin modes (mock, replay, stub, snapshot, seeded, ephemeral)
- FaultInjectionPlugin schedules and fault types
- InfraBackendPlugin factory and ProcessBackend
- EmulationResolver integration
"""
from __future__ import annotations

import json
import pytest
import tempfile
from pathlib import Path
from typing import Any, Dict

from mas.runtime.plugins.resource_emulation_plugin import ResourceEmulationPlugin
from mas.runtime.plugins.fault_injection_plugin import FaultInjectionPlugin, FaultSchedule
from mas.runtime.plugins.infra_backend_plugin import (
    ServiceSpec, ProcessBackend, DockerBackend, K8sBackend, create_backend,
)


# =====================================================================
# ResourceEmulationPlugin
# =====================================================================

class TestResourceEmulationPlugin:
    """Test L1 infrastructure emulation modes."""

    def test_live_mode_is_noop(self):
        """live mode passes data through unchanged."""
        plugin = ResourceEmulationPlugin(llm="live", tools="live", memory="live")
        data = {"messages": [{"role": "user", "content": "Hello"}], "model": "gpt-4o"}
        result = plugin.on_pre_llm_call(data)
        assert "_cached_response" not in result

    def test_mock_llm_injects_response(self):
        """mock LLM mode injects a canned _cached_response."""
        plugin = ResourceEmulationPlugin(llm="mock")
        data = {"messages": [{"role": "user", "content": "Hello"}], "model": "gpt-4o"}
        result = plugin.on_pre_llm_call(data)
        assert "_cached_response" in result
        resp = result["_cached_response"]
        assert hasattr(resp, "content") or isinstance(resp, dict)

    def test_mock_llm_with_custom_response(self):
        """mock LLM mode uses model-specific canned responses."""
        plugin = ResourceEmulationPlugin(
            llm="mock",
            mock_llm_responses={"gpt-4o": "Custom mock answer"},
        )
        data = {"messages": [{"role": "user", "content": "Hi"}], "model": "gpt-4o"}
        result = plugin.on_pre_llm_call(data)
        resp = result["_cached_response"]
        content = resp.content if hasattr(resp, "content") else resp["content"]
        assert content == "Custom mock answer"

    def test_mock_tool_skips_execution(self):
        """mock tool mode sets _skip_execution and returns synthetic data."""
        plugin = ResourceEmulationPlugin(
            tools="mock",
            mock_tool_responses={"web_search": {"results": ["mock result"]}},
        )
        data = {"tool_name": "web_search", "args": {"query": "test"}}
        result = plugin.on_pre_tool_call(data)
        assert result["_skip_execution"] is True
        assert result["_emulated_response"]["results"] == ["mock result"]

    def test_stub_tool_returns_empty(self):
        """stub tool mode returns minimal output."""
        plugin = ResourceEmulationPlugin(tools="stub")
        data = {"tool_name": "calculator", "args": {"expr": "2+2"}}
        result = plugin.on_pre_tool_call(data)
        assert result["_skip_execution"] is True
        assert result["_emulated_response"]["result"] == ""

    def test_mock_memory_returns_canned(self):
        """mock memory mode returns pre-configured results."""
        entries = [{"content": "Paris is the capital of France", "score": 0.9}]
        plugin = ResourceEmulationPlugin(memory="mock", mock_memory_results=entries)
        data = {"query": "capital of France"}
        result = plugin.on_memory_search(data)
        assert result["_skip_execution"] is True
        assert len(result["_emulated_results"]) == 1

    def test_ephemeral_memory_isolates_runs(self):
        """ephemeral memory stores data in-memory, discarded on reset."""
        plugin = ResourceEmulationPlugin(memory="ephemeral")
        # Store
        store_data = {"content": "test entry", "metadata": {}}
        plugin.on_memory_store(store_data)
        assert len(plugin._ephemeral_memory) == 1
        # Search
        search_data = {"query": "test"}
        result = plugin.on_memory_search(search_data)
        assert result["_skip_execution"] is True
        assert len(result["_emulated_results"]) == 1
        # Reset
        plugin.reset()
        assert len(plugin._ephemeral_memory) == 0

    def test_snapshot_memory_is_readonly(self):
        """snapshot memory discards writes."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump([{"content": "snapshot entry"}], f)
            f.flush()
            plugin = ResourceEmulationPlugin(
                memory="snapshot",
                memory_snapshot_path=Path(f.name),
            )
        # Search loads from snapshot
        result = plugin.on_memory_search({"query": "snapshot"})
        assert result["_skip_execution"] is True
        # Store is discarded
        plugin.on_memory_store({"content": "new entry"})
        # Still only has the original snapshot entries after reload
        plugin.reset()
        result2 = plugin.on_memory_search({"query": "snapshot"})
        assert result2["_skip_execution"] is True

    def test_mock_embedding_deterministic(self):
        """mock embedding produces deterministic vectors from content hash."""
        plugin = ResourceEmulationPlugin(embeddings="mock", mock_embedding_dim=64)
        data = {"text": "test embedding"}
        result = plugin.on_embed(data)
        assert result["_skip_execution"] is True
        assert len(result["_emulated_embedding"]) == 64
        # Same input → same output
        result2 = plugin.on_embed({"text": "test embedding"})
        assert result2["_emulated_embedding"] == result["_emulated_embedding"]
        # Different input → different output
        result3 = plugin.on_embed({"text": "different text"})
        assert result3["_emulated_embedding"] != result["_emulated_embedding"]

    def test_none_data_passthrough(self):
        """None data is passed through without error."""
        plugin = ResourceEmulationPlugin(llm="mock", tools="mock")
        assert plugin.on_pre_llm_call(None) is None
        assert plugin.on_pre_tool_call(None) is None
        assert plugin.on_memory_search(None) is None
        assert plugin.on_embed(None) is None

    def test_invalid_mode_raises(self):
        """Invalid mode raises AssertionError."""
        with pytest.raises(AssertionError):
            ResourceEmulationPlugin(llm="invalid")
        with pytest.raises(AssertionError):
            ResourceEmulationPlugin(tools="invalid")
        with pytest.raises(AssertionError):
            ResourceEmulationPlugin(memory="invalid")

    def test_cache_write_and_read(self):
        """cache_root enables disk-based LLM caching (subsumes LLMCachePlugin)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_root = Path(tmpdir) / "cache"

            # First run: live mode with cache recording (miss → save)
            plugin = ResourceEmulationPlugin(llm="live", cache_root=cache_root)
            # Manually create the calls dir since attach_agent isn't called
            (cache_root / "calls").mkdir(parents=True)

            data = {"messages": [{"role": "user", "content": "Hi"}], "model": "gpt-4o"}
            result = plugin.on_pre_llm_call(data)
            # Miss — no _cached_response
            assert "_cached_response" not in result
            assert plugin._miss_count == 1
            assert plugin._pending_cache_key is not None

            # Simulate post_llm_call with real response
            post_data = {"content": "Hello! How can I help?", "usage": {"prompt_tokens": 5, "completion_tokens": 8, "total_tokens": 13}}
            plugin.on_post_llm_call(post_data)

            # Verify cache file was written
            cache_files = list((cache_root / "calls").glob("*.json"))
            assert len(cache_files) == 1

            # Second call: same messages → cache hit
            data2 = {"messages": [{"role": "user", "content": "Hi"}], "model": "gpt-4o"}
            result2 = plugin.on_pre_llm_call(data2)
            assert "_cached_response" in result2
            assert plugin._hit_count == 1
            resp = result2["_cached_response"]
            assert resp.content == "Hello! How can I help?"

    def test_cache_no_save_on_hit(self):
        """Cache hit does not re-save to disk."""
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_root = Path(tmpdir) / "cache"
            (cache_root / "calls").mkdir(parents=True)

            plugin = ResourceEmulationPlugin(llm="live", cache_root=cache_root)

            # Write a cache entry manually
            import hashlib
            key_data = json.dumps({"model": "gpt-4o", "messages": [{"role": "user", "content": "cached"}]}, sort_keys=True)
            key = hashlib.sha256(key_data.encode()).hexdigest()
            entry = {"key": key, "model": "gpt-4o", "response": {"content": "cached response", "usage": {}}}
            (cache_root / "calls" / f"{key}.json").write_text(json.dumps(entry))

            # Hit
            data = {"messages": [{"role": "user", "content": "cached"}], "model": "gpt-4o"}
            result = plugin.on_pre_llm_call(data)
            assert "_cached_response" in result
            assert plugin._hit_count == 1

    def test_cache_disabled_by_default(self):
        """When cache_root is None and no env var, no caching occurs."""
        plugin = ResourceEmulationPlugin(llm="live")
        # No cache_root, no env var → _cache_root stays None after init
        assert plugin._cache_root is None
        data = {"messages": [{"role": "user", "content": "test"}], "model": "x"}
        result = plugin.on_pre_llm_call(data)
        assert "_cached_response" not in result
        assert plugin._hit_count == 0
        assert plugin._miss_count == 0


# =====================================================================
# FaultInjectionPlugin
# =====================================================================

class TestFaultSchedule:
    """Test FaultSchedule activation logic."""

    def test_always_fires(self):
        schedule = FaultSchedule(probability=1.0)
        assert schedule.should_fire() is True
        assert schedule.should_fire() is True

    def test_never_fires(self):
        schedule = FaultSchedule(probability=0.0)
        assert schedule.should_fire() is False
        assert schedule.should_fire() is False

    def test_after_n_calls(self):
        schedule = FaultSchedule(probability=1.0, after_n_calls=3)
        assert schedule.should_fire() is False  # call 1
        assert schedule.should_fire() is False  # call 2
        assert schedule.should_fire() is False  # call 3
        assert schedule.should_fire() is True   # call 4

    def test_every_n_calls(self):
        schedule = FaultSchedule(every_n_calls=2)
        results = [schedule.should_fire() for _ in range(6)]
        # Fires on calls 2, 4, 6 (every 2nd call)
        assert results == [False, True, False, True, False, True]

    def test_max_faults(self):
        schedule = FaultSchedule(probability=1.0, max_faults=2)
        assert schedule.should_fire() is True
        assert schedule.should_fire() is True
        assert schedule.should_fire() is False  # max reached

    def test_seed_reproducibility(self):
        s1 = FaultSchedule(probability=0.5, seed=42)
        s2 = FaultSchedule(probability=0.5, seed=42)
        results1 = [s1.should_fire() for _ in range(20)]
        results2 = [s2.should_fire() for _ in range(20)]
        assert results1 == results2

    def test_reset(self):
        schedule = FaultSchedule(probability=1.0, max_faults=1, seed=42)
        assert schedule.should_fire() is True
        assert schedule.should_fire() is False
        schedule.reset()
        assert schedule.should_fire() is True  # counter reset

    def test_from_dict(self):
        schedule = FaultSchedule.from_dict({
            "probability": 0.5,
            "after_n_calls": 2,
            "timeout_seconds": 10.0,
            "corruption_mode": "noise",
        })
        assert schedule.probability == 0.5
        assert schedule.after_n_calls == 2
        assert schedule.timeout_seconds == 10.0
        assert schedule.corruption_mode == "noise"


class TestFaultInjectionPlugin:
    """Test L1/L3 fault injection."""

    def test_tool_error_injection(self):
        """Tool error injection returns error response."""
        plugin = FaultInjectionPlugin(
            tool_errors={
                "web_search": FaultSchedule(probability=1.0, error_message="503 Service Unavailable"),
            },
        )
        data = {"tool_name": "web_search", "args": {"query": "test"}}
        result = plugin.on_pre_tool_call(data)
        assert result["_fault_injected"] is True
        assert result["_skip_execution"] is True
        assert result["_emulated_response"]["error_message"] == "503 Service Unavailable"

    def test_tool_error_wildcard(self):
        """Wildcard '*' applies to all tools."""
        plugin = FaultInjectionPlugin(
            tool_errors={"*": FaultSchedule(probability=1.0)},
        )
        data = {"tool_name": "any_tool", "args": {}}
        result = plugin.on_pre_tool_call(data)
        assert result["_fault_injected"] is True

    def test_tool_error_unaffected_tool(self):
        """Tools not in the schedule are unaffected."""
        plugin = FaultInjectionPlugin(
            tool_errors={"web_search": FaultSchedule(probability=1.0)},
        )
        data = {"tool_name": "calculator", "args": {}}
        result = plugin.on_pre_tool_call(data)
        assert "_fault_injected" not in result

    def test_memory_corruption_stale(self):
        """Stale memory corruption prepends [STALE] to content."""
        plugin = FaultInjectionPlugin(
            memory_corruption=FaultSchedule(probability=1.0, corruption_mode="stale"),
        )
        data = {"results": [{"content": "Paris is the capital of France"}]}
        result = plugin.on_post_memory_search(data)
        assert result["_fault_injected"] is True
        assert "[STALE" in result["results"][0]["content"]

    def test_memory_corruption_empty(self):
        """Empty corruption mode returns no results."""
        plugin = FaultInjectionPlugin(
            memory_corruption=FaultSchedule(probability=1.0, corruption_mode="empty"),
        )
        data = {"results": [{"content": "entry1"}, {"content": "entry2"}]}
        result = plugin.on_post_memory_search(data)
        assert result["results"] == []

    def test_memory_corruption_partial(self):
        """Partial corruption drops some results."""
        plugin = FaultInjectionPlugin(
            memory_corruption=FaultSchedule(probability=1.0, corruption_mode="partial"),
        )
        data = {"results": [{"content": f"entry{i}"} for i in range(10)]}
        result = plugin.on_post_memory_search(data)
        n_results = len(result["results"])
        assert 1 <= n_results < 10

    def test_no_fault_when_none(self):
        """Plugins with no configured faults pass data through."""
        plugin = FaultInjectionPlugin()
        data = {"messages": [{"role": "user", "content": "Hello"}]}
        assert plugin.on_pre_llm_call(data) == data
        data2 = {"tool_name": "calc", "args": {}}
        assert plugin.on_pre_tool_call(data2) == data2

    def test_from_dict(self):
        """YAML-style dict construction."""
        plugin = FaultInjectionPlugin.from_dict({
            "llm_timeout": {"probability": 0.3, "timeout_seconds": 5},
            "tool_errors": {"web_search": {"probability": 0.5, "error_code": 502}},
            "memory_corruption": {"probability": 0.2, "corruption_mode": "noise"},
        })
        assert plugin.llm_timeout is not None
        assert plugin.llm_timeout.probability == 0.3
        assert "web_search" in plugin.tool_errors
        assert plugin.memory_corruption.corruption_mode == "noise"

    def test_reset_clears_counters(self):
        """reset() clears fault counters for a new run."""
        plugin = FaultInjectionPlugin(
            llm_timeout=FaultSchedule(probability=1.0, max_faults=1),
        )
        # Fire once
        plugin.on_pre_llm_call({"messages": [], "model": "x"})
        assert plugin.llm_timeout._fault_count == 1
        # Reset
        plugin.reset()
        assert plugin.llm_timeout._fault_count == 0


# =====================================================================
# InfraBackendPlugin
# =====================================================================

class TestInfraBackend:
    """Test infrastructure backend factory and ServiceSpec."""

    def test_create_process_backend(self):
        backend = create_backend("process")
        assert isinstance(backend, ProcessBackend)

    def test_create_docker_backend(self):
        backend = create_backend("docker", registry="ghcr.io/test")
        assert isinstance(backend, DockerBackend)
        assert backend._registry == "ghcr.io/test"

    def test_create_k8s_backend(self):
        backend = create_backend("k8s", namespace="test-ns")
        assert isinstance(backend, K8sBackend)
        assert backend._namespace == "test-ns"

    def test_unknown_backend_raises(self):
        with pytest.raises(ValueError, match="Unknown infra backend"):
            create_backend("nonexistent")

    def test_service_spec_from_dict(self):
        spec = ServiceSpec.from_dict({
            "name": "mcp_server",
            "command": ["python", "-m", "mcp"],
            "port": 9090,
            "env": {"MCP_PORT": "9090"},
            "health_endpoint": "/healthz",
        })
        assert spec.name == "mcp_server"
        assert spec.port == 9090
        assert spec.env["MCP_PORT"] == "9090"


# =====================================================================
# EmulationResolver integration
# =====================================================================

class TestEmulationResolver:
    """Test emulation spec → plugin resolution."""

    def test_all_live_returns_empty(self):
        from mas.lab.emulation_resolver import resolve_emulation_plugins
        from mas.lab.lab.config import EmulationSpec

        emul = EmulationSpec.from_dict({})
        plugins = resolve_emulation_plugins(emul)
        assert len(plugins) == 0

    def test_mixed_modes_creates_resource_plugin(self):
        from mas.lab.emulation_resolver import resolve_emulation_plugins
        from mas.lab.lab.config import EmulationSpec

        emul = EmulationSpec.from_dict({
            "infra": {"llm": "mock", "tools": "stub"},
        })
        plugins = resolve_emulation_plugins(emul)
        assert len(plugins) == 1
        plugin, name, priority = plugins[0]
        assert name == "resource_emulation"
        assert priority == 2

    def test_faults_config_creates_fault_plugin(self):
        from mas.lab.emulation_resolver import resolve_emulation_plugins
        from mas.lab.lab.config import EmulationSpec

        emul = EmulationSpec.from_dict({})
        plugins = resolve_emulation_plugins(emul, faults_config={
            "tool_errors": {"*": {"probability": 1.0}},
        })
        assert len(plugins) == 1
        plugin, name, priority = plugins[0]
        assert name == "fault_injection"
        assert priority == 25

    def test_reset_emulation_plugins(self):
        from mas.lab.emulation_resolver import resolve_emulation_plugins, reset_emulation_plugins
        from mas.lab.lab.config import EmulationSpec

        emul = EmulationSpec.from_dict({"infra": {"memory": "ephemeral"}})
        plugins = resolve_emulation_plugins(emul)
        # Trigger some ephemeral state
        plugin = plugins[0][0]
        plugin._ephemeral_memory.append({"content": "test"})
        assert len(plugin._ephemeral_memory) == 1
        # Reset
        reset_emulation_plugins(plugins)
        assert len(plugin._ephemeral_memory) == 0

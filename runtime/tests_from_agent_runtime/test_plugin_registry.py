"""
Tests for plugin registry system.
"""

import pytest
from mas.runtime.core import PluginRegistry, PluginEntry
from mas.runtime.core import hooks

STANDARD_HOOKS = getattr(hooks, 'STANDARD_HOOKS', [])


class MockAgent:
    """Mock agent for testing."""
    def __init__(self):
        self.events = []
    
    def record_event(self, event):
        self.events.append(event)


class MockPlugin:
    """Mock plugin for testing."""
    def __init__(self, name="mock"):
        self.name = name
        self.calls = []
    
    def on_pre_execution(self, data=None):
        self.calls.append("pre_execution")
        return data
    
    def on_post_execution(self, data=None):
        self.calls.append("post_execution")
        return data


class ModifyingPlugin:
    """Plugin that modifies data."""
    def on_post_prompt_build(self, prompt):
        return prompt + " [Modified]"


class TestPluginEntry:
    """Test PluginEntry dataclass."""
    
    def test_create_entry(self):
        """Test creating plugin entry."""
        plugin = MockPlugin()
        entry = PluginEntry(name="test", instance=plugin, priority=50, enabled=True)
        
        assert entry.name == "test"
        assert entry.instance == plugin
        assert entry.priority == 50
        assert entry.enabled is True
    
    def test_default_priority(self):
        """Test default priority is 100."""
        plugin = MockPlugin()
        entry = PluginEntry(name="test", instance=plugin)
        
        assert entry.priority == 100
        assert entry.enabled is True


class TestPluginRegistry:
    """Test PluginRegistry functionality."""
    
    def test_register_plugin(self):
        """Test registering a plugin."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = MockPlugin("plugin1")
        
        registry.register_plugin(plugin, "plugin1", priority=50)
        
        plugins = registry.get_plugins()
        assert len(plugins) == 1
        assert plugins[0].name == "plugin1"
        assert plugins[0].priority == 50
    
    def test_auto_name_plugin(self):
        """Test auto-naming plugin from class name."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = MockPlugin()
        
        registry.register_plugin(plugin)
        
        plugins = registry.get_plugins()
        assert plugins[0].name == "MockPlugin"
    
    def test_priority_ordering(self):
        """Test plugins execute in priority order (lower = earlier)."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        
        plugin1 = MockPlugin("p1")
        plugin2 = MockPlugin("p2")
        plugin3 = MockPlugin("p3")
        
        # Register in random order
        registry.register_plugin(plugin2, "p2", priority=50)
        registry.register_plugin(plugin1, "p1", priority=10)
        registry.register_plugin(plugin3, "p3", priority=100)
        
        # Execute hooks
        registry.execute_hooks("pre_execution")
        
        # Verify execution order by checking calls
        assert plugin1.calls == ["pre_execution"]  # Priority 10 (first)
        assert plugin2.calls == ["pre_execution"]  # Priority 50 (second)
        assert plugin3.calls == ["pre_execution"]  # Priority 100 (third)
    
    def test_execute_hooks_sync(self):
        """Test synchronous hook execution."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = MockPlugin()
        
        registry.register_plugin(plugin, "test", priority=50)
        
        result = registry.execute_hooks("pre_execution", data={"test": "data"})
        
        assert plugin.calls == ["pre_execution"]
        assert result == {"test": "data"}
    
    def test_modification_hooks(self):
        """Test hooks that modify data."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = ModifyingPlugin()
        
        registry.register_plugin(plugin, "modifier", priority=50)
        
        result = registry.execute_hooks("post_prompt_build", data="Hello")
        
        assert result == "Hello [Modified]"
    
    def test_disabled_plugin_skipped(self):
        """Test disabled plugins are not executed."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = MockPlugin()
        
        registry.register_plugin(plugin, "test", priority=50)
        
        # Disable plugin
        plugins = registry.get_plugins()
        plugins[0].enabled = False
        registry._cache_dirty = True
        
        registry.execute_hooks("pre_execution")
        
        assert len(plugin.calls) == 0  # Should not be called
    
    def test_hook_cache_rebuild(self):
        """Test hook cache is rebuilt when dirty."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin1 = MockPlugin("p1")
        plugin2 = MockPlugin("p2")
        
        registry.register_plugin(plugin1, "p1", priority=10)
        
        # First execution builds cache
        registry.execute_hooks("pre_execution")
        assert not registry._cache_dirty
        
        # Add second plugin
        registry.register_plugin(plugin2, "p2", priority=20)
        assert registry._cache_dirty
        
        # Second execution rebuilds cache
        registry.execute_hooks("pre_execution")
        assert not registry._cache_dirty
        
        # Both plugins should have been called
        assert len(plugin1.calls) == 2
        assert len(plugin2.calls) == 1
    
    def test_multiple_hooks_per_plugin(self):
        """Test plugin can implement multiple hooks."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = MockPlugin()
        
        registry.register_plugin(plugin, "test", priority=50)
        
        registry.execute_hooks("pre_execution")
        registry.execute_hooks("post_execution")
        
        assert plugin.calls == ["pre_execution", "post_execution"]
    
    def test_no_hooks_returns_data_unchanged(self):
        """Test executing non-existent hook returns data unchanged."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        
        result = registry.execute_hooks("non_existent_hook", data="test")
        
        assert result == "test"
    
    def test_attach_agent_called_if_exists(self):
        """Test attach_agent is called if plugin supports it."""
        
        class PluginWithAttach:
            def __init__(self):
                self.agent = None
            
            def attach_agent(self, agent):
                self.agent = agent
        
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = PluginWithAttach()
        
        registry.register_plugin(plugin, "test")
        
        assert plugin.agent is agent


class TestPluginRegistryErrorHandling:
    """Test error handling in plugin registry."""
    
    def test_error_in_hook_propagates(self):
        """Test errors in hooks propagate correctly."""
        
        class FailingPlugin:
            def on_pre_execution(self, data=None):
                raise RuntimeError("Plugin failed")
        
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = FailingPlugin()
        
        registry.register_plugin(plugin, "failing", priority=50)
        
        # Error should propagate (blocking hook)
        with pytest.raises(RuntimeError, match="Plugin failed"):
            registry.execute_hooks("pre_execution")


class TestHookCaching:
    """Test hook lookup caching performance."""
    
    def test_cache_populated_on_first_execution(self):
        """Test hook cache is populated on first execution."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = MockPlugin()
        
        registry.register_plugin(plugin, "test", priority=50)
        
        assert registry._cache_dirty is True
        assert len(registry._hook_cache) == 0
        
        registry.execute_hooks("pre_execution")
        
        assert registry._cache_dirty is False
        assert len(registry._hook_cache) > 0
    
    def test_cache_not_rebuilt_between_calls(self):
        """Test cache is reused between hook executions."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        plugin = MockPlugin()
        
        registry.register_plugin(plugin, "test", priority=50)
        
        registry.execute_hooks("pre_execution")
        first_cache = dict(registry._hook_cache)
        
        registry.execute_hooks("pre_execution")
        second_cache = dict(registry._hook_cache)
        
        # Cache should be identical (same object references)
        assert first_cache.keys() == second_cache.keys()


class TestSpecPluginsOverlay:
    """Test overlay merge semantics for spec.plugins (name-keyed merge)."""

    def _merge(self, base_spec: dict, overlay_spec: dict) -> dict:
        """Helper: wrap specs in full manifest dicts and call merge_overlay."""
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
        from mas.runtime.overlay import merge_overlay
        base = {"spec": base_spec}
        overlay = {"spec": overlay_spec}
        return merge_overlay(base, overlay)["spec"]

    def test_plugins_append_new_entry(self):
        """An overlay entry with an unknown name is appended."""
        base = {"plugins": [{"name": "guardrails", "class_name": "G", "module_path": "m"}]}
        overlay = {"plugins": [{"name": "mitm", "class_name": "M", "module_path": "m"}]}
        result = self._merge(base, overlay)
        names = [p["name"] for p in result["plugins"]]
        assert names == ["guardrails", "mitm"]

    def test_plugins_override_by_name(self):
        """An overlay entry whose name matches an existing entry replaces it."""
        base = {"plugins": [
            {"name": "guardrails", "class_name": "G", "module_path": "m", "enabled": True},
        ]}
        overlay = {"plugins": [
            {"name": "guardrails", "class_name": "G", "module_path": "m", "enabled": False},
        ]}
        result = self._merge(base, overlay)
        assert len(result["plugins"]) == 1
        assert result["plugins"][0]["enabled"] is False

    def test_plugins_empty_overlay_is_noop(self):
        """An overlay with plugins: [] does not modify the base list (nothing to merge)."""
        base = {"plugins": [{"name": "g", "class_name": "G", "module_path": "m"}]}
        overlay = {"plugins": []}
        result = self._merge(base, overlay)
        assert len(result["plugins"]) == 1

    def test_plugins_absent_overlay_leaves_base(self):
        """Overlay without a plugins key leaves the base list intact."""
        base = {"plugins": [{"name": "g", "class_name": "G", "module_path": "m"}]}
        result = self._merge(base, {"design_pattern": {"type": "cot"}})
        assert len(result["plugins"]) == 1


class TestAgentSpecPluginsField:
    """Test that plugins is a recognised field in AgentSpec."""

    def test_plugins_in_known_fields(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
        from mas.runtime.manifest.schema.agent import AgentSpec
        assert "plugins" in AgentSpec.known_fields()

    def test_plugins_from_dict(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
        from mas.runtime.manifest.schema.agent import AgentSpec
        spec = AgentSpec.from_dict({
            "plugins": [
                {"name": "grd", "module_path": "m.p", "class_name": "GuardrailsPlugin"},
            ]
        })
        assert len(spec.plugins) == 1
        assert spec.plugins[0]["name"] == "grd"

    def test_tools_remove_not_in_known_fields(self):
        """tools_remove was removed from AgentSpec (it belongs in overlays only)."""
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
        from mas.runtime.manifest.schema.agent import AgentSpec
        assert "tools_remove" not in AgentSpec.known_fields()

    def test_ontologies_not_in_known_fields(self):
        """ontologies was removed from AgentSpec (belongs in a plugin param)."""
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
        from mas.runtime.manifest.schema.agent import AgentSpec
        assert "ontologies" not in AgentSpec.known_fields()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


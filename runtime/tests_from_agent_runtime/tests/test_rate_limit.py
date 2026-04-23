
import pytest
import time
from unittest.mock import MagicMock
from mas.runtime.plugins.rate_limit import RateLimitPlugin
from mas.runtime.core.plugin_registry import PluginRegistry

# Generic Mock Loop for testing plugins
class GenericMockLoop:
    def __init__(self, plugins=None):
        self.registry = PluginRegistry(self)
        if plugins:
            for p in plugins:
                self.registry.register_plugin(p)
        self.execution_attempts = 0

    def call_tool(self, tool_name, args):
        context = MagicMock()
        self.execution_attempts += 1
        
        # Pre-hook
        self.registry.execute_hooks(
            "pre_tool_call", 
            data={"arguments": args}, 
            tool_name=tool_name, 
            context=context
        )
        
        # Simulated execution
        result = {"status": "ok", "data": "success"}
            
        # Post-hook
        self.registry.execute_hooks(
            "post_tool_call", 
            data={"result": result}, 
            tool_name=tool_name, 
            context=context
        )
        
        return result

def test_rate_limit_per_tool():
    # Limit: 2 calls per 1 second
    plugin = RateLimitPlugin(max_calls=2, window_seconds=1.0, per_tool=True)
    loop = GenericMockLoop([plugin])
    
    # 1. First call (OK)
    loop.call_tool("tool_a", {})
    
    # 2. Second call (OK)
    loop.call_tool("tool_a", {})
    
    # 3. Third call (Blocked)
    with pytest.raises(RuntimeError) as exc:
        loop.call_tool("tool_a", {})
    assert "Rate limit exceeded" in str(exc.value)
    
    # 4. Different tool (OK) - because per_tool=True
    loop.call_tool("tool_b", {})
    
    # Wait for window to pass
    time.sleep(1.1)
    
    # 5. First call after window (OK)
    loop.call_tool("tool_a", {})

def test_rate_limit_global():
    # Limit: 2 calls total per 1 second
    plugin = RateLimitPlugin(max_calls=2, window_seconds=1.0, per_tool=False)
    loop = GenericMockLoop([plugin])
    
    # 1. Call tool A (OK)
    loop.call_tool("tool_a", {})
    
    # 2. Call tool B (OK)
    loop.call_tool("tool_b", {})
    
    # 3. Call tool A again (Blocked) - limit is global
    with pytest.raises(RuntimeError) as exc:
        loop.call_tool("tool_a", {})
    assert "Rate limit exceeded" in str(exc.value)

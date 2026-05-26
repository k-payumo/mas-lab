import time
from unittest.mock import MagicMock

import pytest
from mas.library.standard.plugins.governance.circuit_breaker import CircuitBreakerPlugin, CircuitState
from mas.runtime.core.plugin_registry import PluginRegistry


# Mock SimpleAgentLoop to avoid dependency issues if it's broken
class MockLoop:
    def __init__(self):
        self.registry = PluginRegistry(self)
        self.registry.register_plugin(CircuitBreakerPlugin(failure_threshold=2, recovery_timeout=0.1))
        self.execution_attempts = 0

    def call_tool(self, tool_name, args):
        # Emulate SimpleAgentLoop's hook calls
        # Note: SimpleAgentLoop uses .call_hook, but PluginRegistry has .execute_hooks
        # We will use the correct method here to test the Plugin logic itself first.
        
        context = MagicMock()
        self.execution_attempts += 1
        
        # Pre-hook (should raise if blocked)
        self.registry.execute_hooks(
            "pre_tool_call", 
            data={"arguments": args}, 
            tool_name=tool_name, 
            context=context
        )
        
        # Execute (simulated)
        if args.get("fail"):
            result = {"status": "error", "error": "simulated failure"}
        else:
            result = {"status": "ok", "data": "success"}
            
        # Post-hook (updates state)
        self.registry.execute_hooks(
            "post_tool_call", 
            data={"result": result}, 
            tool_name=tool_name, 
            context=context
        )
        
        return result

def test_circuit_breaker_logic():
    loop = MockLoop()
    # Access the plugin instance directly to check internal state
    plugin_entry = loop.registry.get_plugins()[0]
    breaker = plugin_entry.instance
    
    # 1. Normal execution (Success)
    loop.call_tool("my_tool", {"fail": False})
    assert breaker._get_state("my_tool") == CircuitState.CLOSED
    
    # 2. First Failure (Count = 1)
    loop.call_tool("my_tool", {"fail": True})
    assert breaker._get_state("my_tool") == CircuitState.CLOSED
    assert breaker._failures["my_tool"] == 1
    
    # 3. Second Failure (Count = 2, Threshold reached -> OPEN)
    loop.call_tool("my_tool", {"fail": True})
    assert breaker._get_state("my_tool") == CircuitState.OPEN
    
    # 4. Next call should raise RuntimeError instantly (Fast Fail)
    with pytest.raises(RuntimeError) as excinfo:
        loop.call_tool("my_tool", {"fail": False})
    assert "Circuit Breaker OPEN" in str(excinfo.value)
    
    # 5. Wait for recovery timeout
    time.sleep(0.15)
    
    # 6. Next call should be allowed (HALF-OPEN probe)
    # We make it SUCCEED to close the circuit
    loop.call_tool("my_tool", {"fail": False})
    
    # 7. Should be closed now
    assert breaker._get_state("my_tool") == CircuitState.CLOSED
    assert breaker._failures["my_tool"] == 0

def test_circuit_breaker_probe_fail():
    loop = MockLoop()
    plugin_entry = loop.registry.get_plugins()[0]
    breaker = plugin_entry.instance
    
    # Force open state
    loop.call_tool("my_tool", {"fail": True})
    loop.call_tool("my_tool", {"fail": True})
    assert breaker._get_state("my_tool") == CircuitState.OPEN
    
    time.sleep(0.15)
    
    # Probe fails
    loop.call_tool("my_tool", {"fail": True})
    
    # Should stay open (re-open)
    assert breaker._get_state("my_tool") == CircuitState.OPEN
    
    # And immediate next call fails
    with pytest.raises(RuntimeError):
        loop.call_tool("my_tool", {"fail": False})

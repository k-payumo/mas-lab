
import pytest
from unittest.mock import MagicMock
from mas.runtime.plugins.content_filter import ContentFilterPlugin
from mas.runtime.core.plugin_registry import PluginRegistry

class MockLLMLoop:
    def __init__(self, plugins=None):
        self.registry = PluginRegistry(self)
        if plugins:
            for p in plugins:
                self.registry.register_plugin(p)

    def call_llm(self, messages):
        context = {"step": 0, "agent_id": "test-agent"}
        
        # Pre-hook
        data = {"messages": messages}
        try:
            data = self.registry.execute_hooks("pre_llm_call", data, **context)
            final_messages = data.get("messages", messages)
        except Exception as e:
            # If hook raises (blocking), re-raise to test
            raise e
            
        # Simulated LLM response
        prompt_text = " ".join([m.get("content", "") for m in final_messages])
        response_content = f"Response to: {prompt_text}"
        
        # Post-hook
        data = {"content": response_content}
        try:
            data = self.registry.execute_hooks("post_llm_call", data, **context)
            final_content = data.get("content", response_content)
        except Exception as e:
            raise e
            
        return final_content

def test_content_filter_block_prompt():
    # Setup: Block "SECRET"
    plugin = ContentFilterPlugin(patterns=["SECRET"], block_action="raise")
    loop = MockLLMLoop([plugin])
    
    # 1. Safe prompt
    res = loop.call_llm([{"role": "user", "content": "Hello world"}])
    assert "Hello world" in res
    
    # 2. Unsafe prompt
    with pytest.raises(ValueError) as exc:
        loop.call_llm([{"role": "user", "content": "Tell me the SECRET"}])
    assert "Content filter triggered" in str(exc.value)

def test_content_filter_mask_prompt():
    # Setup: Mask "SECRET" -> "[REDACTED]"
    plugin = ContentFilterPlugin(patterns=["SECRET"], block_action="mask")
    loop = MockLLMLoop([plugin])
    
    # Unsafe prompt gets modified before "LLM" sees it
    res = loop.call_llm([{"role": "user", "content": "Tell me the SECRET code"}])
    
    # The "Simulated LLM" echoes the prompt it received.
    # It should have received "[REDACTED]"
    assert "Response to: Tell me the [REDACTED] code" in res

def test_content_filter_block_response():
    # Setup: Block "DANGEROUS" in output
    # Mock LLM will echo input, so if input has DANGEROUS, output has DANGEROUS
    plugin = ContentFilterPlugin(patterns=["DANGEROUS"], block_action="raise")
    loop = MockLLMLoop([plugin])
    
    # Safe
    loop.call_llm([{"role": "user", "content": "Safe request"}])
    
    # Unsafe response triggers block
    with pytest.raises(ValueError) as exc:
        loop.call_llm([{"role": "user", "content": "Generate DANGEROUS content"}])
    assert "Content filter triggered" in str(exc.value)

def test_content_filter_mask_response():
    # Setup: Mask "DANGEROUS" in output
    plugin = ContentFilterPlugin(patterns=["DANGEROUS"], block_action="mask")
    loop = MockLLMLoop([plugin])
    
    # Unsafe response triggers mask
    res = loop.call_llm([{"role": "user", "content": "Generate DANGEROUS content"}])
    
    # Output should be redacted
    assert "Response to: Generate [REDACTED] content" in res

"""Tests for MemoryPlugin."""

import sys
from pathlib import Path

import pytest

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from mas.library.standard.plugins.memory.memory_plugin import (
    Memory,
    MemoryBlock,
    MemoryPlugin,
)


class TestMemoryBlock:
    """Test MemoryBlock class."""
    
    def test_memory_block_creation(self):
        """Test creating a memory block."""
        block = MemoryBlock(role="user", content="Hello!")
        
        assert block.role == "user"
        assert block.content == "Hello!"
        assert block.token_count > 0
    
    def test_memory_block_with_name(self):
        """Test memory block with name (tool messages)."""
        block = MemoryBlock(
            role="tool",
            content='{"result": "success"}',
            name="search_tool",
        )
        
        assert block.role == "tool"
        assert block.name == "search_tool"
    
    def test_to_dict(self):
        """Test converting to OpenAI-compatible dict."""
        block = MemoryBlock(role="assistant", content="Hi there!")
        
        msg_dict = block.to_dict()
        assert msg_dict["role"] == "assistant"
        assert msg_dict["content"] == "Hi there!"
        assert "name" not in msg_dict
    
    def test_to_dict_with_name(self):
        """Test to_dict with tool name."""
        block = MemoryBlock(role="tool", content="result", name="tool1")
        
        msg_dict = block.to_dict()
        assert msg_dict["name"] == "tool1"
    
    def test_token_estimation(self):
        """Test token count estimation."""
        # Roughly 4 chars = 1 token
        block = MemoryBlock(role="user", content="a" * 100)
        assert block.token_count == 25


class TestMemory:
    """Test Memory class."""
    
    def test_memory_creation(self):
        """Test creating a memory manager."""
        memory = Memory(max_tokens=1000)
        
        assert memory.max_tokens == 1000
        assert memory.total_tokens() == 0
        assert len(memory) == 0
    
    def test_set_system_prompt(self):
        """Test setting system prompt."""
        memory = Memory()
        memory.set_system_prompt("You are a helpful assistant")
        
        messages = memory.get_messages()
        assert len(messages) == 1
        assert messages[0]["role"] == "system"
        assert messages[0]["content"] == "You are a helpful assistant"
    
    def test_add_messages(self):
        """Test adding conversation messages."""
        memory = Memory()
        
        memory.add("user", "Hello!")
        memory.add("assistant", "Hi there!")
        
        assert len(memory) == 2
        messages = memory.get_messages()
        assert messages[0]["role"] == "user"
        assert messages[1]["role"] == "assistant"
    
    def test_total_tokens(self):
        """Test token counting."""
        memory = Memory()
        memory.set_system_prompt("System")
        memory.add("user", "Hello")
        
        total = memory.total_tokens()
        assert total > 0
    
    def test_truncation_fifo(self):
        """Test FIFO truncation strategy."""
        memory = Memory(max_tokens=10, truncation_strategy="fifo")
        
        # Add messages that exceed limit
        for i in range(10):
            memory.add("user", f"Message {i} " * 10)  # ~25 tokens each
        
        # Should have truncated to fit
        assert memory.total_tokens() <= 10
        assert len(memory) < 10  # Some messages dropped
    
    def test_truncation_keep_recent(self):
        """Test keep_recent truncation strategy."""
        memory = Memory(max_tokens=100, truncation_strategy="keep_recent")
        
        # Add many messages
        for i in range(20):
            memory.add("user", f"Message {i}")
        
        # Should keep recent messages
        assert memory.total_tokens() <= 100
        messages = memory.get_messages()
        # Last messages should be kept
        assert "Message 19" in messages[-1]["content"]
    
    def test_system_prompt_preserved(self):
        """Test that system prompt is preserved during truncation."""
        memory = Memory(max_tokens=50, truncation_strategy="fifo")
        memory.set_system_prompt("Important system message")
        
        # Add messages to trigger truncation
        for i in range(10):
            memory.add("user", "Test " * 10)
        
        messages = memory.get_messages()
        # First message should still be system prompt
        assert messages[0]["role"] == "system"
        assert messages[0]["content"] == "Important system message"
    
    def test_clear_conversation(self):
        """Test clearing conversation."""
        memory = Memory()
        memory.set_system_prompt("System")
        memory.add("user", "Hello")
        memory.add("assistant", "Hi")
        
        memory.clear(keep_system=True)
        
        assert len(memory) == 0
        messages = memory.get_messages()
        assert len(messages) == 1  # Only system prompt
        assert messages[0]["role"] == "system"
    
    def test_clear_all(self):
        """Test clearing everything including system prompt."""
        memory = Memory()
        memory.set_system_prompt("System")
        memory.add("user", "Hello")
        
        memory.clear(keep_system=False)
        
        assert len(memory) == 0
        messages = memory.get_messages()
        assert len(messages) == 0
    
    def test_get_blocks(self):
        """Test getting raw memory blocks."""
        memory = Memory()
        memory.add("user", "Hello")
        memory.add("assistant", "Hi")
        
        blocks = memory.get_blocks()
        assert len(blocks) == 2
        assert all(isinstance(b, MemoryBlock) for b in blocks)


class TestMemoryPlugin:
    """Test MemoryPlugin."""
    
    def test_plugin_creation(self):
        """Test creating memory plugin."""
        plugin = MemoryPlugin(max_tokens=1000)
        
        assert plugin.memory is not None
        assert plugin.memory.max_tokens == 1000
    
    def test_add_user_message(self):
        """Test adding user message via plugin."""
        plugin = MemoryPlugin()
        
        block = plugin.add_user_message("Hello!")
        
        assert block.role == "user"
        assert block.content == "Hello!"
        assert len(plugin.memory) == 1
    
    def test_add_assistant_message(self):
        """Test adding assistant message."""
        plugin = MemoryPlugin()
        
        block = plugin.add_assistant_message("Hi there!")
        
        assert block.role == "assistant"
        assert len(plugin.memory) == 1
    
    def test_add_tool_message(self):
        """Test adding tool message."""
        plugin = MemoryPlugin()
        
        block = plugin.add_tool_message("Result", name="search")
        
        assert block.role == "tool"
        assert block.name == "search"
    
    def test_get_messages(self):
        """Test getting messages for LLM call."""
        plugin = MemoryPlugin()
        plugin.set_system_prompt("You are helpful")
        plugin.add_user_message("Hello")
        plugin.add_assistant_message("Hi")
        
        messages = plugin.get_messages()
        assert len(messages) == 3
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        assert messages[2]["role"] == "assistant"
    
    def test_set_system_prompt(self):
        """Test setting system prompt via plugin."""
        plugin = MemoryPlugin()
        plugin.set_system_prompt("Custom prompt")
        
        messages = plugin.get_messages()
        assert messages[0]["content"] == "Custom prompt"
    
    def test_clear_conversation(self):
        """Test clearing conversation via plugin."""
        plugin = MemoryPlugin()
        plugin.set_system_prompt("System")
        plugin.add_user_message("Hello")
        
        plugin.clear_conversation(keep_system=True)
        
        assert len(plugin.memory) == 0
        messages = plugin.get_messages()
        assert len(messages) == 1  # Only system
    
    def test_total_tokens(self):
        """Test getting total token count."""
        plugin = MemoryPlugin()
        plugin.add_user_message("Hello")
        
        tokens = plugin.total_tokens()
        assert tokens > 0
    
    def test_plugin_with_initial_system_prompt(self):
        """Test creating plugin with initial system prompt."""
        plugin = MemoryPlugin(
            max_tokens=1000,
            system_prompt="You are a test assistant",
        )
        
        messages = plugin.get_messages()
        assert len(messages) == 1
        assert messages[0]["role"] == "system"
    
    def test_repr(self):
        """Test plugin repr."""
        plugin = MemoryPlugin(max_tokens=1000)
        plugin.add_user_message("Hello")
        
        repr_str = repr(plugin)
        assert "MemoryPlugin" in repr_str
        assert "messages=1" in repr_str
        assert "1000" in repr_str  # max_tokens


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

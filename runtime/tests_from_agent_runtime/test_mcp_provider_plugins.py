"""Tests for MCP Plugin and Contract Interfaces.

Validates:
- Base interfaces: ToolContract, PromptContract, MemoryContract
- Unified MCP implementation: MCPPlugin implements all 3 interfaces
- Architecture: MCP is ONE protocol serving tools, prompts, and memory

Architecture Note:
    MCP is a HIGH-LEVEL plugin that uses contract interfaces.
    Contracts are defined in interfaces/ (ToolContract, etc.).
    Low-level plugins (observability) use hooks directly.
"""

import pytest
from mas.runtime.interfaces import ToolContract, PromptContract, MemoryContract
from mas.runtime.plugins.mcp_plugin import MCPPlugin


class MockMCPClient:
    """Mock MCP client for testing provider plugins."""
    
    def __init__(self):
        self.tool_calls = []
        self.prompt_fetches = []
        self.memory_reads = []
        self.memory_writes = []
    
    def call_tool(self, agent_id, tool_name, arguments):
        """Record tool call and return mock result."""
        self.tool_calls.append({
            "agent_id": agent_id,
            "tool_name": tool_name,
            "arguments": arguments,
        })
        return {"status": "success", "tool": tool_name, "result": 42}
    
    def list_tools(self):
        """Return mock tool list."""
        return [
            {"name": "calculator", "description": "Math operations"},
            {"name": "search", "description": "Web search"},
        ]
    
    def fetch_prompt(self, prompt_ref):
        """Record prompt fetch and return mock prompt."""
        self.prompt_fetches.append(prompt_ref)
        prompt_id = prompt_ref.get("id") or prompt_ref.get("name") or "default"
        return f"Prompt template for {prompt_id}"
    
    def read_memory(self, memory_type, query):
        """Record memory read and return mock data."""
        self.memory_reads.append({"type": memory_type, "query": query})
        return {"status": "ok", "items": [{"key": "memory_1", "content": "test"}]}
    
    def write_memory(self, memory_type, payload):
        """Record memory write and return confirmation."""
        self.memory_writes.append({"type": memory_type, "payload": payload})
        return {"status": "ok"}


class MockAgent:
    """Mock agent for testing plugin attach."""
    
    def __init__(self):
        self.agent_id = "test_agent"
        self.config = {}
        self.recorder = None
        self.registry = None


class TestToolContract:
    """Test ToolContract base interface."""
    
    def test_base_contract_not_implemented(self):
        """Base ToolContract raises NotImplementedError."""
        plugin = ToolContract()
        
        with pytest.raises(NotImplementedError):
            plugin.call_tool("calculator", {"op": "add"})
        
        with pytest.raises(NotImplementedError):
            plugin.list_tools()


class TestPromptContract:
    """Test PromptContract base interface."""
    
    def test_base_contract_not_implemented(self):
        """Base PromptContract raises NotImplementedError."""
        plugin = PromptContract()
        
        with pytest.raises(NotImplementedError):
            plugin.fetch_prompt({"id": "greeting"})


class TestMemoryContract:
    """Test MemoryContract base interface."""
    
    def test_base_contract_not_implemented(self):
        """Base MemoryContract raises NotImplementedError."""
        plugin = MemoryContract()
        
        with pytest.raises(NotImplementedError):
            plugin.read_memory("episodic", {"limit": 10})
        
        with pytest.raises(NotImplementedError):
            plugin.write_memory("episodic", {"key": "test", "content": "data"})


class TestMCPPlugin:
    """Test unified MCP plugin implementation."""
    
    def test_mcp_plugin_initialization(self):
        """MCPPlugin wraps MCP client."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        
        assert plugin.client is mcp_client
        assert plugin.agent_id == "unknown"  # Default before attach_agent()
    
    def test_mcp_plugin_implements_all_interfaces(self):
        """MCPPlugin implements all 3 contract interfaces."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        
        assert isinstance(plugin, ToolContract)
        assert isinstance(plugin, PromptContract)
        assert isinstance(plugin, MemoryContract)
    
    def test_mcp_plugin_call_tool(self):
        """MCPPlugin implements tool execution."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        agent = MockAgent()
        plugin.attach_agent(agent)
        
        result = plugin.call_tool("calculator", {"op": "add", "x": 1, "y": 2})
        
        assert result["status"] == "success"
        assert result["tool"] == "calculator"
        assert len(mcp_client.tool_calls) == 1
        assert mcp_client.tool_calls[0]["agent_id"] == "test_agent"
        assert mcp_client.tool_calls[0]["tool_name"] == "calculator"
    
    def test_mcp_plugin_list_tools(self):
        """MCPPlugin implements tool listing."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        
        tools = plugin.list_tools()
        
        assert len(tools) == 2
        assert tools[0]["name"] == "calculator"
        assert tools[1]["name"] == "search"
    
    def test_mcp_plugin_fetch_prompt(self):
        """MCPPlugin implements prompt fetching."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        
        prompt = plugin.fetch_prompt({"id": "greeting"})
        
        assert "Prompt template for greeting" in prompt
        assert len(mcp_client.prompt_fetches) == 1
        assert mcp_client.prompt_fetches[0] == {"id": "greeting"}
    
    def test_mcp_plugin_read_memory(self):
        """MCPPlugin implements memory reading."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        
        result = plugin.read_memory("episodic", {"agent_id": "L2", "limit": 10})
        
        assert result["status"] == "ok"
        assert len(result["items"]) == 1
        assert len(mcp_client.memory_reads) == 1
        assert mcp_client.memory_reads[0]["type"] == "episodic"
    
    def test_mcp_plugin_write_memory(self):
        """MCPPlugin implements memory writing."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        
        result = plugin.write_memory("semantic", {"key": "fact_1", "content": "test"})
        
        assert result["status"] == "ok"
        assert len(mcp_client.memory_writes) == 1
        assert mcp_client.memory_writes[0]["type"] == "semantic"
    
    def test_mcp_plugin_unified_protocol(self):
        """MCPPlugin unifies all MCP capabilities in one plugin."""
        mcp_client = MockMCPClient()
        plugin = MCPPlugin(mcp_client)
        agent = MockAgent()
        plugin.attach_agent(agent)
        
        # One plugin, multiple capabilities
        plugin.call_tool("calculator", {"x": 1})
        plugin.fetch_prompt({"id": "greeting"})
        plugin.read_memory("episodic", {"limit": 10})
        plugin.write_memory("semantic", {"key": "test", "content": "data"})
        
        # All capabilities tracked via same MCP client
        assert len(mcp_client.tool_calls) == 1
        assert len(mcp_client.prompt_fetches) == 1
        assert len(mcp_client.memory_reads) == 1
        assert len(mcp_client.memory_writes) == 1


class TestMCPPluginArchitecture:
    """Validate MCP plugin architecture principles."""
    
    def test_single_plugin_multiple_interfaces(self):
        """MCP plugin can be used as any of the 3 contract interfaces."""
        mcp_client = MockMCPClient()
        mcp_plugin = MCPPlugin(mcp_client)
        
        # Can be assigned to any interface variable
        tool_provider: ToolContract = mcp_plugin
        prompt_provider: PromptContract = mcp_plugin
        memory_provider: MemoryContract = mcp_plugin
        
        # All work correctly
        tool_provider.call_tool("calculator", {"x": 1})
        prompt_provider.fetch_prompt({"id": "greeting"})
        memory_provider.read_memory("episodic", {"limit": 10})
        
        assert len(mcp_client.tool_calls) == 1
        assert len(mcp_client.prompt_fetches) == 1
        assert len(mcp_client.memory_reads) == 1
    
    def test_mcp_is_unified_protocol(self):
        """MCP plugin represents the MCP protocol as a unified concept."""
        # Before: 3 separate classes (MCPToolProvider, MCPPromptProvider, MCPMemoryProvider)
        # After: 1 unified class (MCPPlugin) representing the MCP protocol
        # This better reflects reality: MCP is ONE protocol serving multiple capabilities
        
        mcp_client = MockMCPClient()
        mcp_plugin = MCPPlugin(mcp_client)
        
        # MCP protocol provides tools, prompts, and memory
        assert hasattr(mcp_plugin, 'call_tool')
        assert hasattr(mcp_plugin, 'list_tools')
        assert hasattr(mcp_plugin, 'fetch_prompt')
        assert hasattr(mcp_plugin, 'read_memory')
        assert hasattr(mcp_plugin, 'write_memory')
    
    def test_swappable_implementations(self):
        """Different MCP clients can be swapped via MCPPlugin."""
        mcp_client1 = MockMCPClient()
        mcp_client2 = MockMCPClient()
        
        plugin1 = MCPPlugin(mcp_client1)
        plugin2 = MCPPlugin(mcp_client2)
        
        agent = MockAgent()
        plugin1.attach_agent(agent)
        plugin2.attach_agent(agent)
        
        # Both work independently
        plugin1.call_tool("calculator", {"x": 1})
        plugin2.call_tool("search", {"q": "test"})
        
        assert len(mcp_client1.tool_calls) == 1
        assert len(mcp_client2.tool_calls) == 1
        assert mcp_client1.tool_calls[0]["tool_name"] == "calculator"
        assert mcp_client2.tool_calls[0]["tool_name"] == "search"

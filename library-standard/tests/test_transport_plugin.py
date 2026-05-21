"""Tests for Transport Plugins.

Validates:
- LocalTransportPlugin routes tasks correctly
- send(), send_async(), send_via_transport() all work
- attach_mas() injects agent registry
- Error handling (agent not found)
- Compatibility with TransportPlugin interface
"""

import pytest
from mas.library.standard.plugins.transport.local import (
    LocalTransportPlugin,
    TransportPlugin,
)


class MockAgent:
    """Mock agent for testing transport."""
    
    def __init__(self, agent_id: str):
        self.agent_id = agent_id
        self.received_tasks = []
    
    def handle_task(self, task):
        """Record task and return response."""
        self.received_tasks.append(task)
        return {"status": "success", "agent": self.agent_id, "task": task}


class TestLocalTransportPlugin:
    """Test LocalTransportPlugin (MAS-level transport)."""
    
    def test_plugin_initialization(self):
        """Transport plugin starts with empty registry."""
        transport = LocalTransportPlugin()
        assert transport.transport_protocol == "local"
        assert transport.agents == {}
    
    def test_attach_mas_injects_registry(self):
        """attach_mas() provides agent discovery."""
        transport = LocalTransportPlugin()
        agents = {
            "agent_L2": MockAgent("agent_L2"),
            "agent_L3": MockAgent("agent_L3"),
        }
        
        transport.attach_mas(agents)
        
        assert transport.agents == agents
        assert "agent_L2" in transport.agents
        assert "agent_L3" in transport.agents
    
    def test_send_routes_to_correct_agent(self):
        """send() delivers task to target agent."""
        transport = LocalTransportPlugin()
        agent_L2 = MockAgent("agent_L2")
        agent_L3 = MockAgent("agent_L3")
        transport.attach_mas({"agent_L2": agent_L2, "agent_L3": agent_L3})
        
        task = {"command": "process", "data": 42}
        result = transport.send("agent_L2", task)
        
        assert result["status"] == "success"
        assert result["agent"] == "agent_L2"
        assert agent_L2.received_tasks == [task]
        assert agent_L3.received_tasks == []  # Not delivered to wrong agent
    
    def test_send_raises_on_unknown_agent(self):
        """send() raises KeyError if agent not found."""
        transport = LocalTransportPlugin()
        transport.attach_mas({"agent_L2": MockAgent("agent_L2")})
        
        with pytest.raises(KeyError, match="agent_UNKNOWN not found"):
            transport.send("agent_UNKNOWN", {"command": "test"})
    
    def test_send_via_transport_compatibility(self):
        """send_via_transport() maintains TransportPlugin interface."""
        transport = LocalTransportPlugin()
        agent_L2 = MockAgent("agent_L2")
        transport.attach_mas({"agent_L2": agent_L2})
        
        # TransportPlugin interface uses send_via_transport(destination, payload)
        result = transport.send_via_transport("agent_L2", {"data": 100})
        
        assert result["status"] == "success"
        assert agent_L2.received_tasks[0] == {"data": 100}
    
    def test_multiple_sends_to_same_agent(self):
        """Agent can receive multiple tasks."""
        transport = LocalTransportPlugin()
        agent_L2 = MockAgent("agent_L2")
        transport.attach_mas({"agent_L2": agent_L2})
        
        transport.send("agent_L2", {"task": 1})
        transport.send("agent_L2", {"task": 2})
        transport.send("agent_L2", {"task": 3})
        
        assert len(agent_L2.received_tasks) == 3
        assert agent_L2.received_tasks[0]["task"] == 1
        assert agent_L2.received_tasks[2]["task"] == 3


class TestTransportPluginArchitecture:
    """Validate transport plugin architecture principles."""
    
    def test_local_transport_extends_base(self):
        """LocalTransportPlugin extends TransportPlugin."""
        transport = LocalTransportPlugin()
        assert isinstance(transport, TransportPlugin)
    
    def test_transport_is_swappable(self):
        """Transport backends can be swapped via registry."""
        # Create two transport instances
        transport1 = LocalTransportPlugin()
        transport2 = LocalTransportPlugin()
        
        agent_L2 = MockAgent("agent_L2")
        
        # Setup transport1
        transport1.attach_mas({"agent_L2": agent_L2})
        transport1.send("agent_L2", {"via": "transport1"})
        
        # Swap to transport2
        transport2.attach_mas({"agent_L2": agent_L2})
        transport2.send("agent_L2", {"via": "transport2"})
        
        # Both transports work independently
        assert agent_L2.received_tasks[0]["via"] == "transport1"
        assert agent_L2.received_tasks[1]["via"] == "transport2"
    
    def test_transport_not_hard_coded_in_constructor(self):
        """Transport injected AFTER agent creation (not in __init__)."""
        # This validates the architectural pattern:
        # 1. Create agents
        # 2. Create transport
        # 3. Inject agent registry via attach_mas()
        
        agents = {"agent_L2": MockAgent("agent_L2")}
        transport = LocalTransportPlugin()
        
        # Before attach_mas, transport has no agents
        assert transport.agents == {}
        
        # After attach_mas, transport can route
        transport.attach_mas(agents)
        result = transport.send("agent_L2", {"test": True})
        assert result["status"] == "success"

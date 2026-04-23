"""Tests for A2AMessageAdapter - MessageContract bridge to SLIM protocol."""

import pytest
import asyncio
from mas.runtime.plugins.a2a_plugin import LocalA2APlugin, MessageType, MessagePriority
from mas.runtime.plugins.a2a_message_adapter import A2AMessageAdapter


class TestA2AMessageAdapter:
    """Test suite for A2AMessageAdapter."""
    
    @pytest.mark.asyncio
    async def test_adapter_wraps_a2a_plugin(self):
        """Test that adapter correctly wraps A2APlugin."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_L1")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        assert adapter.a2a is a2a_plugin
        assert adapter.agent_id == "agent_L1"
        assert adapter.default_priority == MessagePriority.NORMAL
    
    @pytest.mark.asyncio
    async def test_send_message_task_intent(self):
        """Test sending message with 'task' intent maps to REQUEST."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        # Mock the a2a.send_message to capture arguments
        sent_messages = []
        
        async def mock_send_message(recipient, content, msg_type, priority):
            sent_messages.append({
                "recipient": recipient,
                "content": content,
                "msg_type": msg_type,
                "priority": priority
            })
            return None  # No response
        
        adapter.a2a.send_message = mock_send_message
        
        # Send via MessageContract interface
        response = await adapter.send_message(
            target_agent_id="agent_receiver",
            message={
                "intent_type": "task",
                "payload": {"action": "process", "data": 123}
            },
            correlation_id="trace-abc"
        )
        
        # Verify SLIM protocol was called correctly
        assert len(sent_messages) == 1
        slim_call = sent_messages[0]
        assert slim_call["recipient"] == "agent_receiver"
        assert slim_call["msg_type"] == MessageType.REQUEST
        assert slim_call["priority"] == MessagePriority.NORMAL
        assert slim_call["content"]["action"] == "process"
        assert slim_call["content"]["data"] == 123
        assert slim_call["content"]["_correlation_id"] == "trace-abc"
        assert slim_call["content"]["_schema_version"] == "v1.0"
        
        # Verify response format
        assert response["status"] == "success"
        assert response["correlation_id"] == "trace-abc"
        assert response["result"] is None
    
    @pytest.mark.asyncio
    async def test_send_message_query_intent(self):
        """Test sending message with 'query' intent maps to QUERY."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        sent_messages = []
        
        async def mock_send_message(recipient, content, msg_type, priority):
            sent_messages.append({"msg_type": msg_type})
            return None
        
        adapter.a2a.send_message = mock_send_message
        
        await adapter.send_message(
            target_agent_id="agent_receiver",
            message={"intent_type": "query", "payload": {"question": "status?"}}
        )
        
        assert sent_messages[0]["msg_type"] == MessageType.QUERY
    
    @pytest.mark.asyncio
    async def test_send_message_auto_generates_correlation_id(self):
        """Test that correlation_id is auto-generated if not provided."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        sent_messages = []
        
        async def mock_send_message(recipient, content, msg_type, priority):
            sent_messages.append({"content": content})
            return None
        
        adapter.a2a.send_message = mock_send_message
        
        response = await adapter.send_message(
            target_agent_id="agent_receiver",
            message={"intent_type": "task", "payload": {"action": "test"}}
            # No correlation_id provided
        )
        
        # Verify correlation_id was generated
        assert "correlation_id" in response
        assert response["correlation_id"] is not None
        assert len(response["correlation_id"]) > 0
        
        # Verify it was added to content metadata
        assert sent_messages[0]["content"]["_correlation_id"] == response["correlation_id"]
    
    @pytest.mark.asyncio
    async def test_send_message_validates_structure(self):
        """Test that adapter validates message structure."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        # Missing intent_type
        response = await adapter.send_message(
            target_agent_id="agent_receiver",
            message={"payload": {"data": 123}}
        )
        assert response["status"] == "error"
        assert "intent_type" in response["error"]
        
        # Missing payload
        response = await adapter.send_message(
            target_agent_id="agent_receiver",
            message={"intent_type": "task"}
        )
        assert response["status"] == "error"
        assert "payload" in response["error"]
    
    @pytest.mark.asyncio
    async def test_intent_to_msgtype_mapping(self):
        """Test all intent_type to MessageType mappings."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        assert adapter._intent_to_msgtype("task") == MessageType.REQUEST
        assert adapter._intent_to_msgtype("query") == MessageType.QUERY
        assert adapter._intent_to_msgtype("response") == MessageType.RESPONSE
        assert adapter._intent_to_msgtype("error") == MessageType.RESPONSE
        assert adapter._intent_to_msgtype("inform") == MessageType.INFORM
        assert adapter._intent_to_msgtype("unknown") == MessageType.INFORM  # Default
    
    @pytest.mark.asyncio
    async def test_custom_priority(self):
        """Test adapter with custom default priority."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin, default_priority=MessagePriority.HIGH)
        
        sent_messages = []
        
        async def mock_send_message(recipient, content, msg_type, priority):
            sent_messages.append({"priority": priority})
            return None
        
        adapter.a2a.send_message = mock_send_message
        
        await adapter.send_message(
            target_agent_id="agent_receiver",
            message={"intent_type": "task", "payload": {"urgent": True}}
        )
        
        assert sent_messages[0]["priority"] == MessagePriority.HIGH
    
    @pytest.mark.asyncio
    async def test_send_message_error_handling(self):
        """Test that adapter handles SLIM errors gracefully."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        async def mock_send_message_raises(recipient, content, msg_type, priority):
            raise RuntimeError("Network failure")
        
        adapter.a2a.send_message = mock_send_message_raises
        
        response = await adapter.send_message(
            target_agent_id="agent_receiver",
            message={"intent_type": "task", "payload": {"action": "test"}},
            correlation_id="trace-error"
        )
        
        assert response["status"] == "error"
        assert response["correlation_id"] == "trace-error"
        assert "Network failure" in response["error"]
    
    @pytest.mark.asyncio
    async def test_adapter_delegates_lifecycle_methods(self):
        """Test that adapter delegates start/stop/status to wrapped plugin."""
        a2a_plugin = LocalA2APlugin(agent_id="agent_sender")
        adapter = A2AMessageAdapter(a2a_plugin)
        
        # Mock lifecycle methods
        lifecycle_calls = []
        a2a_plugin.start = lambda: lifecycle_calls.append("start")
        a2a_plugin.stop = lambda: lifecycle_calls.append("stop")
        a2a_plugin.status = lambda: {"calls": lifecycle_calls}
        
        adapter.start()
        adapter.stop()
        status = adapter.status()
        
        assert lifecycle_calls == ["start", "stop"]
        assert status["calls"] == ["start", "stop"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

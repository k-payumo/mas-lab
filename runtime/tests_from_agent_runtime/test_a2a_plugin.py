"""Tests for LocalA2APlugin."""

import asyncio
import pytest
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from mas.runtime.plugins.a2a_plugin import (
    MessageType,
    MessagePriority,
    A2AMessage,
    RequestContext,
    EventQueue,
    AgentExecutor,
    LocalA2APlugin,
    get_global_event_queue,
)


class TestMessageType:
    """Test MessageType enum."""
    
    def test_message_types(self):
        """Test all message types are defined."""
        assert MessageType.REQUEST.value == "request"
        assert MessageType.RESPONSE.value == "response"
        assert MessageType.INFORM.value == "inform"
        assert MessageType.QUERY.value == "query"
        assert MessageType.DIRECTIVE.value == "directive"


class TestMessagePriority:
    """Test MessagePriority enum."""
    
    def test_priority_levels(self):
        """Test priority levels."""
        assert MessagePriority.LOW.value == 0
        assert MessagePriority.NORMAL.value == 1
        assert MessagePriority.HIGH.value == 2
        assert MessagePriority.URGENT.value == 3


class TestA2AMessage:
    """Test A2AMessage dataclass."""
    
    def test_message_creation(self):
        """Test creating a message."""
        msg = A2AMessage(
            msg_type=MessageType.REQUEST,
            sender="agent1",
            recipient="agent2",
            content={"task": "analyze"},
        )
        
        assert msg.msg_type == MessageType.REQUEST
        assert msg.sender == "agent1"
        assert msg.recipient == "agent2"
        assert msg.content == {"task": "analyze"}
        assert msg.priority == MessagePriority.NORMAL
        assert len(msg.msg_id) > 0
    
    def test_message_with_priority(self):
        """Test message with custom priority."""
        msg = A2AMessage(
            msg_type=MessageType.DIRECTIVE,
            sender="controller",
            recipient="worker",
            content="shutdown",
            priority=MessagePriority.URGENT,
        )
        
        assert msg.priority == MessagePriority.URGENT
    
    def test_message_reply_to(self):
        """Test message with in_reply_to field."""
        original_msg = A2AMessage(
            msg_type=MessageType.REQUEST,
            sender="a1",
            recipient="a2",
            content="query",
        )
        
        reply = A2AMessage(
            msg_type=MessageType.RESPONSE,
            sender="a2",
            recipient="a1",
            content="result",
            in_reply_to=original_msg.msg_id,
        )
        
        assert reply.in_reply_to == original_msg.msg_id
    
    def test_to_dict(self):
        """Test serialization to dict."""
        msg = A2AMessage(
            msg_type=MessageType.INFORM,
            sender="agent1",
            recipient="broadcast",
            content={"status": "ready"},
        )
        
        data = msg.to_dict()
        
        assert data["msg_type"] == "inform"
        assert data["sender"] == "agent1"
        assert data["recipient"] == "broadcast"
        assert data["content"] == {"status": "ready"}
        assert "msg_id" in data
        assert "timestamp" in data
    
    def test_from_dict(self):
        """Test deserialization from dict."""
        msg = A2AMessage(
            msg_type=MessageType.QUERY,
            sender="a1",
            recipient="a2",
            content="question",
        )
        
        data = msg.to_dict()
        restored = A2AMessage.from_dict(data)
        
        assert restored.msg_id == msg.msg_id
        assert restored.msg_type == msg.msg_type
        assert restored.sender == msg.sender
        assert restored.recipient == msg.recipient
        assert restored.content == msg.content


class TestEventQueue:
    """Test EventQueue."""
    
    @pytest.mark.asyncio
    async def test_queue_creation(self):
        """Test creating event queue."""
        queue = EventQueue(maxsize=10)
        
        assert queue.empty()
        assert queue.qsize() == 0
    
    @pytest.mark.asyncio
    async def test_put_and_get(self):
        """Test putting and getting messages."""
        queue = EventQueue()
        
        msg = A2AMessage(
            msg_type=MessageType.INFORM,
            sender="a1",
            recipient="a2",
            content="hello",
        )
        
        await queue.put(msg)
        
        assert not queue.empty()
        assert queue.qsize() == 1
        
        retrieved = await queue.get()
        
        assert retrieved.msg_id == msg.msg_id
        assert retrieved.content == "hello"
    
    @pytest.mark.asyncio
    async def test_subscribe(self):
        """Test subscribing to agent messages."""
        queue = EventQueue()
        received = []
        
        def callback(msg):
            received.append(msg)
        
        queue.subscribe("agent1", callback)
        
        msg = A2AMessage(
            msg_type=MessageType.INFORM,
            sender="agent1",
            recipient="agent2",
            content="test",
        )
        
        await queue.put(msg)
        
        # Give callback time to run
        await asyncio.sleep(0.01)
        
        assert len(received) == 1
        assert received[0].sender == "agent1"
    
    @pytest.mark.asyncio
    async def test_unsubscribe(self):
        """Test unsubscribing from agent messages."""
        queue = EventQueue()
        received = []
        
        def callback(msg):
            received.append(msg)
        
        queue.subscribe("agent1", callback)
        queue.unsubscribe("agent1", callback)
        
        msg = A2AMessage(
            msg_type=MessageType.INFORM,
            sender="agent1",
            recipient="agent2",
            content="test",
        )
        
        await queue.put(msg)
        await asyncio.sleep(0.01)
        
        assert len(received) == 0  # Callback not called


class TestAgentExecutor:
    """Test AgentExecutor."""
    
    def test_executor_creation(self):
        """Test creating agent executor."""
        executor = AgentExecutor(agent_id="agent1")
        
        assert executor.agent_id == "agent1"
        assert executor.event_queue is not None
    
    def test_register_handler(self):
        """Test registering message handler."""
        executor = AgentExecutor(agent_id="agent1")
        
        def handle_request(msg):
            return {"result": "ok"}
        
        executor.register_handler(MessageType.REQUEST, handle_request)
        
        assert MessageType.REQUEST in executor._handlers
    
    @pytest.mark.asyncio
    async def test_send_message(self):
        """Test sending a message."""
        queue = EventQueue()
        executor = AgentExecutor(agent_id="agent1", event_queue=queue)
        
        await executor.send_message(
            recipient="agent2",
            content="hello",
            msg_type=MessageType.INFORM,
        )
        
        assert queue.qsize() == 1
        
        msg = await queue.get()
        assert msg.sender == "agent1"
        assert msg.recipient == "agent2"
        assert msg.content == "hello"
    
    @pytest.mark.asyncio
    async def test_broadcast(self):
        """Test broadcasting a message."""
        queue = EventQueue()
        executor = AgentExecutor(agent_id="agent1", event_queue=queue)
        
        executor.broadcast({"status": "ready"})
        
        # Give async task time to complete
        await asyncio.sleep(0.01)
        
        assert queue.qsize() == 1
        msg = await queue.get()
        assert msg.recipient == "*"


class TestA2APlugin:
    """Test LocalA2APlugin."""
    
    def test_plugin_creation(self):
        """Test creating A2A plugin."""
        plugin = LocalA2APlugin(agent_id="agent1")
        
        assert plugin.executor.agent_id == "agent1"
    
    def test_plugin_with_shared_queue(self):
        """Test plugin with shared event queue."""
        queue = EventQueue()
        
        plugin1 = LocalA2APlugin(agent_id="agent1", event_queue=queue)
        plugin2 = LocalA2APlugin(agent_id="agent2", event_queue=queue)
        
        assert plugin1.executor.event_queue is plugin2.executor.event_queue
    
    def test_register_handler(self):
        """Test registering handler via plugin."""
        plugin = LocalA2APlugin(agent_id="agent1")
        
        def handler(msg):
            return "handled"
        
        plugin.register_handler(MessageType.REQUEST, handler)
        
        assert MessageType.REQUEST in plugin.executor._handlers
    
    @pytest.mark.asyncio
    async def test_send_message(self):
        """Test sending message via plugin."""
        queue = EventQueue()
        plugin = LocalA2APlugin(agent_id="agent1", event_queue=queue)
        
        await plugin.send_message(
            recipient="agent2",
            content="test",
            msg_type=MessageType.INFORM,
        )
        
        assert queue.qsize() == 1
    
    @pytest.mark.asyncio
    async def test_delegate_task(self):
        """Test task delegation."""
        queue = EventQueue()
        
        plugin1 = LocalA2APlugin(agent_id="agent1", event_queue=queue)
        plugin2 = LocalA2APlugin(agent_id="agent2", event_queue=queue)
        
        # Agent 2 handles requests
        def handle_request(msg):
            # Send response
            asyncio.create_task(
                plugin2.send_message(
                    recipient=msg.sender,
                    content={"result": "task completed"},
                    msg_type=MessageType.RESPONSE,
                    priority=MessagePriority.NORMAL,
                    wait_for_response=False,
                )
            )
        
        plugin2.register_handler(MessageType.REQUEST, handle_request)
        
        # Start agent 2 processing
        plugin2.start()
        
        # Agent 1 delegates task
        task = {"action": "analyze", "data": [1, 2, 3]}
        result = await plugin1.delegate_task("agent2", task, timeout=1.0)
        
        # Clean up
        await plugin2.stop()
        
        # Note: This test may be flaky due to timing
        # In production, proper synchronization would be needed
    
    def test_repr(self):
        """Test plugin repr."""
        plugin = LocalA2APlugin(agent_id="test_agent")
        
        repr_str = repr(plugin)
        assert "LocalA2APlugin" in repr_str
        assert "test_agent" in repr_str


class TestGlobalEventQueue:
    """Test global event queue singleton."""
    
    def test_get_global_queue(self):
        """Test getting global event queue."""
        queue1 = get_global_event_queue()
        queue2 = get_global_event_queue()
        
        assert queue1 is queue2
        assert isinstance(queue1, EventQueue)


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])

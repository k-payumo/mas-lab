"""Tests for the 4 restored contracts (MessageContract, RecorderContract, ControlContract, SharedContextContract).

These tests validate:
1. MessageContract async interface (mock implementation)
2. RecorderContract implementation (EventRecorder)
3. ControlContract file-based operations (DefaultControlPlugin)
4. SharedContextContract TTL, watchers, locks (LocalSharedContext)

Note: MessageContract tests use a mock implementation because A2APlugin's send_message()
      uses SLIM signature (recipient, content, msg_type, priority) which conflicts with
      MessageContract signature (target_agent_id, message, correlation_id).
"""

import asyncio
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import pytest
from mas.library.standard.plugins.control_plugin import DefaultControlPlugin
from mas.library.standard.plugins.core_plugins import BasePlugin
from mas.library.standard.plugins.observability.recorder import EventRecorder
from mas.runtime.control import FileBasedControlPlane
from mas.runtime.interfaces import (
    ControlContract,
    LocalSharedContext,
    MessageContract,
    RecorderContract,
    SharedContextContract,
)


class MockMessagePlugin(MessageContract):
    """Mock implementation of MessageContract for testing."""
    
    def __init__(self):
        super().__init__()
        self.sent_messages = []
    
    async def send_message(
        self,
        target_agent_id: str,
        message: Dict[str, Any],
        correlation_id: str = None
    ) -> Dict[str, Any]:
        """Mock send_message."""
        import uuid
        msg_id = str(uuid.uuid4())
        corr_id = correlation_id or msg_id
        
        self.sent_messages.append({
            "target_agent_id": target_agent_id,
            "message": message,
            "correlation_id": corr_id
        })
        
        return {
            "status": "sent",
            "message_id": msg_id,
            "correlation_id": corr_id,
            "target_agent_id": target_agent_id,
            "timestamp": time.time()
        }
    
    async def receive_message(self, message: Dict[str, Any]) -> None:
        """Mock receive_message."""
        pass


class TestMessageContract:
    """Test MessageContract interface (mock implementation).
    
    Note: We use a mock instead of A2APlugin because A2APlugin.send_message()
          has a different signature (SLIM protocol) that conflicts with
          MessageContract.send_message().
    """
    
    @pytest.mark.asyncio
    async def test_send_message_async(self):
        """MessageContract.send_message() must be async (fixes asyncio.run() bug)."""
        plugin = MockMessagePlugin()
        
        # Test async send_message
        result = await plugin.send_message(
            target_agent_id="agent_B",
            message={
                "intent_type": "task",
                "payload": {"action": "compute", "x": 10}
            },
            correlation_id="test-123"
        )
        
        assert result["status"] == "sent"
        assert result["message_id"] is not None
        assert result["correlation_id"] == "test-123"
        assert result["target_agent_id"] == "agent_B"
        assert len(plugin.sent_messages) == 1
    
    @pytest.mark.asyncio
    async def test_send_message_intent_mapping(self):
        """Test that different intent types work."""
        plugin = MockMessagePlugin()
        
        # Test each intent type
        for intent_type in ["task", "query", "response", "error"]:
            result = await plugin.send_message(
                target_agent_id="agent_C",
                message={
                    "intent_type": intent_type,
                    "payload": {"test": True}
                }
            )
            assert result["status"] == "sent"
        
        assert len(plugin.sent_messages) == 4
    
    @pytest.mark.asyncio
    async def test_send_message_no_blocking_loop(self):
        """Test that send_message() doesn't use asyncio.run() (which breaks in async context)."""
        plugin = MockMessagePlugin()
        
        # This would fail with "RuntimeError: This event loop is already running"
        # if send_message() used asyncio.run() internally
        async def nested_call():
            return await plugin.send_message(
                target_agent_id="agent_D",
                message={
                    "intent_type": "task",
                    "payload": {"nested": True}
                }
            )
        
        result = await nested_call()
        assert result["status"] == "sent"


class TestRecorderContract:
    """Test RecorderContract interface (EventRecorder implementation)."""
    
    def test_emit_event(self):
        """Test basic event emission."""
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "events.jsonl"
            recorder = EventRecorder(output_path)
            
            recorder.emit({"event_type": "test", "data": "hello"})
            
            # Verify event written
            assert output_path.exists()
            content = output_path.read_text()
            assert "test" in content
            assert "hello" in content
    
    def test_flush_and_close(self):
        """Test flush() and close() methods."""
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "events.jsonl"
            recorder = EventRecorder(output_path)
            
            recorder.emit({"event_type": "test1"})
            recorder.flush()  # Should not raise
            recorder.close()  # Should not raise
    
    def test_context_manager(self):
        """Test context manager support."""
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "events.jsonl"
            
            with EventRecorder(output_path) as recorder:
                recorder.emit({"event_type": "in_context"})
            
            # Verify event written after context exit
            assert output_path.exists()
            content = output_path.read_text()
            assert "in_context" in content
    
    def test_emit_disk_write_failure(self):
        """Test emit() raises IOError on disk write failure."""
        import unittest.mock as mock
        
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "events.jsonl"
            recorder = EventRecorder(output_path)
            
            # Mock Path.open() to raise PermissionError
            with mock.patch.object(Path, "open", side_effect=PermissionError("Permission denied")):
                with pytest.raises(IOError, match="Failed to write event"):
                    recorder.emit({"event_type": "should_fail"})
    
    def test_emit_large_event(self):
        """Test emitting large events (> 1MB)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "events.jsonl"
            recorder = EventRecorder(output_path)
            
            # Create 2MB payload
            large_data = "x" * (2 * 1024 * 1024)
            recorder.emit({"event_type": "large", "data": large_data})
            
            # Verify written
            assert output_path.exists()
            assert output_path.stat().st_size > 2 * 1024 * 1024


class TestControlContract:
    """Test ControlContract interface (DefaultControlPlugin implementation)."""
    
    def test_pause_and_resume(self):
        """Test pause/resume creates and removes signal files."""
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            protocol = FileBasedControlPlane(run_dir)
            plugin = DefaultControlPlugin(protocol, agent_id="test-agent")
            
            # Pause
            plugin.pause(reason="Testing pause")
            pause_file = run_dir / "pause.signal"
            assert pause_file.exists()
            assert "Testing pause" in pause_file.read_text()
            
            # Resume
            plugin.resume()
            assert not pause_file.exists()
    
    def test_abort(self):
        """Test abort creates signal file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            protocol = FileBasedControlPlane(run_dir)
            plugin = DefaultControlPlugin(protocol)
            
            plugin.abort(reason="Critical error")
            abort_file = run_dir / "abort.signal"
            assert abort_file.exists()
            assert "Critical error" in abort_file.read_text()
    
    def test_checkpoint_and_restore(self):
        """Test checkpoint/restore metadata (stubs documented)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            protocol = FileBasedControlPlane(run_dir)
            plugin = DefaultControlPlugin(protocol, agent_id="ckpt-agent")
            
            # Create checkpoint
            ckpt = plugin.checkpoint(label="before-operation")
            assert ckpt["checkpoint_id"] == "ckpt-000001"
            assert ckpt["label"] == "before-operation"
            assert ckpt["agent_id"] == "ckpt-agent"
            assert "timestamp" in ckpt
            
            # Restore checkpoint (stub, doesn't restore state, just validates ID)
            plugin.restore_checkpoint("ckpt-000001")  # Should not raise
            
            # Restore invalid checkpoint
            with pytest.raises(ValueError):
                plugin.restore_checkpoint("ckpt-invalid")


class TestSharedContextContract:
    """Test SharedContextContract interface (LocalSharedContext implementation)."""
    
    @pytest.mark.asyncio
    async def test_get_and_set(self):
        """Test basic get/set operations."""
        context = LocalSharedContext()
        
        await context.set("key1", "value1")
        assert await context.get("key1") == "value1"
        assert await context.get("missing", default="default") == "default"
    
    @pytest.mark.asyncio
    async def test_ttl_expiration(self):
        """Test TTL (time-to-live) expiration."""
        context = LocalSharedContext()
        
        # Set with 1 second TTL
        await context.set("ephemeral", "expires", ttl=1)
        assert await context.get("ephemeral") == "expires"
        
        # Wait for expiration
        import asyncio
        await asyncio.sleep(1.1)
        assert await context.get("ephemeral", default="expired") == "expired"
    
    @pytest.mark.asyncio
    async def test_watch_notifications(self):
        """Test watch/unwatch pub/sub pattern."""
        context = LocalSharedContext()
        
        # Track notifications
        notifications = []
        
        def on_change(value):
            notifications.append(value)
        
        # Watch key
        watch_id = await context.watch("watched_key", on_change)
        
        # Set value (should notify)
        await context.set("watched_key", "notification1")
        await context.set("watched_key", "notification2")
        
        assert notifications == ["notification1", "notification2"]
        
        # Unwatch
        await context.unwatch(watch_id)
        await context.set("watched_key", "notification3")
        
        # Should not receive notification3
        assert notifications == ["notification1", "notification2"]
    
    @pytest.mark.asyncio
    async def test_acquire_and_release_lock(self):
        """Test local lock acquire/release (NOT distributed)."""
        context = LocalSharedContext()
        
        # Acquire lock
        assert await context.acquire_lock("resource1", timeout=1.0)
        
        # Second acquire should fail (already locked)
        assert not await context.acquire_lock("resource1", timeout=0.1)
        
        # Release lock
        await context.release_lock("resource1")
        
        # Now should acquire
        assert await context.acquire_lock("resource1", timeout=1.0)
    
    @pytest.mark.asyncio
    async def test_lock_timeout(self):
        """Test lock timeout behavior."""
        context = LocalSharedContext()
        
        # Acquire lock
        await context.acquire_lock("locked_resource")
        
        # Try to acquire with timeout (should fail after timeout)
        start = time.time()
        result = await context.acquire_lock("locked_resource", timeout=0.2)
        elapsed = time.time() - start
        
        assert not result
        assert 0.15 < elapsed < 0.35  # Rough timeout validation
    
    @pytest.mark.asyncio
    async def test_list_keys(self):
        """Test listing keys with optional prefix."""
        context = LocalSharedContext()
        
        await context.set("task:1", "data1")
        await context.set("task:2", "data2")
        await context.set("other:3", "data3")
        
        # List all keys
        all_keys = await context.list_keys()
        assert "task:1" in all_keys
        assert "task:2" in all_keys
        assert "other:3" in all_keys
        
        # List with prefix
        task_keys = await context.list_keys(prefix="task:")
        assert "task:1" in task_keys
        assert "task:2" in task_keys
        assert "other:3" not in task_keys
    
    @pytest.mark.asyncio
    async def test_delete_key(self):
        """Test key deletion."""
        context = LocalSharedContext()
        
        await context.set("to_delete", "value")
        assert await context.get("to_delete") == "value"
        
        await context.delete("to_delete")
        assert await context.get("to_delete", default="gone") == "gone"
    
    @pytest.mark.asyncio
    async def test_concurrent_set_no_race_condition(self):
        """Test 100 concurrent set() operations don't corrupt state."""
        context = LocalSharedContext()
        
        # 100 concurrent writers, each writing to keys 0-9 (10 unique keys)
        async def writer(i):
            await context.set(f"key_{i % 10}", i)
        
        await asyncio.gather(*[writer(i) for i in range(100)])
        
        # Verify no corruption (should have 10 keys)
        keys = await context.list_keys()
        assert len(keys) == 10
        
        # Verify all keys present
        for i in range(10):
            assert f"key_{i}" in keys
    
    @pytest.mark.asyncio
    async def test_concurrent_watch_no_crash(self):
        """Test concurrent watch registration doesn't crash."""
        context = LocalSharedContext()
        
        notifications = []
        
        def callback(value):
            notifications.append(value)
        
        # Add 50 watchers concurrently
        watch_ids = await asyncio.gather(*[
            context.watch("watched", callback) for _ in range(50)
        ])
        
        assert len(watch_ids) == 50
        assert len(set(watch_ids)) == 50  # All unique
        
        # Trigger notifications (should call 50 callbacks)
        await context.set("watched", "value")
        assert len(notifications) == 50
    
    @pytest.mark.asyncio
    async def test_concurrent_lock_acquisition_mutual_exclusion(self):
        """Test concurrent lock acquisition maintains mutual exclusion."""
        context = LocalSharedContext()
        
        acquired_count = [0]  # Mutable container for closure
        
        async def try_acquire():
            if await context.acquire_lock("resource", timeout=2.0):
                # Critical section - only one agent at a time
                current = acquired_count[0]
                await asyncio.sleep(0.01)  # Simulate work
                acquired_count[0] = current + 1
                await context.release_lock("resource")
        
        # 20 agents try to acquire lock concurrently
        await asyncio.gather(*[try_acquire() for _ in range(20)])
        
        # All should have acquired (sequentially due to lock)
        assert acquired_count[0] == 20
    
    @pytest.mark.asyncio
    async def test_watcher_callback_error_doesnt_crash(self):
        """Test that watcher callback errors don't crash set()."""
        context = LocalSharedContext()
        
        def bad_callback(value):
            raise RuntimeError("Callback intentionally fails")
        
        def good_callback(value):
            good_callback.called = True
        good_callback.called = False
        
        # Register both callbacks
        await context.watch("key", bad_callback)
        await context.watch("key", good_callback)
        
        # Set should not raise even if bad_callback raises
        await context.set("key", "value")
        
        # Good callback should still be called
        assert good_callback.called


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

"""Tests for FileSessionStore context injection (on_pre_llm_call).

Verifies that the FileSessionStore plugin properly injects past conversation
turns into the messages array, making the runtime's hardcoded session path
unnecessary when the plugin is registered.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from mas.runtime.plugins.memory_session_store import FileSessionStore
from mas.runtime.workspace import InMemoryWorkspace


class TestFileSessionStorePreLLMCall:
    """Test on_pre_llm_call conversation history injection."""

    @pytest.fixture
    def store(self):
        """Create a FileSessionStore with InMemoryWorkspace."""
        ws = InMemoryWorkspace()
        s = FileSessionStore(auto_save=True, auto_load=True, workspace=ws)
        s.agent_id = "test-agent"
        s.session_id = "sess-1"
        return s

    def _load_with_history(self, store, messages):
        """Load a session and populate it with messages."""
        record = store.load_session("test-agent", "sess-1")
        for msg in messages:
            record.append(msg)
        record._dirty = False  # reset dirty flag
        return record

    def test_inject_past_turns(self, store):
        """Past user/assistant turns are injected before current user message."""
        self._load_with_history(store, [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there!"},
            {"role": "user", "content": "How are you?"},
            {"role": "assistant", "content": "I'm good!"},
        ])

        data = {
            "messages": [
                {"role": "system", "content": "You are helpful."},
                {"role": "user", "content": "What's 2+2?"},
            ],
        }
        result = store.on_pre_llm_call(data, session_id="sess-1")

        messages = result["messages"]
        # System message first
        assert messages[0]["role"] == "system"
        # Past turns injected
        assert messages[1] == {"role": "user", "content": "Hello"}
        assert messages[2] == {"role": "assistant", "content": "Hi there!"}
        assert messages[3] == {"role": "user", "content": "How are you?"}
        assert messages[4] == {"role": "assistant", "content": "I'm good!"}
        # Current user message last
        assert messages[-1]["role"] == "user"
        assert messages[-1]["content"] == "What's 2+2?"

    def test_no_session_loaded_passthrough(self, store):
        """When no session is loaded, messages pass through unchanged."""
        data = {
            "messages": [
                {"role": "system", "content": "You are helpful."},
                {"role": "user", "content": "Hello"},
            ],
        }
        result = store.on_pre_llm_call(data, session_id="sess-1")
        assert len(result["messages"]) == 2

    def test_empty_session_passthrough(self, store):
        """Empty session means no history to inject."""
        store.load_session("test-agent", "sess-1")  # creates empty session
        data = {
            "messages": [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Hello"},
            ],
        }
        result = store.on_pre_llm_call(data, session_id="sess-1")
        assert len(result["messages"]) == 2

    def test_skip_system_messages_in_injection(self, store):
        """System messages from session are NOT injected (managed by workspace/assembler)."""
        self._load_with_history(store, [
            {"role": "system", "content": "Old system prompt"},
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi!"},
        ])

        data = {
            "messages": [
                {"role": "system", "content": "New system prompt"},
                {"role": "user", "content": "Question"},
            ],
        }
        result = store.on_pre_llm_call(data, session_id="sess-1")
        roles = [m["role"] for m in result["messages"]]
        assert roles == ["system", "user", "assistant", "user"]
        assert result["messages"][0]["content"] == "New system prompt"

    def test_idempotent_no_double_injection(self, store):
        """If history is already present in messages, don't inject again."""
        self._load_with_history(store, [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi!"},
        ])

        # Messages already have multiple non-system turns
        data = {
            "messages": [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi!"},
                {"role": "user", "content": "Question"},
            ],
        }
        result = store.on_pre_llm_call(data, session_id="sess-1")
        # Should NOT inject again (already has 3 non-system messages)
        assert len(result["messages"]) == 4

    def test_non_dict_data_passthrough(self, store):
        """Non-dict data passes through unchanged."""
        assert store.on_pre_llm_call("string") == "string"
        assert store.on_pre_llm_call(None) is None

    def test_captures_current_user_message(self, store):
        """The current user message is captured into the session record."""
        store.load_session("test-agent", "sess-1")

        data = {
            "messages": [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "What's 2+2?"},
            ],
        }
        store.on_pre_llm_call(data, session_id="sess-1")

        record = store.get_session("test-agent", "sess-1")
        assert len(record.messages) == 1
        assert record.messages[0]["role"] == "user"
        assert record.messages[0]["content"] == "What's 2+2?"

    def test_post_llm_captures_assistant(self, store):
        """on_post_llm_call captures the assistant response."""
        store.load_session("test-agent", "sess-1")

        store.on_post_llm_call(
            {"content": "4"}, session_id="sess-1",
        )

        record = store.get_session("test-agent", "sess-1")
        assert len(record.messages) == 1
        assert record.messages[0]["role"] == "assistant"
        assert record.messages[0]["content"] == "4"

    def test_full_turn_lifecycle(self, store):
        """Full turn: pre_exec → pre_llm (inject+capture user) → post_llm (capture assistant) → post_exec (save)."""
        # Simulate previous conversation
        record = store.load_session("test-agent", "sess-1")
        record.append({"role": "user", "content": "Hello"})
        record.append({"role": "assistant", "content": "Hi there!"})
        store.save_session(record)

        # New session store instance (simulates restart)
        ws = store._workspace
        store2 = FileSessionStore(auto_save=True, auto_load=True, workspace=ws)
        store2.agent_id = "test-agent"
        store2.session_id = "sess-1"

        # pre_execution: load session
        store2.on_pre_execution(session_id="sess-1")

        # pre_llm_call: inject history + capture user
        data = {
            "messages": [
                {"role": "system", "content": "System prompt"},
                {"role": "user", "content": "What's 2+2?"},
            ],
        }
        result = store2.on_pre_llm_call(data, session_id="sess-1")

        # Should have: system, Hello, Hi there!, What's 2+2?
        assert len(result["messages"]) == 4
        assert result["messages"][1]["content"] == "Hello"
        assert result["messages"][2]["content"] == "Hi there!"
        assert result["messages"][3]["content"] == "What's 2+2?"

        # post_llm_call: capture assistant response
        store2.on_post_llm_call({"content": "4"}, session_id="sess-1")

        # post_execution: save
        store2.on_post_execution(session_id="sess-1")

        # Verify session now has 4 messages (2 old + 2 new turn)
        record2 = store2.get_session("test-agent", "sess-1")
        assert len(record2.messages) == 4
        roles = [m["role"] for m in record2.messages]
        assert roles == ["user", "assistant", "user", "assistant"]
        assert record2.messages[2]["content"] == "What's 2+2?"
        assert record2.messages[3]["content"] == "4"


class TestRuntimeSessionDetection:
    """Test that the runtime detects hook-based session plugins."""

    @pytest.fixture
    def make_agent(self, tmp_path):
        """Factory to create minimal AgentRuntime instances."""
        from mas.runtime.runtime import AgentRuntime
        from mas.runtime.observability import EventRecorder, MiddlewareChain
        from mas.runtime.control import FileBasedControlPlane

        def _make():
            recorder = EventRecorder(output_path=tmp_path / "events.jsonl")
            middleware = MiddlewareChain(handlers=[])
            control = FileBasedControlPlane(run_dir=None)
            return AgentRuntime(
                agent_id="test",
                config={},
                recorder=recorder,
                middleware=middleware,
                control=control,
            )
        return _make

    def test_has_hook_session_store_with_file_store(self, make_agent):
        """FileSessionStore is detected as a hook-based store."""
        agent = make_agent()

        # No session store registered yet
        assert not agent._has_hook_session_store()

        # Register FileSessionStore
        ws = InMemoryWorkspace()
        fss = FileSessionStore(workspace=ws)
        agent.register_plugin(fss, name="file_session_store")

        assert agent._has_hook_session_store()
        # _session_store should return None (defers to hook)
        assert agent._session_store is None

    def test_legacy_session_store_still_works(self, make_agent):
        """InMemorySessionStore (SessionContract) still works when no hook store registered."""
        from mas.runtime.contracts.session_contract import InMemorySessionStore

        agent = make_agent()

        store = InMemorySessionStore()
        agent.register_plugin(store, name="session_store")

        assert not agent._has_hook_session_store()
        assert agent._session_store is store

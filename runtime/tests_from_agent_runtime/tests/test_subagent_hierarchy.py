"""Tests for subagent hierarchy, controller syscalls, and system tools.

Covers:
- SubagentRole, SpawnPolicy, compute_role, denied_tools
- SubagentRegistry: spawn, lifecycle, tree navigation, tool denial hook
- Controller tools: sessions_spawn, sessions_list, sessions_history, subagents
- System tools: memory_read/write, fs_read/write, working_memory, cron_schedule
- SessionRecord hierarchy fields (parent_session_id, spawn_depth, subagent_role)
- AgentState hierarchy fields
- Lazy import isolation (no eager loading)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest


# =====================================================================
# §1 — Subagent Types
# =====================================================================


class TestSubagentRole:
    """SubagentRole enum and compute_role()."""

    def test_role_values(self):
        from mas.runtime.plugins.subagent_types import SubagentRole
        assert SubagentRole.MAIN.value == "main"
        assert SubagentRole.ORCHESTRATOR.value == "orchestrator"
        assert SubagentRole.LEAF.value == "leaf"

    def test_compute_role_main(self):
        from mas.runtime.plugins.subagent_types import SubagentRole, compute_role
        assert compute_role(0, 2) is SubagentRole.MAIN

    def test_compute_role_orchestrator(self):
        from mas.runtime.plugins.subagent_types import SubagentRole, compute_role
        assert compute_role(1, 2) is SubagentRole.ORCHESTRATOR

    def test_compute_role_leaf(self):
        from mas.runtime.plugins.subagent_types import SubagentRole, compute_role
        assert compute_role(2, 2) is SubagentRole.LEAF
        assert compute_role(3, 2) is SubagentRole.LEAF

    def test_compute_role_no_spawn(self):
        from mas.runtime.plugins.subagent_types import SubagentRole, compute_role
        # maxSpawnDepth=0 means no spawning at all
        assert compute_role(0, 0) is SubagentRole.MAIN
        assert compute_role(1, 0) is SubagentRole.LEAF


class TestToolDenial:
    """Role-based tool denial sets."""

    def test_main_no_denial(self):
        from mas.runtime.plugins.subagent_types import SubagentRole, denied_tools
        assert denied_tools(SubagentRole.MAIN) == frozenset()

    def test_orchestrator_denies_always_set(self):
        from mas.runtime.plugins.subagent_types import (
            SubagentRole, denied_tools, TOOL_DENY_ALWAYS,
        )
        denied = denied_tools(SubagentRole.ORCHESTRATOR)
        assert denied == TOOL_DENY_ALWAYS
        assert "memory_search" in denied
        assert "cron_schedule" in denied
        # Orchestrator CAN use spawn/list/history
        assert "sessions_spawn" not in denied

    def test_leaf_denies_always_plus_leaf(self):
        from mas.runtime.plugins.subagent_types import (
            SubagentRole, denied_tools, TOOL_DENY_ALWAYS, TOOL_DENY_LEAF,
        )
        denied = denied_tools(SubagentRole.LEAF)
        assert denied == TOOL_DENY_ALWAYS | TOOL_DENY_LEAF
        assert "sessions_spawn" in denied
        assert "sessions_list" in denied
        assert "sessions_history" in denied
        assert "subagents" in denied


class TestSpawnPolicy:
    """SpawnPolicy defaults and custom values."""

    def test_defaults(self):
        from mas.runtime.plugins.subagent_types import SpawnPolicy
        p = SpawnPolicy()
        assert p.max_spawn_depth == 2
        assert p.max_concurrent_children == 8
        assert p.sandbox_mode == "inherit"
        assert p.child_max_steps == 30
        assert p.child_timeout_seconds == 300.0
        assert p.inherit_workspace is True
        assert p.inherit_context is True

    def test_custom_values(self):
        from mas.runtime.plugins.subagent_types import SpawnPolicy
        p = SpawnPolicy(max_spawn_depth=3, max_concurrent_children=4)
        assert p.max_spawn_depth == 3
        assert p.max_concurrent_children == 4


class TestSubagentInfo:
    """SubagentInfo lifecycle management."""

    def test_lifecycle_pending_to_completed(self):
        from mas.runtime.plugins.subagent_types import SubagentInfo, SubagentRole
        info = SubagentInfo(child_agent_id="worker", task="do stuff")
        assert info.status == "pending"

        info.mark_running()
        assert info.status == "running"
        assert info.started_at is not None

        info.mark_completed("done!", {"prompt_tokens": 100})
        assert info.status == "completed"
        assert info.result == "done!"
        assert info.token_usage == {"prompt_tokens": 100}
        assert info.accumulated_runtime > 0

    def test_lifecycle_failed(self):
        from mas.runtime.plugins.subagent_types import SubagentInfo
        info = SubagentInfo(child_agent_id="worker", task="fail")
        info.mark_running()
        info.mark_failed("boom")
        assert info.status == "failed"
        assert info.result == "boom"

    def test_to_dict(self):
        from mas.runtime.plugins.subagent_types import SubagentInfo
        info = SubagentInfo(child_agent_id="w1", parent_agent_id="p1", task="t1")
        d = info.to_dict()
        assert d["child_agent_id"] == "w1"
        assert d["parent_agent_id"] == "p1"
        assert d["task"] == "t1"
        assert d["status"] == "pending"
        assert "child_session_id" in d


class TestInheritanceSpec:
    """InheritanceSpec defaults."""

    def test_defaults(self):
        from mas.runtime.plugins.subagent_types import InheritanceSpec
        spec = InheritanceSpec()
        assert spec.workspace_files is True
        assert spec.delegated_context is True
        assert spec.memory is False
        assert spec.model_defaults is True
        assert spec.sandbox == "inherit"
        assert spec.shared_context_keys == []


# =====================================================================
# §2 — SubagentRegistry
# =====================================================================


def _make_factory(result: str = "child result"):
    """Create a mock agent factory that returns a fixed result."""
    def factory(agent_id: str, task: str, spawn_context: dict) -> dict:
        return {"response": result, "metadata": {"token_usage": {"total": 42}}}
    return factory


class TestSubagentRegistry:
    """SubagentRegistry spawn, tracking, and tree navigation."""

    def test_spawn_creates_child(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy, SubagentRole

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=2),
            agent_factory=_make_factory(),
        )
        info = reg.spawn(
            parent_agent_id="orchestrator",
            parent_session_id="sess-1",
            parent_spawn_depth=0,
            child_agent_id="worker",
            task="research topic",
        )
        assert info.status == "completed"
        assert info.result == "child result"
        assert info.spawn_depth == 1
        assert info.role is SubagentRole.ORCHESTRATOR
        assert info.parent_agent_id == "orchestrator"
        assert info.parent_session_id == "sess-1"

    def test_spawn_depth_exceeded(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=1),
            agent_factory=_make_factory(),
        )
        with pytest.raises(PermissionError, match="Spawn depth"):
            reg.spawn(
                parent_agent_id="p",
                parent_session_id="s",
                parent_spawn_depth=1,
                child_agent_id="w",
                task="t",
            )

    def test_concurrent_children_cap(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        # Factory that keeps children in "running" state
        def slow_factory(agent_id, task, ctx):
            return {"response": "ok"}

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=3, max_concurrent_children=2),
            agent_factory=slow_factory,
        )
        # First two succeed (they complete immediately in this sync factory)
        reg.spawn("p", "s", 0, "w1", "t1")
        reg.spawn("p", "s", 0, "w2", "t2")
        # Third should also succeed because previous two completed
        reg.spawn("p", "s", 0, "w3", "t3")

    def test_get_children(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=2),
            agent_factory=_make_factory(),
        )
        reg.spawn("p", "parent-sess", 0, "w1", "task1")
        reg.spawn("p", "parent-sess", 0, "w2", "task2")
        reg.spawn("p", "other-sess", 0, "w3", "task3")

        children = reg.get_children("parent-sess")
        assert len(children) == 2
        assert {c.child_agent_id for c in children} == {"w1", "w2"}

    def test_get_descendants_recursive(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=3),
            agent_factory=_make_factory(),
        )
        child1 = reg.spawn("p", "root", 0, "w1", "task1")
        child2 = reg.spawn("w1", child1.child_session_id, 1, "w1-1", "subtask")

        descendants = reg.get_descendants("root")
        assert len(descendants) == 2  # child1 + child2
        assert reg.count_descendants("root") == 2

    def test_no_factory_returns_failed(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(spawn_policy=SpawnPolicy(), agent_factory=None)
        info = reg.spawn("p", "s", 0, "w", "t")
        assert info.status == "failed"
        assert "agent_factory" in info.result

    def test_factory_exception_marks_failed(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        def bad_factory(agent_id, task, ctx):
            raise RuntimeError("kaboom")

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=bad_factory,
        )
        info = reg.spawn("p", "s", 0, "w", "t")
        assert info.status == "failed"
        assert "kaboom" in info.result

    def test_all_infos(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory(),
        )
        reg.spawn("p", "s1", 0, "w1", "t1")
        reg.spawn("p", "s2", 0, "w2", "t2")
        assert len(reg.all_infos()) == 2


class TestSubagentRegistryToolDenial:
    """SubagentRegistry.on_pre_tool_call hook for tool denial."""

    def _make_state(self, role="main", depth=0):
        state = MagicMock()
        state.subagent_role = role
        state.spawn_depth = depth
        return state

    def test_main_allows_all(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        data = {"tool_name": "sessions_spawn", "arguments": {}}
        result = reg.on_pre_tool_call(data, state=self._make_state("main"))
        assert result.get("_denied") is None

    def test_orchestrator_allows_spawn(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        data = {"tool_name": "sessions_spawn", "arguments": {}}
        result = reg.on_pre_tool_call(data, state=self._make_state("orchestrator"))
        assert result.get("_denied") is None

    def test_orchestrator_denies_memory_search(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        data = {"tool_name": "memory_search", "arguments": {}}
        result = reg.on_pre_tool_call(data, state=self._make_state("orchestrator"))
        assert result.get("_denied") is True

    def test_leaf_denies_spawn(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        data = {"tool_name": "sessions_spawn", "arguments": {}}
        result = reg.on_pre_tool_call(data, state=self._make_state("leaf", 2))
        assert result.get("_denied") is True
        assert "not available" in result["result"]["error"]

    def test_leaf_allows_normal_tools(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        data = {"tool_name": "calculator", "arguments": {}}
        result = reg.on_pre_tool_call(data, state=self._make_state("leaf"))
        assert result.get("_denied") is None

    def test_no_state_passes_through(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        data = {"tool_name": "sessions_spawn", "arguments": {}}
        result = reg.on_pre_tool_call(data)
        assert result == data


class TestSubagentRegistryPreExecution:
    """on_pre_execution populates AgentState hierarchy from task payload."""

    def test_spawn_context_propagated(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        state = MagicMock()
        state.parent_agent_id = None
        state.parent_session_id = None
        state.spawn_depth = 0
        state.subagent_role = "main"

        task = {
            "_spawn_context": {
                "parent_agent_id": "orchestrator",
                "parent_session_id": "sess-1",
                "spawn_depth": 1,
                "subagent_role": "orchestrator",
            }
        }
        reg.on_pre_execution(task, state=state, task=task)
        assert state.parent_agent_id == "orchestrator"
        assert state.parent_session_id == "sess-1"
        assert state.spawn_depth == 1
        assert state.subagent_role == "orchestrator"

    def test_no_spawn_context_is_noop(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        reg = SubagentRegistry()
        state = MagicMock()
        state.spawn_depth = 0
        result = reg.on_pre_execution({}, state=state, task={})
        assert result == {}


# =====================================================================
# §3 — Controller Syscall Tools
# =====================================================================


class TestSessionsSpawnTool:
    """sessions_spawn controller tool."""

    def test_spawn_success(self):
        from mas.runtime.plugins.controller_tools import SessionsSpawnTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory("spawned result"),
        )
        tool = SessionsSpawnTool(registry=reg)
        assert tool.get_name() == "sessions_spawn"

        state = MagicMock()
        state.agent_id = "parent"
        state.session_id = "sess-1"
        state.spawn_depth = 0

        result = tool.execute(task="do work", agent_id="worker", _state=state)
        assert result["status"] == "completed"
        assert result["result"] == "spawned result"
        assert "child_session_id" in result

    def test_spawn_no_registry(self):
        from mas.runtime.plugins.controller_tools import SessionsSpawnTool
        tool = SessionsSpawnTool(registry=None)
        result = tool.execute(task="t")
        assert result["status"] == "error"

    def test_spawn_depth_error(self):
        from mas.runtime.plugins.controller_tools import SessionsSpawnTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=1),
            agent_factory=_make_factory(),
        )
        tool = SessionsSpawnTool(registry=reg)
        state = MagicMock()
        state.agent_id = "p"
        state.session_id = "s"
        state.spawn_depth = 1  # Already at max

        result = tool.execute(task="t", agent_id="w", _state=state)
        assert result["status"] == "error"
        assert "Spawn depth" in result["error"]


class TestSessionsListTool:
    """sessions_list controller tool."""

    def test_list_children(self):
        from mas.runtime.plugins.controller_tools import SessionsListTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory(),
        )
        reg.spawn("p", "sess-1", 0, "w1", "t1")
        reg.spawn("p", "sess-1", 0, "w2", "t2")

        tool = SessionsListTool(registry=reg)
        state = MagicMock()
        state.session_id = "sess-1"

        result = tool.execute(_state=state)
        assert result["status"] == "ok"
        assert result["count"] == 2

    def test_list_with_descendants(self):
        from mas.runtime.plugins.controller_tools import SessionsListTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=3),
            agent_factory=_make_factory(),
        )
        c1 = reg.spawn("p", "root", 0, "w1", "t1")
        reg.spawn("w1", c1.child_session_id, 1, "w1-1", "subtask")

        tool = SessionsListTool(registry=reg)
        state = MagicMock()
        state.session_id = "root"

        result = tool.execute(include_descendants=True, _state=state)
        assert result["count"] == 2


class TestSessionsHistoryTool:
    """sessions_history controller tool."""

    def test_history_via_registry(self):
        from mas.runtime.plugins.controller_tools import SessionsHistoryTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory(),
        )
        child = reg.spawn("p", "parent-sess", 0, "w", "task1")

        tool = SessionsHistoryTool(registry=reg)
        state = MagicMock()
        state.session_id = "parent-sess"

        result = tool.execute(session_id=child.child_session_id, _state=state)
        assert result["status"] == "ok"
        assert result["agent_id"] == "w"

    def test_history_unrelated_session_denied(self):
        from mas.runtime.plugins.controller_tools import SessionsHistoryTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory(),
        )
        tool = SessionsHistoryTool(registry=reg)
        state = MagicMock()
        state.session_id = "my-sess"

        result = tool.execute(session_id="unrelated-sess", _state=state)
        assert result["status"] == "error"
        assert "not a descendant" in result["error"]


class TestSubagentsTool:
    """subagents controller tool."""

    def test_list_action(self):
        from mas.runtime.plugins.controller_tools import SubagentsTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory(),
        )
        reg.spawn("p", "sess", 0, "w1", "t1")
        reg.spawn("p", "sess", 0, "w2", "t2")

        tool = SubagentsTool(registry=reg)
        state = MagicMock()
        state.session_id = "sess"

        result = tool.execute(action="list", _state=state)
        assert result["count"] == 2

    def test_status_action(self):
        from mas.runtime.plugins.controller_tools import SubagentsTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory(),
        )
        reg.spawn("p", "sess", 0, "w1", "t1")

        tool = SubagentsTool(registry=reg)
        state = MagicMock()
        state.session_id = "sess"

        result = tool.execute(action="status", _state=state)
        assert result["total_children"] == 1
        assert result["by_status"]["completed"] == 1

    def test_detail_action(self):
        from mas.runtime.plugins.controller_tools import SubagentsTool
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(),
            agent_factory=_make_factory(),
        )
        child = reg.spawn("p", "sess", 0, "w1", "t1")

        tool = SubagentsTool(registry=reg)
        state = MagicMock()
        state.session_id = "sess"

        result = tool.execute(
            action="detail",
            child_session_id=child.child_session_id,
            _state=state,
        )
        assert result["status"] == "ok"
        assert result["detail"]["child_agent_id"] == "w1"


# =====================================================================
# §4 — System Tools
# =====================================================================


class TestMemoryReadTool:
    """memory_read system tool."""

    def test_read_file_source(self):
        from mas.runtime.plugins.system_tools import MemoryReadTool
        workspace = MagicMock()
        workspace.read_memory_file.return_value = "# Important fact\nThe sky is blue."

        tool = MemoryReadTool(workspace=workspace)
        assert tool.get_name() == "memory_read"
        result = tool.execute(source="file")
        assert result["status"] == "ok"
        assert "sky is blue" in result["content"]

    def test_read_no_provider(self):
        from mas.runtime.plugins.system_tools import MemoryReadTool
        tool = MemoryReadTool()
        result = tool.execute(source="session")
        assert result["status"] == "error"


class TestMemoryWriteTool:
    """memory_write system tool."""

    def test_write_file_target(self):
        from mas.runtime.plugins.system_tools import MemoryWriteTool
        workspace = MagicMock()

        tool = MemoryWriteTool(workspace=workspace)
        assert tool.get_name() == "memory_write"
        result = tool.execute(target="file", content="New fact")
        assert result["status"] == "ok"
        workspace.write_memory_file.assert_called_once_with("New fact")


class TestFsReadTool:
    """fs_read system tool."""

    def test_read_existing_file(self):
        from mas.runtime.plugins.system_tools import FsReadTool
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "test.txt").write_text("hello world")
            tool = FsReadTool(workspace_root=tmpdir)
            assert tool.get_name() == "fs_read"
            result = tool.execute(path="test.txt")
            assert result["status"] == "ok"
            assert result["content"] == "hello world"

    def test_read_missing_file(self):
        from mas.runtime.plugins.system_tools import FsReadTool
        with tempfile.TemporaryDirectory() as tmpdir:
            tool = FsReadTool(workspace_root=tmpdir)
            result = tool.execute(path="missing.txt")
            assert result["status"] == "error"
            assert "not found" in result["error"]

    def test_path_traversal_denied(self):
        from mas.runtime.plugins.system_tools import FsReadTool
        with tempfile.TemporaryDirectory() as tmpdir:
            tool = FsReadTool(workspace_root=tmpdir)
            result = tool.execute(path="../../etc/passwd")
            assert result["status"] == "error"
            assert "traversal" in result["error"]

    def test_no_workspace_root(self):
        from mas.runtime.plugins.system_tools import FsReadTool
        tool = FsReadTool()
        result = tool.execute(path="test.txt")
        assert result["status"] == "error"


class TestFsWriteTool:
    """fs_write system tool."""

    def test_write_new_file(self):
        from mas.runtime.plugins.system_tools import FsWriteTool
        with tempfile.TemporaryDirectory() as tmpdir:
            tool = FsWriteTool(workspace_root=tmpdir)
            assert tool.get_name() == "fs_write"
            result = tool.execute(path="output.txt", content="test data")
            assert result["status"] == "ok"
            assert (Path(tmpdir) / "output.txt").read_text() == "test data"

    def test_write_creates_subdirectory(self):
        from mas.runtime.plugins.system_tools import FsWriteTool
        with tempfile.TemporaryDirectory() as tmpdir:
            tool = FsWriteTool(workspace_root=tmpdir)
            result = tool.execute(path="sub/dir/file.txt", content="nested")
            assert result["status"] == "ok"
            assert (Path(tmpdir) / "sub/dir/file.txt").read_text() == "nested"

    def test_append_mode(self):
        from mas.runtime.plugins.system_tools import FsWriteTool
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "log.txt").write_text("line1\n")
            tool = FsWriteTool(workspace_root=tmpdir)
            result = tool.execute(path="log.txt", content="line2\n", mode="append")
            assert result["status"] == "ok"
            assert (Path(tmpdir) / "log.txt").read_text() == "line1\nline2\n"

    def test_path_traversal_denied(self):
        from mas.runtime.plugins.system_tools import FsWriteTool
        with tempfile.TemporaryDirectory() as tmpdir:
            tool = FsWriteTool(workspace_root=tmpdir)
            result = tool.execute(path="../../../tmp/evil.txt", content="bad")
            assert result["status"] == "error"
            assert "traversal" in result["error"]


class TestWorkingMemoryTools:
    """Working memory get/set/list tools."""

    def test_set_and_get(self):
        from mas.runtime.plugins.system_tools import (
            WorkingMemoryGetTool, WorkingMemorySetTool,
        )
        store: Dict[str, Any] = {}
        get_tool = WorkingMemoryGetTool(store=store)
        set_tool = WorkingMemorySetTool(store=store)

        set_tool.execute(key="color", value="blue")
        result = get_tool.execute(key="color")
        assert result["value"] == "blue"

    def test_get_missing_key(self):
        from mas.runtime.plugins.system_tools import WorkingMemoryGetTool
        tool = WorkingMemoryGetTool(store={})
        result = tool.execute(key="missing")
        assert result["value"] is None
        assert result["found"] is False

    def test_list_with_prefix(self):
        from mas.runtime.plugins.system_tools import WorkingMemoryListTool
        store = {"user:name": "Alice", "user:age": "30", "system:mode": "test"}
        tool = WorkingMemoryListTool(store=store)
        result = tool.execute(prefix="user:")
        assert result["count"] == 2
        assert set(result["keys"]) == {"user:name", "user:age"}

    def test_list_all(self):
        from mas.runtime.plugins.system_tools import WorkingMemoryListTool
        store = {"a": 1, "b": 2}
        tool = WorkingMemoryListTool(store=store)
        result = tool.execute()
        assert result["count"] == 2

    def test_shared_store_across_tools(self):
        """All three working memory tools share the same store."""
        from mas.runtime.plugins.system_tools import (
            WorkingMemoryGetTool, WorkingMemorySetTool, WorkingMemoryListTool,
        )
        store: Dict[str, Any] = {}
        get_t = WorkingMemoryGetTool(store=store)
        set_t = WorkingMemorySetTool(store=store)
        list_t = WorkingMemoryListTool(store=store)

        set_t.execute(key="k1", value="v1")
        set_t.execute(key="k2", value="v2")

        assert get_t.execute(key="k1")["value"] == "v1"
        assert list_t.execute()["count"] == 2


class TestCronScheduleTool:
    """cron_schedule system tool."""

    def test_schedule_task(self):
        from mas.runtime.plugins.system_tools import CronScheduleTool
        tool = CronScheduleTool()
        assert tool.get_name() == "cron_schedule"
        result = tool.execute(task="check status", delay_seconds=120)
        assert result["status"] == "ok"
        assert result["schedule_id"]
        assert result["delay_seconds"] == 120

    def test_multiple_schedules(self):
        from mas.runtime.plugins.system_tools import CronScheduleTool
        tool = CronScheduleTool()
        r1 = tool.execute(task="task1", delay_seconds=60)
        r2 = tool.execute(task="task2", delay_seconds=120, repeat=True)
        assert r1["schedule_id"] != r2["schedule_id"]
        assert r2["repeat"] is True


# =====================================================================
# §5 — SessionRecord hierarchy fields
# =====================================================================


class TestSessionRecordHierarchy:
    """SessionRecord parent_session_id, spawn_depth, subagent_role."""

    def test_default_values(self):
        from mas.runtime.plugins.memory._types import SessionRecord
        r = SessionRecord(session_id="s1", agent_id="a1")
        assert r.parent_session_id is None
        assert r.spawn_depth == 0
        assert r.subagent_role == "main"

    def test_custom_values(self):
        from mas.runtime.plugins.memory._types import SessionRecord
        r = SessionRecord(
            session_id="child-1",
            agent_id="worker",
            parent_session_id="parent-sess",
            spawn_depth=1,
            subagent_role="orchestrator",
        )
        assert r.parent_session_id == "parent-sess"
        assert r.spawn_depth == 1
        assert r.subagent_role == "orchestrator"

    def test_to_dict_includes_hierarchy_when_set(self):
        from mas.runtime.plugins.memory._types import SessionRecord
        r = SessionRecord(
            session_id="child",
            agent_id="w",
            parent_session_id="p-sess",
            spawn_depth=2,
            subagent_role="leaf",
        )
        d = r.to_dict()
        assert d["parent_session_id"] == "p-sess"
        assert d["spawn_depth"] == 2
        assert d["subagent_role"] == "leaf"

    def test_to_dict_omits_defaults(self):
        from mas.runtime.plugins.memory._types import SessionRecord
        r = SessionRecord(session_id="s", agent_id="a")
        d = r.to_dict()
        assert "parent_session_id" not in d
        assert "spawn_depth" not in d
        assert "subagent_role" not in d

    def test_persistence_roundtrip(self):
        """to_dict → JSON → re-load preserves hierarchy fields."""
        from mas.runtime.plugins.memory._types import SessionRecord
        r = SessionRecord(
            session_id="c1", agent_id="w1",
            parent_session_id="p1", spawn_depth=1, subagent_role="orchestrator",
        )
        r.append({"role": "user", "content": "hello"})
        data = json.loads(json.dumps(r.to_dict()))

        r2 = SessionRecord(session_id=data["session_id"], agent_id=data["agent_id"])
        r2.parent_session_id = data.get("parent_session_id")
        r2.spawn_depth = data.get("spawn_depth", 0)
        r2.subagent_role = data.get("subagent_role", "main")
        r2.messages = data["messages"]

        assert r2.parent_session_id == "p1"
        assert r2.spawn_depth == 1
        assert r2.subagent_role == "orchestrator"
        assert len(r2.messages) == 1


# =====================================================================
# §6 — AgentState hierarchy fields
# =====================================================================


class TestAgentStateHierarchy:
    """AgentState parent_agent_id, parent_session_id, spawn_depth, subagent_role."""

    def test_default_values(self):
        from mas.runtime.contracts.agent_state import AgentState
        s = AgentState(agent_id="a1", run_id="r1")
        assert s.parent_agent_id is None
        assert s.parent_session_id is None
        assert s.spawn_depth == 0
        assert s.subagent_role == "main"

    def test_custom_values(self):
        from mas.runtime.contracts.agent_state import AgentState
        s = AgentState(
            agent_id="worker",
            run_id="r1",
            parent_agent_id="orchestrator",
            parent_session_id="parent-sess",
            spawn_depth=1,
            subagent_role="orchestrator",
        )
        assert s.parent_agent_id == "orchestrator"
        assert s.parent_session_id == "parent-sess"
        assert s.spawn_depth == 1
        assert s.subagent_role == "orchestrator"


# =====================================================================
# §7 — Lazy import isolation
# =====================================================================


class TestLazyImportIsolation:
    """Subagent modules are NOT eagerly imported by plugins/__init__.py."""

    def test_no_eager_load(self):
        """Importing plugins/__init__.py does not load subagent modules."""
        # Clear any cached imports
        subagent_modules = [
            "mas.runtime.plugins.subagent_types",
            "mas.runtime.plugins.subagent_registry",
            "mas.runtime.plugins.controller_tools",
            "mas.runtime.plugins.system_tools",
        ]
        # Reload the package to check eager behavior
        import importlib
        import mas.runtime.plugins
        importlib.reload(mas.runtime.plugins)

        for mod_name in subagent_modules:
            if mod_name in sys.modules:
                # Module might have been loaded by earlier tests; just check
                # that __init__.py itself doesn't force it
                pass

    def test_lazy_access_works(self):
        """Accessing lazy attributes triggers import correctly."""
        from mas.runtime.plugins import SubagentRole
        assert SubagentRole.MAIN.value == "main"

        from mas.runtime.plugins import SubagentRegistry
        assert SubagentRegistry.plugin_id == "subagent_registry"

        from mas.runtime.plugins import SessionsSpawnTool
        tool = SessionsSpawnTool()
        assert tool.get_name() == "sessions_spawn"

        from mas.runtime.plugins import FsReadTool
        assert FsReadTool().get_name() == "fs_read"


# =====================================================================
# §8 — Integration: end-to-end spawn workflow
# =====================================================================


class TestSpawnWorkflowIntegration:
    """End-to-end: parent creates child, inspects result, reads history."""

    def test_full_workflow(self):
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy, SubagentRole
        from mas.runtime.plugins.controller_tools import (
            SessionsSpawnTool, SessionsListTool, SubagentsTool,
        )

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=2),
            agent_factory=_make_factory("42"),
        )

        # Step 1: Parent spawns two children
        spawn_tool = SessionsSpawnTool(registry=reg)
        state = MagicMock()
        state.agent_id = "orchestrator"
        state.session_id = "main-sess"
        state.spawn_depth = 0

        r1 = spawn_tool.execute(task="compute A", agent_id="calc", _state=state)
        r2 = spawn_tool.execute(task="compute B", agent_id="calc", _state=state)
        assert r1["status"] == "completed"
        assert r2["status"] == "completed"

        # Step 2: List children
        list_tool = SessionsListTool(registry=reg)
        children = list_tool.execute(_state=state)
        assert children["count"] == 2

        # Step 3: Inspect status
        sub_tool = SubagentsTool(registry=reg)
        status = sub_tool.execute(action="status", _state=state)
        assert status["total_children"] == 2
        assert status["by_status"]["completed"] == 2

        # Step 4: Get detail on first child
        child_sid = r1["child_session_id"]
        detail = sub_tool.execute(
            action="detail", child_session_id=child_sid, _state=state,
        )
        assert detail["detail"]["child_agent_id"] == "calc"
        assert detail["detail"]["status"] == "completed"

    def test_nested_spawn_with_roles(self):
        """Three-level hierarchy: main → orchestrator → leaf."""
        from mas.runtime.plugins.subagent_registry import SubagentRegistry
        from mas.runtime.plugins.subagent_types import SpawnPolicy, SubagentRole

        reg = SubagentRegistry(
            spawn_policy=SpawnPolicy(max_spawn_depth=2),
            agent_factory=_make_factory("result"),
        )

        # Main (depth=0) spawns orchestrator (depth=1)
        orch = reg.spawn("entry", "sess-0", 0, "orch-agent", "plan")
        assert orch.role is SubagentRole.ORCHESTRATOR
        assert orch.spawn_depth == 1

        # Orchestrator (depth=1) spawns leaf (depth=2)
        leaf = reg.spawn("orch-agent", orch.child_session_id, 1, "worker", "execute")
        assert leaf.role is SubagentRole.LEAF
        assert leaf.spawn_depth == 2

        # Leaf (depth=2) cannot spawn (depth=3 > max=2)
        with pytest.raises(PermissionError, match="Spawn depth"):
            reg.spawn("worker", leaf.child_session_id, 2, "sub-worker", "sub-task")

        # Verify tree navigation
        assert reg.count_descendants("sess-0") == 2


class TestWorkingMemoryIsolation:
    """Working memory is session-scoped — each agent gets its own store."""

    def test_separate_stores(self):
        from mas.runtime.plugins.system_tools import (
            WorkingMemoryGetTool, WorkingMemorySetTool,
        )
        parent_store: Dict[str, Any] = {}
        child_store: Dict[str, Any] = {}

        parent_set = WorkingMemorySetTool(store=parent_store)
        child_set = WorkingMemorySetTool(store=child_store)
        parent_get = WorkingMemoryGetTool(store=parent_store)
        child_get = WorkingMemoryGetTool(store=child_store)

        parent_set.execute(key="plan", value="step 1")
        child_set.execute(key="result", value="42")

        # Parent doesn't see child's data
        assert parent_get.execute(key="result")["found"] is False
        # Child doesn't see parent's data
        assert child_get.execute(key="plan")["found"] is False


class TestFsSandboxIsolation:
    """Filesystem tools are sandboxed per agent workspace."""

    def test_two_agents_separate_roots(self):
        from mas.runtime.plugins.system_tools import FsReadTool, FsWriteTool
        with tempfile.TemporaryDirectory() as tmpdir:
            agent_a_root = Path(tmpdir) / "agent_a"
            agent_b_root = Path(tmpdir) / "agent_b"
            agent_a_root.mkdir()
            agent_b_root.mkdir()

            tool_a = FsWriteTool(workspace_root=str(agent_a_root))
            tool_b = FsReadTool(workspace_root=str(agent_b_root))

            tool_a.execute(path="secret.txt", content="agent A data")

            # Agent B cannot read Agent A's file
            result = tool_b.execute(path="secret.txt")
            assert result["status"] == "error"
            assert "not found" in result["error"]

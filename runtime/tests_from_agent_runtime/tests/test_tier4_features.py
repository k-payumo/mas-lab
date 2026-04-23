"""Tests for Tier 4: M1, S5, SK4, T2, CP6, GV5, G5/G6."""

import os
import tempfile

import pytest


# ===================================================================
# M1: DailyMemoryPlugin
# ===================================================================


class TestDailyMemoryPlugin:
    """M1: Auto-write daily episodic notes."""

    def test_record_event(self):
        from mas.runtime.plugins.daily_memory import DailyMemoryPlugin
        dm = DailyMemoryPlugin()
        dm.record_event({"summary": "Researched pricing"})
        assert dm.pending_count == 1

    def test_flush_writes_file(self, tmp_path):
        from mas.runtime.plugins.daily_memory import DailyMemoryPlugin
        dm = DailyMemoryPlugin(memory_dir="memory")
        dm.record_event({"summary": "Event 1"})
        dm.record_event({"summary": "Event 2"})
        path = dm.flush(workspace_root=str(tmp_path))
        assert path is not None
        assert path.exists()
        content = path.read_text()
        assert "Event 1" in content
        assert "Event 2" in content

    def test_flush_clears_entries(self, tmp_path):
        from mas.runtime.plugins.daily_memory import DailyMemoryPlugin
        dm = DailyMemoryPlugin()
        dm.record_event({"summary": "test"})
        dm.flush(workspace_root=str(tmp_path))
        assert dm.pending_count == 0

    def test_flush_empty_returns_none(self):
        from mas.runtime.plugins.daily_memory import DailyMemoryPlugin
        dm = DailyMemoryPlugin()
        assert dm.flush() is None

    def test_auto_write_disabled(self):
        from mas.runtime.plugins.daily_memory import DailyMemoryPlugin
        dm = DailyMemoryPlugin(auto_write=False)
        dm.record_event({"summary": "test"})
        dm.on_run_end()
        assert dm.pending_count == 1  # Not flushed


# ===================================================================
# SK4: Skill-scoped tool policy
# ===================================================================


class TestSkillToolPolicy:
    """SK4: Per-skill tool allow/deny boundary."""

    def test_allow_list_permits(self):
        from mas.runtime.plugins.skill_tool_policy import SkillToolPolicy
        p = SkillToolPolicy(
            skill_name="code-review",
            allowed_tools=frozenset(["read_file", "search_code"]),
        )
        assert p.is_tool_permitted("read_file") is True
        assert p.is_tool_permitted("write_file") is False

    def test_deny_list_blocks(self):
        from mas.runtime.plugins.skill_tool_policy import SkillToolPolicy
        p = SkillToolPolicy(
            skill_name="safe-mode",
            denied_tools=frozenset(["run_command", "delete_file"]),
        )
        assert p.is_tool_permitted("read_file") is True
        assert p.is_tool_permitted("run_command") is False

    def test_plugin_filter_tools(self):
        from mas.runtime.plugins.skill_tool_policy import (
            SkillToolPolicyPlugin,
            SkillToolPolicy,
        )
        plugin = SkillToolPolicyPlugin()
        plugin.register_policy(SkillToolPolicy(
            skill_name="analysis",
            allowed_tools=frozenset(["search", "read_file"]),
        ))
        tools = [
            {"name": "search"},
            {"name": "read_file"},
            {"name": "write_file"},
        ]
        filtered = plugin.filter_tools(tools)
        names = [t["name"] for t in filtered]
        assert "search" in names
        assert "read_file" in names
        assert "write_file" not in names

    def test_multiple_policies_intersect(self):
        from mas.runtime.plugins.skill_tool_policy import (
            SkillToolPolicyPlugin,
            SkillToolPolicy,
        )
        plugin = SkillToolPolicyPlugin()
        plugin.register_policy(SkillToolPolicy(
            skill_name="skill_a",
            allowed_tools=frozenset(["read_file", "search"]),
        ))
        plugin.register_policy(SkillToolPolicy(
            skill_name="skill_b",
            denied_tools=frozenset(["search"]),
        ))
        tools = [{"name": "read_file"}, {"name": "search"}]
        filtered = plugin.filter_tools(tools)
        assert len(filtered) == 1
        assert filtered[0]["name"] == "read_file"

    def test_enforcement_log(self):
        from mas.runtime.plugins.skill_tool_policy import (
            SkillToolPolicyPlugin,
            SkillToolPolicy,
        )
        plugin = SkillToolPolicyPlugin()
        plugin.register_policy(SkillToolPolicy(
            skill_name="strict",
            denied_tools=frozenset(["dangerous"]),
        ))
        plugin.filter_tools([{"name": "dangerous"}, {"name": "safe"}])
        assert len(plugin.enforcement_log) == 1
        assert plugin.enforcement_log[0]["tool"] == "dangerous"

    def test_deregister_policy(self):
        from mas.runtime.plugins.skill_tool_policy import (
            SkillToolPolicyPlugin,
            SkillToolPolicy,
        )
        plugin = SkillToolPolicyPlugin()
        plugin.register_policy(SkillToolPolicy(
            skill_name="temp",
            denied_tools=frozenset(["exec"]),
        ))
        assert plugin.active_skill_count == 1
        plugin.deregister_policy("temp")
        assert plugin.active_skill_count == 0


# ===================================================================
# T2: Remaining tool policy layers
# ===================================================================


class TestToolPolicyStack:
    """T2: Composable tool policy stack."""

    def test_single_layer_permits(self):
        from mas.runtime.plugins.tool_policy_stack import ToolPolicyStack, ToolPolicyLayer
        stack = ToolPolicyStack()
        stack.add_layer(ToolPolicyLayer(
            layer_id="global", layer_number=1,
            allowed_tools=frozenset(["calc", "search"]),
        ))
        result = stack.evaluate("calc")
        assert result["permitted"] is True

    def test_single_layer_denies(self):
        from mas.runtime.plugins.tool_policy_stack import ToolPolicyStack, ToolPolicyLayer
        stack = ToolPolicyStack()
        stack.add_layer(ToolPolicyLayer(
            layer_id="global", layer_number=1,
            denied_tools=frozenset(["rm"]),
        ))
        result = stack.evaluate("rm")
        assert result["permitted"] is False
        assert result["blocking_layer"] == "global"

    def test_multi_layer_all_pass(self):
        from mas.runtime.plugins.tool_policy_stack import ToolPolicyStack, ToolPolicyLayer
        stack = ToolPolicyStack()
        stack.add_layer(ToolPolicyLayer(layer_id="L1", layer_number=1))
        stack.add_layer(ToolPolicyLayer(layer_id="L3", layer_number=3))
        result = stack.evaluate("anything")
        assert result["permitted"] is True

    def test_multi_layer_one_blocks(self):
        from mas.runtime.plugins.tool_policy_stack import ToolPolicyStack, ToolPolicyLayer
        stack = ToolPolicyStack()
        stack.add_layer(ToolPolicyLayer(layer_id="L1", layer_number=1))
        stack.add_layer(ToolPolicyLayer(
            layer_id="L3", layer_number=3,
            denied_tools=frozenset(["exec"]),
        ))
        result = stack.evaluate("exec")
        assert result["permitted"] is False
        assert result["blocking_layer"] == "L3"

    def test_filter_tools(self):
        from mas.runtime.plugins.tool_policy_stack import ToolPolicyStack, ToolPolicyLayer
        stack = ToolPolicyStack()
        stack.add_layer(ToolPolicyLayer(
            layer_id="L1", layer_number=1,
            allowed_tools=frozenset(["calc", "search"]),
        ))
        tools = [{"name": "calc"}, {"name": "search"}, {"name": "exec"}]
        filtered = stack.filter_tools(tools)
        assert len(filtered) == 2

    def test_summary(self):
        from mas.runtime.plugins.tool_policy_stack import ToolPolicyStack, ToolPolicyLayer
        stack = ToolPolicyStack()
        stack.add_layer(ToolPolicyLayer(layer_id="L1", layer_number=1, description="Global"))
        stack.add_layer(ToolPolicyLayer(layer_id="L5", layer_number=5, description="Group"))
        s = stack.summary()
        assert s["layer_count"] == 2
        assert s["layers"][0]["layer_id"] == "L1"

    def test_remove_layer(self):
        from mas.runtime.plugins.tool_policy_stack import ToolPolicyStack, ToolPolicyLayer
        stack = ToolPolicyStack()
        stack.add_layer(ToolPolicyLayer(layer_id="L1", layer_number=1))
        assert stack.layer_count == 1
        stack.remove_layer("L1")
        assert stack.layer_count == 0


# ===================================================================
# CP6: Config patch at runtime
# ===================================================================


class TestConfigPatch:
    """CP6: Runtime config patching with audit trail."""

    def test_apply_simple_patch(self):
        from mas.runtime.plugins.config_patch import ConfigPatchPlugin
        cp = ConfigPatchPlugin({"model": "gpt-3.5", "temperature": 0.7})
        result = cp.apply_patch({"temperature": 0.5})
        assert result["temperature"] == 0.5
        assert result["model"] == "gpt-3.5"

    def test_version_increments(self):
        from mas.runtime.plugins.config_patch import ConfigPatchPlugin
        cp = ConfigPatchPlugin({})
        assert cp.version == 0
        cp.apply_patch({"a": 1})
        assert cp.version == 1
        cp.apply_patch({"b": 2})
        assert cp.version == 2

    def test_patch_log(self):
        from mas.runtime.plugins.config_patch import ConfigPatchPlugin
        cp = ConfigPatchPlugin({"x": 1})
        cp.apply_patch({"x": 2}, reason="tune", actor="user")
        log = cp.patch_log
        assert len(log) == 1
        assert log[0]["reason"] == "tune"
        assert log[0]["actor"] == "user"

    def test_nested_merge_patch(self):
        from mas.runtime.plugins.config_patch import ConfigPatchPlugin
        cp = ConfigPatchPlugin({"spec": {"llm": {"model": "gpt-4", "temp": 0.7}}})
        cp.apply_patch({"spec": {"llm": {"temp": 0.3}}})
        config = cp.current_config
        assert config["spec"]["llm"]["temp"] == 0.3
        assert config["spec"]["llm"]["model"] == "gpt-4"

    def test_delete_via_none(self):
        from mas.runtime.plugins.config_patch import ConfigPatchPlugin
        cp = ConfigPatchPlugin({"a": 1, "b": 2})
        cp.apply_patch({"b": None})
        config = cp.current_config
        assert "b" not in config
        assert config["a"] == 1

    def test_changed_keys_tracked(self):
        from mas.runtime.plugins.config_patch import ConfigPatchPlugin
        cp = ConfigPatchPlugin({"x": 1, "y": 2})
        cp.apply_patch({"x": 99, "z": 3})
        log = cp.patch_log
        keys = log[0]["changed_keys"]
        assert any("x" in k for k in keys)
        assert any("z" in k for k in keys)

    def test_current_config_is_copy(self):
        from mas.runtime.plugins.config_patch import ConfigPatchPlugin
        cp = ConfigPatchPlugin({"a": 1})
        c1 = cp.current_config
        c1["a"] = 999
        assert cp.current_config["a"] == 1


# ===================================================================
# GV5: Guard bundle
# ===================================================================


class TestGuardBundle:
    """GV5: OC-style guard bundle packaging."""

    def test_oc_standard_bundle(self):
        from mas.runtime.plugins.guard_bundle import GuardBundle
        bundle = GuardBundle.oc_standard()
        assert bundle.bundle_id == "oc-standard"
        assert "budget" in bundle.guards
        assert "sandbox" in bundle.guards
        assert "tbac" in bundle.guards
        assert "routing" in bundle.guards

    def test_check_all_config_only(self):
        from mas.runtime.plugins.guard_bundle import GuardBundle
        bundle = GuardBundle(bundle_id="test")
        bundle.add_guard("simple", {"max": 100})
        results = bundle.check_all()
        assert len(results) == 1
        assert results[0].passed is True

    def test_check_all_with_checker(self):
        from mas.runtime.plugins.guard_bundle import GuardBundle, GuardCheck
        bundle = GuardBundle(bundle_id="test")
        def custom_check(config, ctx):
            return GuardCheck(
                guard_name="custom",
                passed=config.get("max", 0) > ctx.get("value", 0),
                reason="threshold check",
            )
        bundle.add_guard("custom", {"max": 100}, checker=custom_check)
        results = bundle.check_all({"value": 50})
        assert results[0].passed is True

    def test_check_all_with_failing_checker(self):
        from mas.runtime.plugins.guard_bundle import GuardBundle, GuardCheck
        def fail_check(config, ctx):
            return GuardCheck(guard_name="fail", passed=False, reason="nope")
        bundle = GuardBundle(bundle_id="test")
        bundle.add_guard("fail", {}, checker=fail_check)
        results = bundle.check_all()
        assert results[0].passed is False

    def test_to_dict(self):
        from mas.runtime.plugins.guard_bundle import GuardBundle
        bundle = GuardBundle.oc_standard()
        d = bundle.to_dict()
        assert d["bundle_id"] == "oc-standard"
        assert d["guard_count"] == 4

    def test_remove_guard(self):
        from mas.runtime.plugins.guard_bundle import GuardBundle
        bundle = GuardBundle(bundle_id="test")
        bundle.add_guard("a", {})
        bundle.add_guard("b", {})
        bundle.remove_guard("a")
        assert "a" not in bundle.guards


# ===================================================================
# G5: CLI channel adapter
# ===================================================================


class TestCLIChannelAdapter:
    """G5: CLI adapter routes through gateway."""

    def test_send_routes_through_gateway(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        from mas.runtime.plugins.channel_adapters import CLIChannelAdapter

        responses = []
        def handler(agent_id, task, session_id):
            responses.append(task)
            return "ok"

        gw = LocalGateway(agent_handler=handler)
        gw.register_agent("agent1", {})
        gw.start_agent("agent1")
        cli = CLIChannelAdapter(gateway=gw)
        result = cli.send("hello")
        assert result["response"] == "ok"
        assert len(responses) == 1

    def test_session_count_increments(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        from mas.runtime.plugins.channel_adapters import CLIChannelAdapter
        gw = LocalGateway(agent_handler=lambda a, t, s: "ok")
        gw.register_agent("agent1", {})
        gw.start_agent("agent1")
        cli = CLIChannelAdapter(gateway=gw)
        cli.send("msg1")
        cli.send("msg2")
        assert cli.session_count == 2


# ===================================================================
# G6: Cron executor
# ===================================================================


class TestCronExecutor:
    """G6: Tick-based cron executor."""

    def test_parse_interval_every_5_min(self):
        from mas.runtime.plugins.channel_adapters import CronExecutor
        assert CronExecutor._parse_interval("*/5 * * * *") == 300

    def test_parse_interval_hourly(self):
        from mas.runtime.plugins.channel_adapters import CronExecutor
        assert CronExecutor._parse_interval("0 * * * *") == 3600

    def test_parse_interval_daily(self):
        from mas.runtime.plugins.channel_adapters import CronExecutor
        assert CronExecutor._parse_interval("0 0 * * *") == 86400

    def test_parse_interval_invalid(self):
        from mas.runtime.plugins.channel_adapters import CronExecutor
        assert CronExecutor._parse_interval("invalid") == 0

    def test_tick_executes_due_tasks(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        from mas.runtime.plugins.channel_adapters import CronExecutor

        gw = LocalGateway()
        gw.register_agent("agent1", {})
        tid = gw.schedule_task("agent1", "*/1 * * * *", "heartbeat")

        executed = []
        def handler(agent_id, task, task_id):
            executed.append(task)
            return "done"

        cron = CronExecutor(gateway=gw, task_handler=handler)
        results = cron.tick()
        assert len(results) == 1
        assert results[0]["status"] == "completed"
        assert len(executed) == 1

    def test_execution_log(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        from mas.runtime.plugins.channel_adapters import CronExecutor
        gw = LocalGateway()
        gw.register_agent("a1", {})
        gw.schedule_task("a1", "*/1 * * * *", "check")
        cron = CronExecutor(gateway=gw)
        cron.tick()
        assert len(cron.execution_log) == 1

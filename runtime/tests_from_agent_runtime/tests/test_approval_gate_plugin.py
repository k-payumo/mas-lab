"""Tests for approval gate plugin."""
from __future__ import annotations

import json

import pytest


# Check if approval_gate plugin is available
try:
    from mas.runtime.plugins.approval_gate import ApprovalGatePlugin, ApprovalRule
    HAS_APPROVAL_GATE = True
except ImportError:
    HAS_APPROVAL_GATE = False


@pytest.mark.skipif(not HAS_APPROVAL_GATE, reason="mas.runtime.plugins.approval_gate not available")
class TestApprovalRule:
    """Test ApprovalRule condition matching."""

    def test_always(self):
        from mas.runtime.plugins.approval_gate import ApprovalRule
        rule = ApprovalRule("always")
        assert rule.matches({"tool_name": "anything"})

    def test_tool_eq(self):
        from mas.runtime.plugins.approval_gate import ApprovalRule
        rule = ApprovalRule("tool == delete_resource")
        assert rule.matches({"tool_name": "delete_resource"})
        assert not rule.matches({"tool_name": "read_resource"})

    def test_tool_eq_quoted(self):
        from mas.runtime.plugins.approval_gate import ApprovalRule
        rule = ApprovalRule("tool == 'delete_resource'")
        assert rule.matches({"tool_name": "delete_resource"})

    def test_tool_in(self):
        from mas.runtime.plugins.approval_gate import ApprovalRule
        rule = ApprovalRule("tool in [delete, drop, truncate]")
        assert rule.matches({"tool_name": "delete"})
        assert rule.matches({"tool_name": "drop"})
        assert not rule.matches({"tool_name": "read"})

    def test_cost_gt(self):
        from mas.runtime.plugins.approval_gate import ApprovalRule
        rule = ApprovalRule("cost > 1200")
        assert rule.matches({"cost": 1500})
        assert rule.matches({"cost": "1500.50"})
        assert not rule.matches({"cost": 1200})
        assert not rule.matches({"cost": 100})
        assert not rule.matches({})

    def test_pattern(self):
        from mas.runtime.plugins.approval_gate import ApprovalRule
        rule = ApprovalRule("pattern: rm -rf")
        assert rule.matches({"arguments": {"cmd": "rm -rf /tmp"}})
        assert not rule.matches({"arguments": {"cmd": "ls /tmp"}})

    def test_unknown_condition(self):
        from mas.runtime.plugins.approval_gate import ApprovalRule
        rule = ApprovalRule("foo bar baz")
        assert not rule.matches({"tool_name": "anything"})


@pytest.mark.skipif(not HAS_APPROVAL_GATE, reason="mas.runtime.plugins.approval_gate not available")
class TestApprovalGatePlugin:
    """Test the approval gate plugin hooks and behavior."""

    def test_no_rules_passes_through(self):
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(rules=[])
        data = {"tool_name": "dangerous", "arguments": {}}
        result = plugin.on_pre_tool_call(data)
        assert result.get("blocked") is not True

    def test_non_dict_data_passes_through(self):
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(rules=[{"condition": "always", "message": "Block all"}])
        assert plugin.on_pre_tool_call("string-data") == "string-data"
        assert plugin.on_pre_tool_call(None) is None

    def test_matching_rule_blocks_on_denial(self):
        """When a rule matches and user denies, tool call is blocked."""
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(
            rules=[{"condition": "tool == delete", "message": "Destructive!"}],
            mode="interactive",
        )
        # Monkey-patch to simulate denial
        plugin._request_approval = lambda rule, action: False
        data = {"tool_name": "delete", "arguments": {}}
        result = plugin.on_pre_tool_call(data)
        assert result["blocked"] is True
        assert "Destructive!" in result["blocked_reason"]

    def test_matching_rule_proceeds_on_approval(self):
        """When a rule matches and user approves, tool call proceeds."""
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(
            rules=[{"condition": "tool == delete", "message": "Destructive!"}],
        )
        # Monkey-patch to simulate approval
        plugin._request_approval = lambda rule, action: True
        data = {"tool_name": "delete", "arguments": {}}
        result = plugin.on_pre_tool_call(data)
        assert result.get("blocked") is not True

    def test_non_matching_rule_passes(self):
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(
            rules=[{"condition": "tool == delete", "message": "Block delete"}],
        )
        data = {"tool_name": "read", "arguments": {}}
        result = plugin.on_pre_tool_call(data)
        assert result.get("blocked") is not True

    def test_cost_threshold_rule(self):
        """Trip planner 1200 USD rule."""
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(
            rules=[{"condition": "cost > 1200", "message": "Plan exceeds $1200"}],
        )
        plugin._request_approval = lambda rule, action: False

        data = {"tool_name": "submit_plan", "arguments": {"cost": 1500}}
        result = plugin.on_pre_tool_call(data)
        assert result["blocked"] is True

        data_ok = {"tool_name": "submit_plan", "arguments": {"cost": 800}}
        result_ok = plugin.on_pre_tool_call(data_ok)
        assert result_ok.get("blocked") is not True

    def test_check_rules_api(self):
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(
            rules=[
                {"condition": "tool == delete", "message": "Destructive"},
                {"condition": "cost > 1000", "message": "Expensive"},
            ],
        )
        assert plugin.check_rules({"tool_name": "read"}) is None
        rule = plugin.check_rules({"tool_name": "delete"})
        assert rule is not None
        assert "Destructive" in rule.message

    def test_add_rule_at_runtime(self):
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin
        plugin = ApprovalGatePlugin(rules=[])
        assert len(plugin.rules) == 0
        plugin.add_rule("tool == danger", "Watch out!")
        assert len(plugin.rules) == 1
        assert plugin.check_rules({"tool_name": "danger"}) is not None

    def test_signal_file_mode_write_request(self, tmp_path):
        """signal_file mode writes a request JSON."""
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin, ApprovalRule
        plugin = ApprovalGatePlugin(
            rules=[{"condition": "always", "message": "Approval needed"}],
            mode="signal_file",
            timeout=1,  # 1 second timeout
            signal_dir=str(tmp_path),
        )
        rule = ApprovalRule("always", "Test")

        # No response file → should timeout and return False
        result = plugin._request_signal_file(rule, {"tool_name": "test"})
        assert result is False

        # Check that request file was cleaned up
        req_file = tmp_path / "approval_request.json"
        assert not req_file.exists()  # cleaned up after timeout

    def test_signal_file_mode_approval(self, tmp_path):
        """signal_file mode reads approval response."""
        import threading
        from mas.runtime.plugins.approval_gate import ApprovalGatePlugin, ApprovalRule

        plugin = ApprovalGatePlugin(
            rules=[],
            mode="signal_file",
            timeout=10,
            signal_dir=str(tmp_path),
        )
        rule = ApprovalRule("always", "Test")

        # Write response file in background after short delay
        def write_response():
            import time
            time.sleep(0.5)
            response = {"approved": True, "by": "test"}
            (tmp_path / "approval_response.json").write_text(
                json.dumps(response), encoding="utf-8",
            )

        t = threading.Thread(target=write_response)
        t.start()

        result = plugin._request_signal_file(rule, {"tool_name": "test"})
        t.join()
        assert result is True

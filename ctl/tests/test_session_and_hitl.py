"""Tests for session CLI commands and approval gate plugin."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest


# Check if openclaw is available for session tests
try:
    import mas.library.openclaw
    HAS_OPENCLAW = True
except ImportError:
    HAS_OPENCLAW = False

# Check if approval_gate plugin is available
try:
    from mas.runtime.plugins.approval_gate import ApprovalGatePlugin, ApprovalRule
    HAS_APPROVAL_GATE = True
except ImportError:
    HAS_APPROVAL_GATE = False


# =====================================================================
# Session CLI tests
# =====================================================================

@pytest.mark.skipif(not HAS_OPENCLAW, reason="mas-library-openclaw not available")
class TestSessionCLI:
    """Test mas-ctl session CLI commands via Click test runner."""

    @pytest.fixture
    def state_dir(self, tmp_path):
        """Create a temporary state dir with session data.

        Layout must match FileWorkspace::

            agents/{agent_id}/sessions/{session_id}/messages.json
            agents/{agent_id}/sessions/sessions.json
        """
        sess_dir = tmp_path / "agents" / "test-agent" / "sessions" / "sess-001"
        sess_dir.mkdir(parents=True)

        # Create session messages file
        session = {
            "session_id": "sess-001",
            "agent_id": "test-agent",
            "messages": [
                {"role": "system", "content": "You are a test agent.", "ts": 1700000000.0},
                {"role": "user", "content": "Hello!", "ts": 1700000001.0},
                {"role": "assistant", "content": "Hi there!", "ts": 1700000002.0},
            ],
            "metadata": {},
            "created_at": 1700000000.0,
            "updated_at": 1700000002.0,
            "compaction_count": 0,
        }
        (sess_dir / "messages.json").write_text(
            json.dumps(session, indent=2), encoding="utf-8",
        )

        # Create index at sessions/ level
        index = {
            "sess-001": {
                "updated_at": 1700000002.0,
                "message_count": 3,
                "compaction_count": 0,
            }
        }
        (tmp_path / "agents" / "test-agent" / "sessions" / "sessions.json").write_text(
            json.dumps(index, indent=2), encoding="utf-8",
        )

        return tmp_path

    def test_list_agents(self, state_dir):
        """list without agent_id discovers agents."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["list", "--state-dir", str(state_dir)])
        assert result.exit_code == 0
        assert "test-agent" in result.output

    def test_list_sessions(self, state_dir):
        """list with agent_id shows sessions."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["list", "test-agent", "--state-dir", str(state_dir)])
        assert result.exit_code == 0
        assert "sess-001" in result.output
        assert "3" in result.output  # message count

    def test_list_sessions_json(self, state_dir):
        """list --json-output produces valid JSON."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["list", "test-agent", "--state-dir", str(state_dir), "--json-output"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "sess-001" in data

    def test_show_session(self, state_dir):
        """show displays the transcript."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["show", "test-agent", "sess-001", "--state-dir", str(state_dir)])
        assert result.exit_code == 0
        assert "Hello!" in result.output
        assert "Hi there!" in result.output

    def test_show_session_last_n(self, state_dir):
        """show --last 1 shows only the last message."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["show", "test-agent", "sess-001", "--state-dir", str(state_dir), "--last", "1"])
        assert result.exit_code == 0
        assert "Hi there!" in result.output
        assert "showing last 1" in result.output

    def test_show_json(self, state_dir):
        """show --json-output produces valid JSON."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["show", "test-agent", "sess-001", "--state-dir", str(state_dir), "--json-output"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["message_count"] == 3
        assert len(data["messages"]) == 3

    def test_delete_session(self, state_dir):
        """delete removes the session."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["delete", "test-agent", "sess-001", "--state-dir", str(state_dir), "-y"])
        assert result.exit_code == 0
        assert "Deleted" in result.output

    def test_delete_nonexistent(self, state_dir):
        """delete reports error for missing session."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["delete", "test-agent", "nonexistent", "--state-dir", str(state_dir), "-y"])
        assert result.exit_code == 1

    def test_export_json(self, state_dir):
        """export --format json writes valid JSON."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["export", "test-agent", "sess-001", "--state-dir", str(state_dir), "--format", "json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "messages" in data

    def test_export_markdown(self, state_dir):
        """export --format markdown produces readable markdown."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["export", "test-agent", "sess-001", "--state-dir", str(state_dir), "--format", "markdown"])
        assert result.exit_code == 0
        assert "# Session: sess-001" in result.output
        assert "### User" in result.output
        assert "Hello!" in result.output

    def test_export_to_file(self, state_dir, tmp_path):
        """export -o writes to file."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        out_file = tmp_path / "export.json"
        runner = CliRunner()
        result = runner.invoke(group, [
            "export", "test-agent", "sess-001",
            "--state-dir", str(state_dir),
            "-o", str(out_file),
        ])
        assert result.exit_code == 0
        assert out_file.exists()
        data = json.loads(out_file.read_text())
        assert len(data["messages"]) == 3

    def test_list_no_state_dir(self, tmp_path):
        """list reports error when state dir doesn't exist."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["list", "--state-dir", str(tmp_path / "nonexistent")])
        assert result.exit_code == 1

    def test_list_empty(self, tmp_path):
        """list reports empty when no agents found."""
        from click.testing import CliRunner
        from mas.ctl.cli.commands.session import group

        runner = CliRunner()
        result = runner.invoke(group, ["list", "--state-dir", str(tmp_path)])
        assert result.exit_code == 0
        assert "No agent sessions" in result.output


# =====================================================================
# ApprovalGatePlugin tests
# =====================================================================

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


# =====================================================================
# Integration: CLI main app includes session
# =====================================================================

class TestCLIIntegration:

    def test_session_group_registered(self):
        """session command is registered in the main CLI."""
        from mas.ctl.cli import app
        commands = {c for c in app.commands}
        assert "session" in commands

    def test_run_mas_has_session_id_option(self):
        """run-mas command has --session-id option."""
        from mas.ctl.cli.commands.run import run_mas
        param_names = {p.name for p in run_mas.params}
        assert "session_id" in param_names

    def test_run_mas_has_interactive_option(self):
        """run-mas command has --interactive flag."""
        from mas.ctl.cli.commands.run import run_mas
        param_names = {p.name for p in run_mas.params}
        assert "interactive" in param_names

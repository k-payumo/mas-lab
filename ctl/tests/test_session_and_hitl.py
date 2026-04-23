"""Tests for CLI integration (session group registration, etc.)."""
from __future__ import annotations

import pytest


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

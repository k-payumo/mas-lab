
import sys
import os

# Adjust path to include src/
# Assuming this file is in agent-runtime/tests/
# We need to add agent-runtime/src to sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
src_path = os.path.abspath(os.path.join(current_dir, "../src"))
sys.path.insert(0, src_path)

import pytest
from unittest.mock import MagicMock
from mas.runtime.runtime import AgentRuntime
from mas.runtime.plugins.dp_react import ReactDP
from mas.runtime.plugins.dp_plan_execute import PlanExecuteDP
from mas.runtime.plugins.dp_tree_of_thoughts import TreeOfThoughtsDP
from mas.runtime.control import FileBasedControlPlane
from mas.runtime.observability import EventRecorder, MiddlewareChain
from mas.runtime.plugins._mcp_client import MCPClient

class TestRuntimeIntegration:
    """Integration tests for AgentRuntime configuration and DP loading."""

    def test_load_react_dp(self):
        """Test loading ReactDP from config."""
        config = {"pattern_framework": "react"}
        runtime = self._create_runtime(config)
        assert isinstance(runtime.pattern, ReactDP)

    def test_load_planner_dp(self):
        """Test loading PlanExecuteDP from config."""
        config = {"pattern_framework": "plan_execute"}
        runtime = self._create_runtime(config)
        assert isinstance(runtime.pattern, PlanExecuteDP)

    def test_load_tot_dp(self):
        """Test loading TreeOfThoughtsDP from config."""
        config = {"pattern_framework": "tot"}
        runtime = self._create_runtime(config)
        assert isinstance(runtime.pattern, TreeOfThoughtsDP)

    def test_default_dp(self):
        """Test default: no pattern registered when config has no pattern_framework."""
        config = {}
        runtime = self._create_runtime(config)
        assert runtime.pattern is None

    def test_invalid_dp(self):
        """Test invalid DP raises ValueError."""
        config = {"pattern_framework": "invalid_pattern_name"}
        with pytest.raises(ValueError):
            self._create_runtime(config)

    def _create_runtime(self, config):
        """Helper to create AgentRuntime instance with mocks."""
        runtime = AgentRuntime(
            agent_id="test-agent",
            config=config,
            recorder=MagicMock(spec=EventRecorder),
            middleware=MagicMock(spec=MiddlewareChain),
            control=MagicMock(spec=FileBasedControlPlane),
        )
        # Register MCP plugin to satisfy provider requirements (Tool/Prompt/Memory)
        # Runtime is now agnostic, so we must manually inject capabilities
        from mas.runtime.plugins.mcp_plugin import MCPPlugin
        mcp_plugin = MCPPlugin(mcp_client=MagicMock(spec=MCPClient))
        runtime.register_plugin(mcp_plugin)
        return runtime

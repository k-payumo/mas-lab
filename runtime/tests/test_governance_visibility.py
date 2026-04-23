"""Tests for L6 governance visibility: governance_checked and governance_denied events."""

import pytest

from mas.runtime.core import PluginRegistry
from mas.runtime.contracts.base import PolicyViolation


class MockRecorder:
    """Captures events emitted to the recorder."""
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


class MockAgent:
    """Agent with a wired recorder."""
    def __init__(self):
        self.recorder = MockRecorder()


class PassthroughPlugin:
    """Plugin that does nothing on blocking hooks — governance allows."""
    def on_pre_llm_call(self, data=None, **kw):
        return data


class DenyingPlugin:
    """Plugin that raises PolicyViolation on a blocking hook."""
    def on_pre_llm_call(self, data=None, **kw):
        raise PolicyViolation(
            contract_id="budget",
            reason="Token ceiling exceeded",
            details={"remaining": 0, "requested": 500},
        )


class ErrorPlugin:
    """Plugin that raises a generic (non-governance) error."""
    def on_pre_llm_call(self, data=None, **kw):
        raise RuntimeError("LLM backend unreachable")


# ── governance_checked tests ────────────────────────────────────────────


class TestGovernanceChecked:
    def test_governance_checked_emitted_on_blocking_hook(self):
        """When a blocking hook passes without denial, governance_checked is emitted."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        registry.register_plugin(PassthroughPlugin(), "passthrough", priority=10)

        registry.execute_hooks("pre_llm_call", data={"messages": []})

        events = [e for e in agent.recorder.events if e["kind"] == "governance_checked"]
        assert len(events) == 1
        assert events[0]["hook"] == "pre_llm_call"
        assert events[0]["outcome"] == "allowed"
        assert events[0]["checks_passed"] >= 1

    def test_governance_checked_not_emitted_on_nonblocking_hook(self):
        """Non-blocking hooks should NOT emit governance_checked."""
        agent = MockAgent()
        registry = PluginRegistry(agent)

        class PostPlugin:
            def on_post_execution(self, data=None, **kw):
                return data

        registry.register_plugin(PostPlugin(), "post", priority=10)
        registry.execute_hooks("post_execution", data={})

        events = [e for e in agent.recorder.events if e["kind"] == "governance_checked"]
        assert len(events) == 0

    def test_governance_checked_not_emitted_when_no_hooks(self):
        """No hooks → no governance_checked event (early return)."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        registry.execute_hooks("pre_llm_call", data={})

        assert len(agent.recorder.events) == 0

    def test_governance_checked_counts_multiple_plugins(self):
        """checks_passed should reflect the number of hook implementations."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        registry.register_plugin(PassthroughPlugin(), "p1", priority=10)
        registry.register_plugin(PassthroughPlugin(), "p2", priority=20)

        registry.execute_hooks("pre_llm_call", data={"messages": []})

        events = [e for e in agent.recorder.events if e["kind"] == "governance_checked"]
        assert len(events) == 1
        assert events[0]["checks_passed"] == 2


# ── governance_denied tests ─────────────────────────────────────────────


class TestGovernanceDenied:
    def test_governance_denied_on_policy_violation(self):
        """PolicyViolation should emit governance_denied, not hook_error."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        registry.register_plugin(DenyingPlugin(), "denier", priority=10)

        with pytest.raises(PolicyViolation):
            registry.execute_hooks("pre_llm_call", data={"messages": []})

        denied = [e for e in agent.recorder.events if e["kind"] == "governance_denied"]
        errors = [e for e in agent.recorder.events if e["kind"] == "hook_error"]
        assert len(denied) == 1
        assert len(errors) == 0  # Should NOT emit hook_error for denials
        assert denied[0]["contract_id"] == "budget"
        assert "Token ceiling" in denied[0]["reason"]
        assert denied[0]["details"]["remaining"] == 0

    def test_hook_error_on_generic_exception(self):
        """Non-PolicyViolation errors should emit hook_error, not governance_denied."""
        agent = MockAgent()
        registry = PluginRegistry(agent)
        registry.register_plugin(ErrorPlugin(), "error", priority=10)

        with pytest.raises(RuntimeError):
            registry.execute_hooks("pre_llm_call", data={"messages": []})

        errors = [e for e in agent.recorder.events if e["kind"] == "hook_error"]
        denied = [e for e in agent.recorder.events if e["kind"] == "governance_denied"]
        assert len(errors) == 1
        assert len(denied) == 0
        assert "unreachable" in errors[0]["error"]

    def test_governance_denied_not_emitted_without_recorder(self):
        """With no recorder wired, denial should still raise but not crash."""
        agent_no_recorder = type("Agent", (), {"recorder": None})()
        registry = PluginRegistry(agent_no_recorder)
        registry.register_plugin(DenyingPlugin(), "denier", priority=10)

        with pytest.raises(PolicyViolation):
            registry.execute_hooks("pre_llm_call", data={})
        # Should not crash — just no event emitted

    def test_denial_stops_chain(self):
        """A denial from the first plugin should prevent the second from firing."""
        agent = MockAgent()
        registry = PluginRegistry(agent)

        call_log = []

        class LogPlugin:
            def on_pre_llm_call(self, data=None, **kw):
                call_log.append("reached")
                return data

        registry.register_plugin(DenyingPlugin(), "denier", priority=10)
        registry.register_plugin(LogPlugin(), "logger", priority=20)

        with pytest.raises(PolicyViolation):
            registry.execute_hooks("pre_llm_call", data={})

        assert call_log == []  # Second plugin never fired
        # No governance_checked event either
        checked = [e for e in agent.recorder.events if e["kind"] == "governance_checked"]
        assert len(checked) == 0

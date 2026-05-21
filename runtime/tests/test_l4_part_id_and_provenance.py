"""Tests for L4 part_id and context_part_contributed event wiring."""

import pytest

from mas.runtime.core.base_agent import BaseAgent
from mas.runtime.core.plugin_registry import PluginRegistry
from mas.runtime.contracts.context_contract import (
    ContextContract,
    ContextPart,
    ContextPlacement,
)
from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin


# ── Helpers ──────────────────────────────────────────────────────────────


class _Recorder:
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


class _Agent(BaseAgent):
    def __init__(self, recorder=None):
        super().__init__(agent_id="l4-agent", recorder=recorder)


class _TwoPartProvider(ContextContract):
    """Provider that contributes two context parts."""
    def collect_context(self, request=None):
        return [
            ContextPart(
                content="First part",
                placement=ContextPlacement.SYSTEM_HEADER,
                source="test",
                section_id="test/first",
                priority=5,
            ),
            ContextPart(
                content="Second part",
                placement=ContextPlacement.SYSTEM_BODY,
                source="test",
                section_id="test/second",
                priority=60,
            ),
        ]


# ══════════════════════════════════════════════════════════════════════════
# part_id tests
# ══════════════════════════════════════════════════════════════════════════


class TestPartId:
    def test_part_id_auto_generated(self):
        """Each ContextPart should have a unique auto-generated part_id."""
        p1 = ContextPart(content="a")
        p2 = ContextPart(content="b")
        assert p1.part_id
        assert p2.part_id
        assert p1.part_id != p2.part_id

    def test_part_id_is_uuid_format(self):
        """part_id should be a valid UUID string."""
        import uuid
        p = ContextPart(content="test")
        # Should not raise
        uuid.UUID(p.part_id)

    def test_part_id_in_observability_dict(self):
        """to_observability_dict should include part_id."""
        p = ContextPart(content="test", source="check")
        obs = p.to_observability_dict()
        assert "part_id" in obs
        assert obs["part_id"] == p.part_id

    def test_part_id_stable_across_serialization(self):
        """part_id should be the same before and after to_observability_dict."""
        p = ContextPart(content="test")
        pid = p.part_id
        obs = p.to_observability_dict()
        assert obs["part_id"] == pid

    def test_part_id_on_convenience_constructors(self):
        """Convenience constructors (.system(), .memory(), etc.) should have part_id."""
        p1 = ContextPart.system(content="header", source="test")
        p2 = ContextPart.memory(content="recall", section_id="mem/1")
        assert p1.part_id
        assert p2.part_id
        assert p1.part_id != p2.part_id


# ══════════════════════════════════════════════════════════════════════════
# context_part_contributed event wiring tests
# ══════════════════════════════════════════════════════════════════════════


class TestContextPartContributed:
    def _build_pipeline(self):
        """Build assembler pipeline with recorder."""
        recorder = _Recorder()
        agent = _Agent(recorder=recorder)
        agent.registry.register_plugin(
            _TwoPartProvider(), name="provider", priority=10
        )
        agent.registry.register_plugin(
            ContextAssemblerPlugin(emit_segments=True), name="assembler", priority=30
        )
        return agent, recorder

    def test_events_emitted_per_part(self):
        """Each retained part should produce a context_part_contributed event."""
        agent, recorder = self._build_pipeline()

        hook_data = {"messages": [{"role": "user", "content": "hi"}]}
        agent.registry.execute_hooks("pre_llm_call", hook_data)

        contribs = [e for e in recorder.events if e["kind"] == "context_part_contributed"]
        assert len(contribs) == 2

    def test_events_carry_part_id(self):
        """Each context_part_contributed event should carry a non-empty part_id."""
        agent, recorder = self._build_pipeline()

        hook_data = {"messages": [{"role": "user", "content": "hi"}]}
        agent.registry.execute_hooks("pre_llm_call", hook_data)

        contribs = [e for e in recorder.events if e["kind"] == "context_part_contributed"]
        for event in contribs:
            assert event.get("part_id"), f"Missing part_id in {event}"

    def test_events_carry_source_and_section(self):
        """Events should carry source and section_id from the context part."""
        agent, recorder = self._build_pipeline()

        hook_data = {"messages": [{"role": "user", "content": "hi"}]}
        agent.registry.execute_hooks("pre_llm_call", hook_data)

        contribs = [e for e in recorder.events if e["kind"] == "context_part_contributed"]
        sources = {e["source"] for e in contribs}
        sections = {e["section_id"] for e in contribs}
        assert "test" in sources
        assert "test/first" in sections
        assert "test/second" in sections

    def test_events_mark_retained(self):
        """Retained parts should have retained=True."""
        agent, recorder = self._build_pipeline()

        hook_data = {"messages": [{"role": "user", "content": "hi"}]}
        agent.registry.execute_hooks("pre_llm_call", hook_data)

        contribs = [e for e in recorder.events if e["kind"] == "context_part_contributed"]
        for event in contribs:
            assert event["retained"] is True

    def test_evicted_parts_emitted(self):
        """Evicted parts should produce context_part_contributed with retained=False."""
        recorder = _Recorder()
        agent = _Agent(recorder=recorder)

        # Provider with many parts to trigger eviction
        class _BigProvider(ContextContract):
            def collect_context(self, request=None):
                return [
                    ContextPart(content="x" * 1000, source="big", section_id=f"big/{i}")
                    for i in range(20)
                ]

        agent.registry.register_plugin(
            _BigProvider(), name="big_provider", priority=10
        )
        # Very tight budget to force eviction
        agent.registry.register_plugin(
            ContextAssemblerPlugin(token_budget=100, emit_segments=True),
            name="assembler", priority=30,
        )

        hook_data = {"messages": [{"role": "user", "content": "hi"}]}
        agent.registry.execute_hooks("pre_llm_call", hook_data)

        contribs = [e for e in recorder.events if e["kind"] == "context_part_contributed"]
        retained = [e for e in contribs if e["retained"]]
        evicted = [e for e in contribs if not e["retained"]]

        # At least some parts should have been evicted given the tight budget
        assert len(evicted) > 0
        for e in evicted:
            assert e.get("eviction_reason") == "budget_exceeded"

    def test_no_events_without_recorder(self):
        """Without a recorder wired, assembly should still work (no crash)."""
        agent = _Agent(recorder=None)
        agent.registry.register_plugin(
            _TwoPartProvider(), name="provider", priority=10
        )
        agent.registry.register_plugin(
            ContextAssemblerPlugin(emit_segments=True), name="assembler", priority=30
        )

        hook_data = {"messages": [{"role": "user", "content": "hi"}]}
        # Should not crash
        result = agent.registry.execute_hooks("pre_llm_call", hook_data)
        assert result is not None

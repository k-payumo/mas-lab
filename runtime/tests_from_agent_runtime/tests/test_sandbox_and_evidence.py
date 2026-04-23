"""Tests for E1+E2 (InMemorySandboxExecutor + lifecycle), CP5, CP7, O7/D6, RA11, C6, O6."""

import pytest


# ===================================================================
# E1: InMemorySandboxExecutor
# ===================================================================


class TestInMemorySandboxBasic:
    """E1: Mock sandbox executor replaces Docker backend."""

    def test_create_with_default_policy(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        assert sb.get_policy().isolation.value == "COPILOT"

    def test_copilot_mode_allows_all_paths(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        assert sb.check_path("/etc/passwd", "read") is True
        assert sb.check_path("/tmp/foo", "write") is True

    def test_isolated_mode_blocks_commands(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        from mas.runtime.contracts.sandbox_contract import SandboxPolicy
        policy = SandboxPolicy.isolated("/workspace")
        sb = InMemorySandboxExecutor(policy=policy)
        sb.start()
        with pytest.raises(Exception):
            sb.check_command("rm -rf /")

    def test_overlay_mode_blocks_write_outside_writable(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        from mas.runtime.contracts.sandbox_contract import SandboxPolicy, SandboxViolation
        policy = SandboxPolicy.overlay("/workspace", "/workspace/tmp")
        sb = InMemorySandboxExecutor(policy=policy)
        sb.start()
        with pytest.raises(SandboxViolation):
            sb.check_path("/workspace/src/main.py", "write")

    def test_virtual_fs_write_read(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.write_file("/tmp/test.txt", "hello world")
        assert sb.read_file("/tmp/test.txt") == "hello world"

    def test_virtual_fs_read_missing(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        assert sb.read_file("/nonexistent") is None

    def test_command_execution_via_handler(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor(command_handler=lambda c: f"output:{c}")
        sb.start()
        result = sb.execute_command("echo hello")
        assert result == "output:echo hello"

    def test_network_check_with_egress_allow(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        from mas.runtime.contracts.sandbox_contract import SandboxPolicy, EgressRule
        policy = SandboxPolicy(
            egress_allow=[EgressRule(host="api.github.com", port=443)]
        )
        sb = InMemorySandboxExecutor(policy=policy)
        sb.start()
        assert sb.check_network("api.github.com", 443) is True

    def test_network_check_denied(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        from mas.runtime.contracts.sandbox_contract import SandboxPolicy, EgressRule
        policy = SandboxPolicy(
            egress_allow=[EgressRule(host="api.github.com", port=443)],
            on_violation="deny",
        )
        sb = InMemorySandboxExecutor(policy=policy)
        sb.start()
        assert sb.check_network("evil.com", 80) is False

    def test_event_log_records_checks(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.check_path("/foo")
        sb.check_command("ls")
        events = sb.event_log
        types = [e.event_type for e in events]
        assert "path_check" in types
        assert "cmd_check" in types


# ===================================================================
# E2: Sandbox lifecycle phases
# ===================================================================


class TestSandboxLifecycle:
    """E2: Sandbox lifecycle as first-class state."""

    def test_initial_phase_is_ready(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        assert sb.phase.value == "ready"

    def test_start_transitions_to_running(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        assert sb.phase.value == "running"

    def test_pause_transitions_to_paused(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.pause()
        assert sb.phase.value == "paused"

    def test_resume_transitions_back_to_running(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.pause()
        sb.resume()
        assert sb.phase.value == "running"

    def test_stop_from_running(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.stop()
        assert sb.phase.value == "stopped"

    def test_stop_from_paused(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.pause()
        sb.stop()
        assert sb.phase.value == "stopped"

    def test_destroy_from_stopped(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.stop()
        sb.destroy()
        assert sb.phase.value == "destroyed"

    def test_invalid_transition_raises(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        with pytest.raises(RuntimeError, match="Invalid sandbox transition"):
            sb.destroy()  # running → destroyed not valid

    def test_lifecycle_summary(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.pause()
        sb.resume()
        sb.stop()
        summary = sb.lifecycle_summary()
        assert summary["current_phase"] == "stopped"
        assert summary["transition_count"] >= 4  # created→ready, ready→running, running→paused, paused→running, running→stopped

    def test_destroy_clears_fs(self):
        from mas.runtime.plugins.sandbox_executor import InMemorySandboxExecutor
        sb = InMemorySandboxExecutor()
        sb.start()
        sb.write_file("/tmp/a", "data")
        sb.stop()
        sb.destroy()
        assert sb.lifecycle_summary()["fs_file_count"] == 0

    def test_sandbox_phase_enum_values(self):
        from mas.runtime.plugins.sandbox_executor import SandboxPhase
        assert SandboxPhase.CREATED.value == "created"
        assert SandboxPhase.READY.value == "ready"
        assert SandboxPhase.RUNNING.value == "running"
        assert SandboxPhase.PAUSED.value == "paused"
        assert SandboxPhase.STOPPED.value == "stopped"
        assert SandboxPhase.DESTROYED.value == "destroyed"


# ===================================================================
# CP5: Typed dispatch decisions
# ===================================================================


class TestTypedDispatchDecisions:
    """CP5: ArrivalPolicy enforcement emits typed dispatch decisions."""

    def test_dispatch_decision_structure(self):
        """Dispatch outcome has standard evidence fields."""
        from mas.runtime.plugins.local_gateway import LocalGateway
        from mas.runtime.contracts.gateway_contract import ArrivalPolicy

        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.set_arrival_policy("agent1", ArrivalPolicy.REJECT)

        decision = gw.evaluate_dispatch("agent1", "user1", "session1")
        assert "outcome" in decision
        assert "policy" in decision
        assert decision["policy"] == "reject"

    def test_dispatch_queued_outcome(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        decision = gw.evaluate_dispatch("agent1", "user1", "session1")
        assert decision["outcome"] == "accepted"
        assert decision["policy"] == "queue"

    def test_dispatch_reject_outcome(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        from mas.runtime.contracts.gateway_contract import ArrivalPolicy
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.set_arrival_policy("agent1", ArrivalPolicy.REJECT)
        gw.start_agent("agent1")
        # Simulate an active session
        gw._agents["agent1"].session_count = 1
        decision = gw.evaluate_dispatch("agent1", "user1", "new_session")
        assert decision["outcome"] == "rejected"

    def test_dispatch_log_accumulates(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        gw.evaluate_dispatch("agent1", "u1", "s1")
        gw.evaluate_dispatch("agent1", "u2", "s2")
        assert len(gw.dispatch_log) == 2


# ===================================================================
# CP7: Session identity linking
# ===================================================================


class TestSessionIdentityLinking:
    """CP7: Stable session identity for policy evaluation."""

    def test_session_key_is_stable(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        b1 = gw.bind_session("http", "ch1", "user1", "agent1")
        b2 = gw.bind_session("http", "ch1", "user1", "agent1")
        assert b1.session_id == b2.session_id

    def test_session_key_includes_identity(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        b = gw.bind_session("http", "ch1", "user1", "agent1")
        # session_key should contain user identity info
        assert b.session_key is not None
        assert "user1" in b.session_key

    def test_session_key_differs_per_user(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        b1 = gw.bind_session("http", "ch1", "user1", "agent1")
        b2 = gw.bind_session("http", "ch1", "user2", "agent1")
        assert b1.session_key != b2.session_key

    def test_session_resolves_by_key(self):
        from mas.runtime.plugins.local_gateway import LocalGateway
        gw = LocalGateway()
        gw.register_agent("agent1", {})
        b = gw.bind_session("http", "ch1", "user1", "agent1")
        resolved = gw.resolve_by_session_key(b.session_key)
        assert resolved is not None
        assert resolved.session_id == b.session_id


# ===================================================================
# O7/D6: Causal event linkage
# ===================================================================


class TestCausalEventLinkage:
    """O7/D6: Trace events carry causal linkage fields."""

    def test_trace_event_accepts_cause_id(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(
            kind=TraceEventKind.TOOL_CALL_START,
            data={"tool": "calc"},
            cause_id="evt_001",
        )
        assert e.cause_id == "evt_001"

    def test_trace_event_serializes_cause_id(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(
            kind=TraceEventKind.TOOL_CALL_START,
            data={"tool": "calc"},
            cause_id="evt_001",
        )
        d = e.to_dict()
        assert d["cause_id"] == "evt_001"

    def test_trace_event_deserializes_cause_id(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        data = {
            "kind": "tool_call_start",
            "data": {"tool": "calc"},
            "cause_id": "evt_001",
            "event_id": "evt_002",
        }
        e = TraceEvent.from_dict(data)
        assert e.cause_id == "evt_001"

    def test_trace_event_has_event_id(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(kind=TraceEventKind.TOOL_CALL_START, data={})
        assert e.event_id is not None
        assert len(e.event_id) > 0

    def test_causal_chain_linkage(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e1 = TraceEvent(kind=TraceEventKind.TOOL_CALL_START, data={"tool": "search"})
        e2 = TraceEvent(
            kind=TraceEventKind.TOOL_CALL_END,
            data={"result": "found"},
            cause_id=e1.event_id,
        )
        e3 = TraceEvent(
            kind=TraceEventKind.LLM_CALL_START,
            data={"model": "gpt-4"},
            cause_id=e2.event_id,
        )
        assert e2.cause_id == e1.event_id
        assert e3.cause_id == e2.event_id


# ===================================================================
# RA11: Steering and streaming semantics
# ===================================================================


class TestSteeringStreamingSemantics:
    """RA11: Explicit steer/stream events in evidence model."""

    def test_steer_event_kind_exists(self):
        from mas.runtime.plugins.execution_trace import TraceEventKind
        assert TraceEventKind.STEER == "steer"

    def test_stream_event_kind_exists(self):
        from mas.runtime.plugins.execution_trace import TraceEventKind
        assert TraceEventKind.STREAM_CHUNK == "stream_chunk"

    def test_steer_event_with_metadata(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(
            kind=TraceEventKind.STEER,
            data={"action": "redirect", "target_agent": "sre"},
            metadata={"reason": "escalation", "policy": "auto"},
        )
        d = e.to_dict()
        assert d["kind"] == "steer"
        assert d["metadata"]["reason"] == "escalation"

    def test_stream_chunk_event(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(
            kind=TraceEventKind.STREAM_CHUNK,
            data={"chunk_index": 3, "bytes": 256},
            metadata={"model": "gpt-4", "stream_id": "s1"},
        )
        d = e.to_dict()
        assert d["kind"] == "stream_chunk"
        assert d["data"]["chunk_index"] == 3


# ===================================================================
# C6: Compaction safeguard with retry + quality
# ===================================================================


class TestCompactionSafeguard:
    """C6: Compaction quality validation and retry policy."""

    def test_compaction_metadata_has_quality_score(self):
        from mas.runtime.plugins.memory._compactors import CompactionMetadata
        meta = CompactionMetadata(
            total_messages=10,
            compressed_count=8,
            verbatim_count=2,
            chunks_created=3,
            tokens_before=5000,
            tokens_after=2000,
            quality_score=0.85,
        )
        assert meta.quality_score == 0.85

    def test_compaction_metadata_retry_info(self):
        from mas.runtime.plugins.memory._compactors import CompactionMetadata
        meta = CompactionMetadata(
            total_messages=10,
            compressed_count=8,
            verbatim_count=2,
            chunks_created=3,
            tokens_before=5000,
            tokens_after=2000,
            retry_count=2,
            retry_reason="quality_below_threshold",
        )
        assert meta.retry_count == 2
        assert meta.retry_reason == "quality_below_threshold"

    def test_compaction_quality_below_threshold(self):
        from mas.runtime.plugins.memory._compactors import CompactionMetadata
        meta = CompactionMetadata(
            total_messages=10,
            compressed_count=8,
            verbatim_count=2,
            chunks_created=3,
            tokens_before=5000,
            tokens_after=4900,
            quality_score=0.15,
        )
        # Compression ratio is poor
        assert meta.tokens_after / meta.tokens_before > 0.9


# ===================================================================
# O6: Recorder routing metadata
# ===================================================================


class TestRecorderRoutingMetadata:
    """O6: Evidence events carry routing metadata for sink selection."""

    def test_trace_event_accepts_routing_hint(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(
            kind=TraceEventKind.TOOL_CALL_START,
            data={"tool": "calc"},
            routing={"sink": "local", "sensitivity": "low"},
        )
        assert e.routing["sink"] == "local"

    def test_routing_serialized(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(
            kind=TraceEventKind.LLM_CALL_START,
            data={"model": "gpt-4"},
            routing={"sink": "specialist", "sensitivity": "high"},
        )
        d = e.to_dict()
        assert d["routing"]["sensitivity"] == "high"

    def test_routing_deserialized(self):
        from mas.runtime.plugins.execution_trace import TraceEvent
        data = {
            "kind": "tool_call_start",
            "data": {},
            "routing": {"sink": "platform", "sensitivity": "medium"},
        }
        e = TraceEvent.from_dict(data)
        assert e.routing is not None
        assert e.routing["sink"] == "platform"

    def test_default_routing_is_none(self):
        from mas.runtime.plugins.execution_trace import TraceEvent, TraceEventKind
        e = TraceEvent(kind=TraceEventKind.TOOL_CALL_START, data={})
        assert e.routing is None

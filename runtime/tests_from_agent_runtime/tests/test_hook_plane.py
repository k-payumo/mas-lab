"""Tests for HookPlane phase-ordered dispatch and HookDecision annotation threading.

Coverage:
- Phase bucket assignment (security / transform / observe)
- DENY gate: PolicyViolationError raised, subsequent buckets skipped
- ALLOW with no annotations: transformation runs normally
- ALLOW with annotations: merged into ctx.metadata["security_annotations"]
- Multiple SECURITY handlers: annotations merged, later overrides earlier
- None return from SECURITY handler: treated as implicit ALLOW, no annotations
- TRANSFORMATION reads security_annotations forwarded from SECURITY
- OBSERVABILITY fail-open: exceptions swallowed
- Unknown stage registration: ValueError
"""

import pytest

from mas.runtime.core.hook_plane import (
    HookContext,
    HookDecision,
    HookPlane,
    PolicyViolationError,
    _OBSERVABILITY_MIN,
    _SECURITY_MAX,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _plane() -> HookPlane:
    return HookPlane()


# ---------------------------------------------------------------------------
# Phase bucket assignment
# ---------------------------------------------------------------------------

class TestPhaseBucketAssignment:
    def test_phase_leq_security_max_goes_to_security(self):
        plane = _plane()
        seen = []

        def sec_handler(payload, ctx):
            seen.append("sec")

        plane.register("pre_input", sec_handler, phase=_SECURITY_MAX)
        plane.pre_input("x")
        assert seen == ["sec"]
        # Confirm it is NOT in transform or observe
        assert plane._transform["pre_input"] == []
        assert plane._observe["pre_input"] == []

    def test_phase_geq_observability_min_goes_to_observe(self):
        plane = _plane()
        seen = []

        def obs_handler(payload, ctx):
            seen.append("obs")

        plane.register("pre_input", obs_handler, phase=_OBSERVABILITY_MIN)
        plane.pre_input("x")
        assert seen == ["obs"]
        assert plane._transform["pre_input"] == []
        assert plane._security["pre_input"] == []

    def test_default_phase_50_goes_to_transform(self):
        plane = _plane()
        seen = []

        def xform(payload, ctx):
            seen.append("xform")

        plane.register("pre_input", xform)
        plane.pre_input("x")
        assert seen == ["xform"]
        assert plane._security["pre_input"] == []
        assert plane._observe["pre_input"] == []

    def test_unknown_stage_raises_value_error(self):
        plane = _plane()
        with pytest.raises(ValueError, match="Unknown hook stage"):
            plane.register("nonexistent_stage", lambda p, c: None)


# ---------------------------------------------------------------------------
# DENY gate
# ---------------------------------------------------------------------------

class TestDenyGate:
    def test_deny_raises_policy_violation_error(self):
        plane = _plane()

        def deny_all(payload, ctx):
            return HookDecision(allow=False, reason="forbidden")

        plane.register("pre_action", deny_all, phase=10)
        with pytest.raises(PolicyViolationError) as exc_info:
            plane.pre_action({"tool": "rm_rf"})

        assert "forbidden" in str(exc_info.value)
        assert exc_info.value.stage == "pre_action"

    def test_deny_skips_transformation(self):
        plane = _plane()
        transform_called = []

        plane.register("pre_action", lambda p, c: HookDecision(allow=False, reason="no"), phase=10)
        plane.register("pre_action", lambda p, c: transform_called.append(1) or p)

        with pytest.raises(PolicyViolationError):
            plane.pre_action({})

        assert transform_called == []

    def test_deny_skips_observability(self):
        plane = _plane()
        obs_called = []

        plane.register("pre_action", lambda p, c: HookDecision(allow=False, reason="no"), phase=10)
        plane.register("pre_action", lambda p, c: obs_called.append(1), phase=90)

        with pytest.raises(PolicyViolationError):
            plane.pre_action({})

        assert obs_called == []

    def test_deny_without_reason_uses_default_message(self):
        plane = _plane()
        plane.register("post_result", lambda p, c: HookDecision(allow=False), phase=5)
        with pytest.raises(PolicyViolationError, match="policy denied"):
            plane.post_result({})


# ---------------------------------------------------------------------------
# ALLOW — basic (no annotations)
# ---------------------------------------------------------------------------

class TestAllowNoAnnotations:
    def test_allow_decision_lets_transform_run(self):
        plane = _plane()
        results = []

        plane.register("pre_input", lambda p, c: HookDecision(allow=True), phase=10)
        plane.register("pre_input", lambda p, c: results.append("xform") or p)

        plane.pre_input("msg")
        assert results == ["xform"]

    def test_none_return_is_implicit_allow(self):
        plane = _plane()
        results = []

        plane.register("pre_input", lambda p, c: None, phase=10)  # implicit allow
        plane.register("pre_input", lambda p, c: results.append("xform") or p)

        plane.pre_input("msg")
        assert results == ["xform"]

    def test_allow_no_annotations_does_not_set_security_annotations_key(self):
        plane = _plane()
        received_ctx: list[HookContext] = []

        plane.register("pre_input", lambda p, c: HookDecision(allow=True), phase=10)

        def capture(payload, ctx):
            received_ctx.append(ctx)

        plane.register("pre_input", capture)
        plane.pre_input("x")

        assert len(received_ctx) == 1
        assert "security_annotations" not in received_ctx[0].metadata


# ---------------------------------------------------------------------------
# ALLOW + annotation threading
# ---------------------------------------------------------------------------

class TestAnnotationThreading:
    def test_annotations_forwarded_to_transformation(self):
        plane = _plane()
        received: list[dict] = []

        def rbac(payload, ctx):
            return HookDecision(allow=True, annotations={"roles": ["sre"], "user": "alice"})

        def prompt_augment(payload, ctx):
            received.append(dict(ctx.metadata.get("security_annotations", {})))
            return payload

        plane.register("pre_action", rbac, phase=5)
        plane.register("pre_action", prompt_augment, phase=30)
        plane.pre_action({"messages": []})

        assert len(received) == 1
        assert received[0]["roles"] == ["sre"]
        assert received[0]["user"] == "alice"

    def test_annotations_forwarded_to_observability(self):
        plane = _plane()
        obs_annots: list[dict] = []

        plane.register("pre_action", lambda p, c: HookDecision(allow=True, annotations={"x": 1}), phase=5)
        plane.register("pre_action", lambda p, c: obs_annots.append(
            dict(c.metadata.get("security_annotations", {}))
        ), phase=90)

        plane.pre_action({})
        assert obs_annots == [{"x": 1}]

    def test_multiple_security_handlers_annotations_merged(self):
        plane = _plane()
        received: list[dict] = []

        # Two SECURITY handlers each contribute annotations
        plane.register("pre_action", lambda p, c: HookDecision(allow=True, annotations={"a": 1, "shared": "first"}), phase=5)
        plane.register("pre_action", lambda p, c: HookDecision(allow=True, annotations={"b": 2, "shared": "second"}), phase=8)

        def capture(payload, ctx):
            received.append(dict(ctx.metadata.get("security_annotations", {})))

        plane.register("pre_action", capture, phase=30)
        plane.pre_action({})

        assert len(received) == 1
        assert received[0]["a"] == 1
        assert received[0]["b"] == 2
        # Later handler overrides earlier on collision
        assert received[0]["shared"] == "second"

    def test_empty_annotations_dict_still_not_set(self):
        """Empty annotations= should not pollute the context key."""
        plane = _plane()
        received: list[dict] = []

        plane.register("pre_action", lambda p, c: HookDecision(allow=True, annotations={}), phase=5)

        def capture(p, ctx):
            received.append(dict(ctx.metadata))

        plane.register("pre_action", capture, phase=30)
        plane.pre_action({})

        assert "security_annotations" not in received[0]

    def test_mix_annotating_and_non_annotating_security_handlers(self):
        plane = _plane()
        received: list[dict] = []

        # First: None (implicit allow, no annotations)
        plane.register("pre_action", lambda p, c: None, phase=3)
        # Second: explicit ALLOW with annotations
        plane.register("pre_action", lambda p, c: HookDecision(allow=True, annotations={"role": "user"}), phase=7)
        # Third: ALLOW with no annotations
        plane.register("pre_action", lambda p, c: HookDecision(allow=True), phase=9)

        def capture(p, ctx):
            received.append(dict(ctx.metadata.get("security_annotations", {})))

        plane.register("pre_action", capture, phase=30)
        plane.pre_action({})

        assert received == [{"role": "user"}]


# ---------------------------------------------------------------------------
# Payload chaining through TRANSFORMATION
# ---------------------------------------------------------------------------

class TestPayloadChaining:
    def test_transformation_chain_threads_payload(self):
        plane = _plane()

        plane.register("pre_input", lambda p, ctx: p + "_a")
        plane.register("pre_input", lambda p, ctx: p + "_b")
        plane.register("pre_input", lambda p, ctx: p + "_c")

        result = plane.pre_input("start")
        assert result == "start_a_b_c"

    def test_transformation_none_return_preserves_previous(self):
        plane = _plane()

        plane.register("pre_input", lambda p, ctx: p + "_x")
        plane.register("pre_input", lambda p, ctx: None)  # no return = keep current
        plane.register("pre_input", lambda p, ctx: p + "_y")

        result = plane.pre_input("v")
        assert result == "v_x_y"


# ---------------------------------------------------------------------------
# OBSERVABILITY fail-open
# ---------------------------------------------------------------------------

class TestObservabilityFailOpen:
    def test_observability_exception_is_swallowed(self):
        plane = _plane()

        def crashing_observer(payload, ctx):
            raise RuntimeError("observer exploded")

        plane.register("post_result", crashing_observer, phase=90)
        # Must not raise
        result = plane.post_result("data")
        assert result == "data"

    def test_observability_return_value_is_ignored(self):
        plane = _plane()

        plane.register("post_result", lambda p, ctx: "IGNORED", phase=90)
        result = plane.post_result("original")
        assert result == "original"


# ---------------------------------------------------------------------------
# Stage convenience wrappers
# ---------------------------------------------------------------------------

class TestStageWrappers:
    @pytest.mark.parametrize("method,stage", [
        ("pre_input", "pre_input"),
        ("pre_action", "pre_action"),
        ("post_result", "post_result"),
        ("read_state", "read_state"),
        ("write_state", "write_state"),
        ("check_control", "check_control"),
    ])
    def test_wrapper_fires_correct_stage(self, method, stage):
        plane = _plane()
        fired: list[str] = []

        plane.register(stage, lambda p, ctx: fired.append(ctx.stage))
        getattr(plane, method)("payload")

        assert fired == [stage]

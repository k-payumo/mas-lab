# LAYER: L2 — Hook Bus + Phase Scheduler  (OS analogue: Syscall Dispatch + VFS)
# -------------------------------------------------------------------
# Five hook stages (pre_input, pre_action, post_result, read/write_state,
# check_control) partition the output alphabet Λ of the Mealy machine:
# each output type in Λ is covered by exactly one stage.
#
# Phase ordering (enforced at runtime, not just in comments):
#   SECURITY      (TypeC, phase ≤ 19) → DENY gate, short-circuits on denial
#   TRANSFORMATION (TypeD, phase 20–79) → payload chaining, may read security
#                                          annotations via context.metadata
#   OBSERVABILITY  (TypeE, phase ≥ 80) → fail-open, read-only
#
# ALLOW / DENY gate + annotation threading:
#   DENY:  HookDecision(allow=False, reason=...) → PolicyViolationError raised
#          before any TRANSFORMATION or OBSERVABILITY handler runs.
#   ALLOW: HookDecision(allow=True, annotations={...}) → annotations from all
#          SECURITY handlers are merged and forwarded to TRANSFORMATION handlers
#          via context.metadata["security_annotations"].  This makes RBAC claims
#          composable with prompt augmentation without any shared global state.
#
# Design note: ``register()`` defaults to phase=50 (TRANSFORMATION) so that
# existing callers that omit the phase argument are unaffected.
#
# Reference: §16.1 (Layer 2) in formal_governance_and_ops.md
# -------------------------------------------------------------------
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Phase boundaries
# ---------------------------------------------------------------------------

_SECURITY_MAX: int = 19      # phase ≤ 19  → SECURITY   (TypeC default: 10)
_OBSERVABILITY_MIN: int = 80  # phase ≥ 80  → OBSERVABILITY (TypeE default: 90)

_STAGES = (
    "pre_input",
    "pre_action",
    "post_result",
    "read_state",
    "write_state",
    "check_control",
)


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------

@dataclass
class HookContext:
    """Context passed to every hook handler.

    ``metadata`` carries call-site data (agent_id, run_id, step index, …).
    After the SECURITY phase TRANSFORMATION handlers also find
    ``metadata["security_annotations"]`` — a merged dict of all annotations
    emitted by TypeC handlers via ``HookDecision(allow=True, annotations=…)``.
    """

    stage: str
    metadata: Dict[str, Any]


@dataclass
class HookDecision:
    """Returned by SECURITY-phase (TypeC) handlers to signal ALLOW or DENY.

    DENY path
    ---------
    Return ``HookDecision(allow=False, reason="...")`` to abort the entire
    hook chain *before* any TRANSFORMATION or OBSERVABILITY handler runs.
    ``PolicyViolationError`` is raised immediately.

    ALLOW path with annotation threading
    -------------------------------------
    Return ``HookDecision(allow=True, annotations={...})`` to pass claims
    (RBAC roles, user identity, remaining budget, …) forward to TRANSFORMATION
    handlers without shared global state.  Annotations from *all* SECURITY
    handlers are merged (later handlers override earlier ones on key collision)
    and forwarded via ``ctx.metadata["security_annotations"]``.

    Examples::

        # DENY — over budget
        def budget_guard(payload, ctx):
            if payload.get("estimated_cost", 0) > 1.0:
                return HookDecision(allow=False, reason="over budget")
        hook_plane.register("pre_action", budget_guard, phase=10)

        # ALLOW with RBAC claims forwarded to prompt-augmentation plugin
        def rbac_check(payload, ctx):
            user = ctx.metadata.get("user_id", "anonymous")
            roles = _lookup_roles(user)  # e.g. ["sre", "read_only"]
            return HookDecision(allow=True, annotations={"roles": roles, "user": user})
        hook_plane.register("pre_action", rbac_check, phase=5)

        # TypeD plugin reading roles set by TypeC
        def prompt_augment(payload, ctx):
            roles = ctx.metadata.get("security_annotations", {}).get("roles", [])
            if "admin" in roles:
                payload["messages"].insert(0, {"role": "system", "content": "Admin mode."})
            return payload
        hook_plane.register("pre_action", prompt_augment, phase=30)
    """

    allow: bool
    reason: str = ""
    annotations: Dict[str, Any] = field(default_factory=dict)


class PolicyViolationError(RuntimeError):
    """Raised when a SECURITY-phase handler returns ``HookDecision(allow=False)``.

    Attributes:
        reason: Human-readable denial message from the TypeC handler.
        stage:  Hook stage at which the violation was detected.
    """

    def __init__(self, reason: str, stage: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.stage = stage


HookHandler = Callable[[Any, HookContext], Any]


# ---------------------------------------------------------------------------
# HookPlane
# ---------------------------------------------------------------------------

class HookPlane:
    """Phase-ordered hook bus with ALLOW/DENY gate and annotation threading.

    Three execution buckets at each hook stage:

    +-----------------+--------+---------------------------------------------+
    | Bucket          | Phase  | Behaviour                                   |
    +=================+========+=============================================+
    | SECURITY        | ≤ 19   | TypeC: DENY gate — raises                   |
    |                 |        | ``PolicyViolationError`` on denial.          |
    |                 |        | ALLOW decisions carry optional annotations  |
    |                 |        | forwarded to TRANSFORMATION via             |
    |                 |        | ``ctx.metadata["security_annotations"]``.   |
    +-----------------+--------+---------------------------------------------+
    | TRANSFORMATION  | 20–79  | TypeD: payload chaining — each handler's     |
    |                 |        | non-None return replaces ``current``.        |
    |                 |        | Handlers may read security_annotations.      |
    +-----------------+--------+---------------------------------------------+
    | OBSERVABILITY   | ≥ 80   | TypeE: read-only, fail-open — result         |
    |                 |        | is ignored; exceptions are swallowed.        |
    +-----------------+--------+---------------------------------------------+

    Registering without a ``phase`` argument defaults to 50 (TRANSFORMATION).
    """

    def __init__(self) -> None:
        self._security: Dict[str, List[HookHandler]] = {s: [] for s in _STAGES}
        self._transform: Dict[str, List[HookHandler]] = {s: [] for s in _STAGES}
        self._observe: Dict[str, List[HookHandler]] = {s: [] for s in _STAGES}

    def register(self, stage: str, handler: HookHandler, *, phase: int = 50) -> None:
        """Register *handler* at *stage* in the appropriate phase bucket.

        Args:
            stage:   One of the six hook stage names.
            handler: Callable ``(payload, HookContext) → Any``.
            phase:   Numeric phase (default 50 = TRANSFORMATION).
                     Use ``phase=10`` for TypeC (SECURITY),
                     ``phase=90`` for TypeE (OBSERVABILITY).
        """
        if stage not in self._security:
            raise ValueError(
                f"Unknown hook stage: {stage!r}.  Valid stages: {_STAGES}"
            )
        if phase <= _SECURITY_MAX:
            self._security[stage].append(handler)
        elif phase >= _OBSERVABILITY_MIN:
            self._observe[stage].append(handler)
        else:
            self._transform[stage].append(handler)

    # -- Convenience wrappers (one per hook stage) -------------------------

    def pre_input(self, payload: Any, **metadata: Any) -> Any:
        return self._run("pre_input", payload, **metadata)

    def pre_action(self, payload: Any, **metadata: Any) -> Any:
        return self._run("pre_action", payload, **metadata)

    def post_result(self, payload: Any, **metadata: Any) -> Any:
        return self._run("post_result", payload, **metadata)

    def read_state(self, payload: Any, **metadata: Any) -> Any:
        return self._run("read_state", payload, **metadata)

    def write_state(self, payload: Any, **metadata: Any) -> Any:
        return self._run("write_state", payload, **metadata)

    def check_control(self, payload: Any, **metadata: Any) -> Any:
        return self._run("check_control", payload, **metadata)

    # -- Core dispatch -----------------------------------------------------

    def _run(self, stage: str, payload: Any, **metadata: Any) -> Any:
        """Run all three phase buckets in order for *stage*.

        Phase 1 (SECURITY):       any DENY short-circuits the entire chain.
                                  ALLOW decisions carry optional annotations
                                  that are merged into
                                  ``context.metadata["security_annotations"]``
                                  before TRANSFORMATION runs.
        Phase 2 (TRANSFORMATION): payload is threaded through handlers.
                                  Handlers may read
                                  ``ctx.metadata["security_annotations"]``.
        Phase 3 (OBSERVABILITY):  fail-open; handler results are discarded.
        """
        context = HookContext(stage=stage, metadata=dict(metadata))
        current = payload

        # --- SECURITY (TypeC) — ALLOW/DENY gate + annotation collection --
        merged_annotations: Dict[str, Any] = {}
        for handler in self._security[stage]:
            result = handler(current, context)
            if isinstance(result, HookDecision):
                if not result.allow:
                    raise PolicyViolationError(
                        result.reason or f"policy denied at stage '{stage}'",
                        stage=stage,
                    )
                if result.annotations:
                    merged_annotations.update(result.annotations)

        # Forward all SECURITY annotations to TRANSFORMATION handlers.
        # Stored under a reserved key so call-site metadata can't collide.
        if merged_annotations:
            context.metadata["security_annotations"] = merged_annotations

        # --- TRANSFORMATION (TypeD) — chain the payload ------------------
        for handler in self._transform[stage]:
            result = handler(current, context)
            if result is not None:
                current = result

        # --- OBSERVABILITY (TypeE) — fail-open, read-only ----------------
        for handler in self._observe[stage]:
            try:
                handler(current, context)
            except Exception as _obs_exc:
                # TypeE must never crash the main flow, but always log so the
                # failure is visible at any verbosity level.
                logger.warning(
                    "Observability hook %r raised (stage=%s, suppressed): %s",
                    getattr(handler, "__qualname__", repr(handler)),
                    stage,
                    _obs_exc,
                    exc_info=True,
                )

        return current

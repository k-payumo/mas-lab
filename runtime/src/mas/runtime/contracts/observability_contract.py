"""Observability Plugin Contract — canonical hook surface for telemetry plugins.

This contract defines the EXACT set of hooks that any observability plugin
MUST implement.  Both the native JSONL plugin (obs_plugin, library-standard)
and the OTel plugin (ioa_observe, library-ioa) inherit from this base.

Design Intent
─────────────
Observability plugins are pure CONSUMERS of hooks — they never modify data,
never block execution, and never add functionality.  They listen to the
standard hook bus and record structured events (JSONL) or spans (OTel).

By forcing both plugins to inherit from a single abstract base, we get:
  1. Feature parity by construction — a missing hook is a class instantiation
     error (via __init_subclass__ validation).
  2. No accidental divergence — you can't add on_pre_llm_call in one plugin
     without the contract requiring it in all plugins.
  3. Clear boundary — hooks listed here are the ONLY hooks an observability
     plugin should implement.  Any hook NOT in this contract is either:
     (a) a contract-level method (belongs in a CapabilityContract), or
     (b) a derived analytic (belongs in a mas-lab processing pipeline).

Realtime vs Production
──────────────────────
- Native plugin (events.jsonl): supports realtime observability via
  start/update/end event semantics.  Stateless, O(1), lag-bounded,
  commutative, idempotent.  Used for governance, failure recovery,
  policy enforcement during development/lab.
- OTel plugin (ioa_observe): production observability via OTLP export.
  Spans are exported AFTER they end (OTel spec §Span Exporter).
  OpenTelemetry does NOT support in-band start-event signaling — the
  SpanProcessor.OnStart() callback is local-only and there is no
  mechanism to export span start content to a remote collector in
  real-time.  No ad-hoc in-band solution should be implemented.

Hook Categorization
───────────────────
All hooks below are from STANDARD_HOOKS (L2 Hook Bus).  Observability
plugins subscribe to them via the standard plugin_registry mechanism.
They MUST NOT implement hooks that don't exist in STANDARD_HOOKS.
"""

from __future__ import annotations

from typing import Any, ClassVar, Set


# The canonical set of hooks that observability plugins implement.
# This is the SINGLE SOURCE OF TRUTH for the observability hook surface.
OBSERVABILITY_HOOKS: frozenset[str] = frozenset({
    # ── Execution lifecycle ──────────────────────────────────────────
    "on_pre_execution",
    "on_post_execution",
    # ── Context assembly (replaces separate pre_llm_call for obs) ────
    "on_post_context_assembly",
    # ── LLM call ─────────────────────────────────────────────────────
    "on_post_llm_call",
    # ── Tool call ────────────────────────────────────────────────────
    "on_pre_tool_call",
    "on_post_tool_call",
    # ── Prompt construction ──────────────────────────────────────────
    "on_pre_prompt_build",
    "on_post_prompt_build",
    # ── Memory ───────────────────────────────────────────────────────
    "on_pre_memory_store",
    "on_post_memory_store",
    "on_pre_memory_read",
    "on_post_memory_read",
    # ── Network / external calls ─────────────────────────────────────
    "on_pre_network_call",
    "on_post_network_call",
    # ── Inter-agent communication (Communication Plane) ──────────────
    "on_pre_agent_communication",
    "on_post_agent_communication",
    # ── Agent state (State Plane) ────────────────────────────────────
    "on_pre_agent_state_update",
    "on_post_agent_state_update",
    # ── Skills ───────────────────────────────────────────────────────
    "on_pre_skill_execution",
    "on_post_skill_execution",
    "on_skills_check",
    # ── User I/O ─────────────────────────────────────────────────────
    "on_user_input",
    "on_user_output",
    # ── Object model / KG events ─────────────────────────────────────
    "on_object_model_event",
})


class ObservabilityPluginBase:
    """Abstract base for observability plugins — enforces hook parity.

    Any class inheriting from this base is validated at class definition
    time: ALL hooks listed in OBSERVABILITY_HOOKS must be implemented as
    methods.  If a hook is missing, a TypeError is raised immediately
    (fail-fast, not at runtime).

    This prevents the recurring bug of one plugin having hooks the other
    doesn't — divergence is caught at import time.

    Usage::

        class NativeObservabilityPlugin(ObservabilityPluginBase, BasePlugin):
            priority = 9000
            ...  # must implement all OBSERVABILITY_HOOKS methods

        class ObserveSDKPlugin(ObservabilityPluginBase, BasePlugin):
            priority = 9000
            ...  # must implement all OBSERVABILITY_HOOKS methods

    NOTE: Hooks NOT in OBSERVABILITY_HOOKS must NOT be implemented on
    observability plugins.  If you need a hook that isn't listed, either:
      1. Add it to OBSERVABILITY_HOOKS (and implement in BOTH plugins), or
      2. It belongs in a different contract (CapabilityContract, etc.)
    """

    # Subclasses may declare extra programmatic emit helpers (not hooks).
    # These are NOT validated — only OBSERVABILITY_HOOKS are required.
    _ALLOWED_EXTRAS: ClassVar[Set[str]] = {
        "emit_governance_event",
        "emit_context_contribution",
        "emit_parallel_group",
        "emit_context_management",
    }

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)

        # Skip validation for intermediate abstract classes.
        if getattr(cls, "_skip_obs_validation", False):
            return

        missing = []
        for hook_name in sorted(OBSERVABILITY_HOOKS):
            if not callable(getattr(cls, hook_name, None)):
                missing.append(hook_name)

        if missing:
            raise TypeError(
                f"{cls.__name__} is missing required observability hooks: "
                f"{', '.join(missing)}. "
                f"All observability plugins must implement the full "
                f"OBSERVABILITY_HOOKS surface for feature parity."
            )

        # Warn about hooks that shouldn't be on an observability plugin.
        # (non-blocking — just log at import time)
        import logging
        _logger = logging.getLogger(__name__)
        for attr_name in dir(cls):
            if (
                attr_name.startswith("on_")
                and attr_name not in OBSERVABILITY_HOOKS
                and attr_name not in {"on_message"}  # unrelated callback
                and callable(getattr(cls, attr_name, None))
                # Only flag if defined directly on this class (not inherited)
                and attr_name in cls.__dict__
            ):
                _logger.warning(
                    "%s implements hook '%s' which is NOT in "
                    "OBSERVABILITY_HOOKS. This may indicate a contract "
                    "violation — observability plugins should only use "
                    "hooks defined in the observability contract.",
                    cls.__name__,
                    attr_name,
                )

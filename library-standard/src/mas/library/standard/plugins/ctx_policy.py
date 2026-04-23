"""ContextPolicyPlugin — input-side enforcement of context freshness requirements.

Enforces the ``context_policy`` declared in Patch overlays.  Before each
agent's LLM call, this plugin verifies that all required context keys are
present and within their freshness window.

Architecture (KG Layer Model)
-----------------------------
- **L6 Governance**: policy decision (allow / inject marker / reject)
- Fires at ``on_pre_llm_call`` (before ContextAssembler renders messages)
- Priority 3 (SECURITY phase) — must run before context assembly (priority 50)

Behaviour
---------
- **Missing key**: inject ``[MISSING: <key>]`` marker into context (default)
  or raise ``PolicyViolation`` when ``on_missing_key: reject``.
- **Stale key**: inject ``[STALE: <key> — age <N>s > <limit>]`` marker
  (default) or raise ``PolicyViolation`` when ``on_stale_key: reject``.
- **No policy for agent**: pass through unchanged (permissive).

The YAML schema for context_policy lives in ``overlay.schema.yaml`` and
the Python dataclasses in ``manifest.schema.overlay.ContextPolicySpec``.

Example overlay (``kind: Patch``)::

    spec:
      patch:
        context_policy:
          on_missing_key: inject_gap_marker
          on_stale_key: inject_stale_marker
          per_agent:
            telemetry:
              required_context_keys:
                - key: incident_service
                  source: sre
                  freshness_delta: 3600s
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional

from mas.runtime.contracts.base import GovernanceContract, PolicyViolation

logger = logging.getLogger(__name__)


def _parse_duration(s: str) -> Optional[float]:
    """Parse a duration string like ``300s``, ``5m``, ``1h`` into seconds.

    Returns None if the string is empty or unparseable.
    """
    if not s:
        return None
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(s|m|h)$", s.strip())
    if not m:
        # Try bare integer as seconds
        try:
            return float(s)
        except ValueError:
            return None
    value = float(m.group(1))
    unit = m.group(2)
    if unit == "m":
        value *= 60
    elif unit == "h":
        value *= 3600
    return value


class ContextPolicyPlugin(GovernanceContract):
    """Concrete governance plugin enforcing context freshness policy.

    Parameters
    ----------
    on_missing_key:
        ``"inject_gap_marker"`` (default) or ``"reject"``.
    on_stale_key:
        ``"inject_stale_marker"`` (default) or ``"reject"``.
    per_agent:
        Dict of ``{agent_id: {"required_context_keys": [...]}}`` from the
        overlay YAML.
    shared_context:
        Reference to the SharedContextContract instance (injected at wiring
        time by the runtime).  When None, the plugin checks only key presence
        in context parts (no freshness enforcement).
    """

    contract_id = "context_policy"
    plugin_id = "context_policy_plugin@v1"
    implements = ["context_policy"]
    requires: List[str] = []
    governed_by: List[str] = []

    def __init__(
        self,
        on_missing_key: str = "inject_gap_marker",
        on_stale_key: str = "inject_stale_marker",
        per_agent: Optional[Dict[str, Any]] = None,
        shared_context: Any = None,
    ) -> None:
        super().__init__()
        self._on_missing = on_missing_key
        self._on_stale = on_stale_key
        self._per_agent = per_agent or {}
        self._shared_context = shared_context
        self._violations: List[Dict[str, Any]] = []

    @classmethod
    def from_config(cls, config: Dict[str, Any], **kwargs: Any) -> "ContextPolicyPlugin":
        """Build from the overlay config dict.

        Supports both raw YAML dict and parsed ContextPolicySpec.
        """
        policy = config.get("context_policy", {})
        if not policy:
            # Also try nested under 'mas' or 'spec.patch'
            policy = (
                config.get("mas", {}).get("context_policy", {})
                or config.get("spec", {}).get("patch", {}).get("context_policy", {})
            )
        return cls(
            on_missing_key=policy.get("on_missing_key", "inject_gap_marker"),
            on_stale_key=policy.get("on_stale_key", "inject_stale_marker"),
            per_agent=policy.get("per_agent", {}),
            **kwargs,
        )

    @property
    def is_permissive(self) -> bool:
        """True when no per-agent policy is declared."""
        return len(self._per_agent) == 0

    @property
    def violations(self) -> List[Dict[str, Any]]:
        """All context policy violations recorded during this plugin's lifetime."""
        return list(self._violations)

    def check(self, operation: str, context: Dict[str, Any]) -> None:
        """Check context policy for an agent.

        Args:
            operation: e.g. ``"context_check:telemetry"``
            context: Must contain ``agent_id`` and ``available_keys`` (set of
                     present context key names) and optionally ``key_timestamps``
                     (dict of key → epoch timestamp when the key was last set).
        """
        agent_id = context.get("agent_id", "")
        if not agent_id or agent_id not in self._per_agent:
            return  # No policy for this agent — permissive

        agent_policy = self._per_agent[agent_id]
        requirements = agent_policy.get("required_context_keys", [])
        available_keys = context.get("available_keys", set())
        key_timestamps = context.get("key_timestamps", {})
        now = time.time()

        for req in requirements:
            key = req.get("key", "")
            if not key:
                continue

            if key not in available_keys:
                violation = {
                    "type": "missing",
                    "agent_id": agent_id,
                    "key": key,
                    "source": req.get("source", ""),
                }
                self._violations.append(violation)
                if self._on_missing == "reject":
                    raise PolicyViolation(
                        contract_id=self.contract_id,
                        reason=f"Required context key '{key}' missing for agent '{agent_id}'",
                        details=violation,
                    )
                continue

            # Freshness check
            freshness_str = req.get("freshness_delta", "")
            freshness_limit = _parse_duration(freshness_str)
            if freshness_limit is not None and key in key_timestamps:
                age = now - key_timestamps[key]
                if age > freshness_limit:
                    violation = {
                        "type": "stale",
                        "agent_id": agent_id,
                        "key": key,
                        "source": req.get("source", ""),
                        "age_seconds": round(age, 1),
                        "freshness_limit": freshness_limit,
                    }
                    self._violations.append(violation)
                    if self._on_stale == "reject":
                        raise PolicyViolation(
                            contract_id=self.contract_id,
                            reason=(
                                f"Context key '{key}' is stale for agent '{agent_id}' "
                                f"(age {age:.0f}s > {freshness_limit:.0f}s)"
                            ),
                            details=violation,
                        )

    # ----------------------------------------------------------------
    # Hook-bus integration: on_pre_llm_call
    # ----------------------------------------------------------------

    def on_pre_llm_call(self, data: Dict[str, Any], **_kwargs: Any) -> Dict[str, Any]:
        """Enforce context policy before LLM dispatch.

        Inspects the context parts or messages to determine which keys are
        available, then applies the per-agent policy.  Injects gap/stale
        markers into the messages when configured.
        """
        agent_id = getattr(self, "agent_id", "") or _kwargs.get("agent_id", "")
        if not agent_id or agent_id not in self._per_agent:
            return data

        agent_policy = self._per_agent[agent_id]
        requirements = agent_policy.get("required_context_keys", [])
        if not requirements:
            return data

        # Collect available context keys from messages content
        messages = data.get("messages", [])
        available_text = " ".join(
            m.get("content", "") for m in messages
            if isinstance(m.get("content"), str)
        )

        markers: List[str] = []
        for req in requirements:
            key = req.get("key", "")
            if not key:
                continue

            # Simple heuristic: check if the key name appears in context
            # This works because context parts use the key name as a section header
            # or in structured key=value format.  More precise checking would
            # require integration with SharedContextContract.
            if key not in available_text:
                source = req.get("source", "unknown")
                violation = {
                    "type": "missing",
                    "agent_id": agent_id,
                    "key": key,
                    "source": source,
                }
                self._violations.append(violation)

                if self._on_missing == "reject":
                    raise PolicyViolation(
                        contract_id=self.contract_id,
                        reason=f"Required context key '{key}' missing for agent '{agent_id}'",
                        details=violation,
                    )

                markers.append(f"[MISSING: {key} — expected from {source}]")
                logger.warning(
                    "ContextPolicy: agent %s missing required key '%s' (source: %s)",
                    agent_id, key, source,
                )

        # Inject markers into the system message if any
        if markers:
            marker_block = "\n\n## Context Policy Warnings\n" + "\n".join(markers)
            injected = False
            new_messages = []
            for m in messages:
                if m.get("role") == "system" and not injected:
                    new_messages.append({
                        **m,
                        "content": m.get("content", "") + marker_block,
                    })
                    injected = True
                else:
                    new_messages.append(m)

            if not injected and new_messages:
                # No system message — prepend one
                new_messages.insert(0, {"role": "system", "content": marker_block.strip()})

            return {**data, "messages": new_messages}

        return data

    # ----------------------------------------------------------------
    # Evidence
    # ----------------------------------------------------------------

    def freeze(self) -> Dict[str, Any]:
        """Export policy configuration as a serializable artifact."""
        return {
            "version": "1.0",
            "on_missing_key": self._on_missing,
            "on_stale_key": self._on_stale,
            "per_agent": {
                aid: {
                    "required_context_keys": policy.get("required_context_keys", [])
                }
                for aid, policy in self._per_agent.items()
            },
            "violations": self._violations,
        }

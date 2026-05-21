"""Schema for ``kind: Patch`` manifests (``api_version: mas/v1``).

A patch is a partial manifest (RFC 7396 JSON Merge Patch) that modifies a MAS
configuration for a specific experimental or deployment condition. Patch payloads
live under ``spec.patch``; ``spec.target`` selects which resource is affected.

Machine-readable schema (JSON Schema Draft-07):
    ``agent-runtime/src/mas/runtime/manifest/schema/overlay.schema.yaml``

Human-readable reference:
    ``docs/manifests/mas-manifest-reference.md`` § kind: Patch
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Context Policy schema objects
# ---------------------------------------------------------------------------


@dataclass
class ContextKeyRequirement:
    """A single required-key entry in per-agent ``context_policy``."""

    key: str
    """Context key that must be present before the agent is dispatched."""

    source: str = ""
    """Producer agent ID — used for audit trail and dependency discovery."""

    freshness_delta: str = ""
    """Maximum age (e.g. ``300s``).  Empty string means no freshness check."""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ContextKeyRequirement":
        return cls(
            key=d["key"],
            source=d.get("source", ""),
            freshness_delta=d.get("freshness_delta", ""),
        )


@dataclass
class AgentContextPolicy:
    """Per-agent context requirements."""

    required_context_keys: List[ContextKeyRequirement] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AgentContextPolicy":
        return cls(
            required_context_keys=[
                ContextKeyRequirement.from_dict(k)
                for k in d.get("required_context_keys", [])
            ],
        )


@dataclass
class ContextPolicySpec:
    """``spec.patch.context_policy`` — input-side context freshness enforcement.

    Declares which context keys each agent requires before dispatch, and what
    to do when a key is missing or stale.  This is an input-side contract:
    enforcement intercepts well-typed key lookups, not free-text LLM output.
    """

    on_missing_key: str = "inject_gap_marker"
    """Action when a required key is absent.  One of:
    ``inject_gap_marker`` (default) — inject ``[MISSING: <key>]`` into context.
    ``reject`` — raise PolicyViolation and prevent dispatch."""

    on_stale_key: str = "inject_stale_marker"
    """Action when a required key exceeds ``freshness_delta``.  One of:
    ``inject_stale_marker`` (default) — inject ``[STALE: <key>]`` into context.
    ``reject`` — raise PolicyViolation and prevent dispatch."""

    per_agent: Dict[str, AgentContextPolicy] = field(default_factory=dict)
    """Per-agent required context keys, keyed by agent ID."""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ContextPolicySpec":
        per_agent = {}
        for agent_id, agent_data in d.get("per_agent", {}).items():
            per_agent[agent_id] = AgentContextPolicy.from_dict(agent_data)
        return cls(
            on_missing_key=d.get("on_missing_key", "inject_gap_marker"),
            on_stale_key=d.get("on_stale_key", "inject_stale_marker"),
            per_agent=per_agent,
        )


# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------


@dataclass
class OverlayMetadata:
    """``metadata:`` block for ``kind: Patch``."""

    name: str = ""
    """Overlay identifier — also the stem of the YAML file (e.g. ``baseline``)."""

    description: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OverlayMetadata":
        return cls(
            name=data.get("name", ""),
            description=data.get("description", ""),
        )


# ---------------------------------------------------------------------------
# spec sub-sections
# ---------------------------------------------------------------------------


@dataclass
class CapabilityFlags:
    """``spec.capabilities`` — feature flags read by plugins at runtime."""

    memory: Optional[bool] = None
    """Enable episodic / shared memory across agents."""

    ontology_alignment: Optional[bool] = None
    """Enable ontology normalisation hooks."""

    skills: Optional[bool] = None
    """Enable skill RAG lookup for every agent."""

    mcp_tools: Optional[bool] = None
    """Enable MCP tool connections."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CapabilityFlags":
        return cls(
            memory=data.get("memory"),
            ontology_alignment=data.get("ontology_alignment"),
            skills=data.get("skills"),
            mcp_tools=data.get("mcp_tools"),
        )


@dataclass
class TelemetryOverride:
    """``spec.telemetry`` — path override for run log output."""

    path: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TelemetryOverride":
        return cls(path=data.get("path", ""))


# ---------------------------------------------------------------------------
# OverlaySpec — the authoritative field list
# ---------------------------------------------------------------------------


@dataclass
class OverlaySpec:
    """``spec.patch:`` block for ``kind: Patch``.

    Separation rules
    ----------------
    Overlays MUST NOT contain:
    - ``models``, ``api_base``, ``api_key_env``  →  flavour / infra concern
    - ``system_prompt`` changes                  →  agent manifest concern
    - ``tools_ref`` changes                       →  use ``tools_remove`` instead

    Overlays MAY contain:
    - ``params``             — runtime key/value passed to tool implementations
    - ``capabilities``       — feature flags read by plugins
    - ``agents``             — per-agent overrides (design_pattern, llm, tools, skills, …)
    - ``agents_add``         — list of agent refs to append to the MAS (array-append)
    - ``agents_remove``      — list of agent IDs to remove from the MAS (array-remove)
    - ``design_pattern``     — global design pattern override (all agents)
    - ``telemetry``          — log output path
    - ``skills_dir``         — override skills directory (``null`` to disable skills)
    - ``skills_include``     — global skills to add across all agents
    - ``tools_remove``       — strip named tools for ablation
    - ``workflow``           — topology / wiring change

    Array operations (``agents_add``, ``agents_remove``, ``skills_include``) cover the
    cases that RFC 7396 JSON Merge Patch cannot express natively (array append/remove).
    Together with per-agent ``agents.<id>`` merge patches, the overlay spec supports
    full design-space traversal as a series of orthogonal, single-axis changes.
    """

    params: Dict[str, Any] = field(default_factory=dict)
    """Key/value runtime parameters injected into the tool execution context.
    e.g. ``incident_fixture: artifacts/datasets/incidents/payment-async-timeout.yaml``"""

    capabilities: Optional[CapabilityFlags] = None
    """Feature flags.  Only specified flags are merged — unspecified keys keep their
    current value (partial update, not full replacement)."""

    agents: Dict[str, Any] = field(default_factory=dict)
    """Per-agent overrides keyed by agent ID.  Supported fields per agent:
    ``design_pattern``, ``llm``, ``tools``, ``tools_remove``, ``skills``,
    ``skills_include``, ``skills_exclude``, ``plugins``, ``context``, ``memory``.

    Example::

        agents:
          moderator:
            design_pattern:
              type: cot
            llm:
              model: azure/gpt-4o-mini
          schedule_agent:
            tools_remove: [get_fares]
    """

    agents_add: List[Dict[str, Any]] = field(default_factory=list)
    """New agent entries to append to the MAS agent list.
    Each entry must have at least ``id`` and either ``ref`` or inline ``spec``.
    Agents whose ``id`` already exists in the base MAS are skipped (idempotent).

    Example::

        agents_add:
          - id: generalist
            ref: agents/generalist/agent.yaml
    """

    agents_remove: List[str] = field(default_factory=list)
    """Agent IDs to remove from the MAS.  Use in topology experiments to collapse a
    multi-agent system down to fewer agents.

    Example::

        agents_remove:
          - schedule_agent
          - itinerary_agent
          - concierge_agent
    """

    design_pattern: Optional[Dict[str, Any]] = None
    """Global design-pattern override applied to all agents.
    Per-agent overrides in ``agents.<id>.design_pattern`` take precedence."""

    telemetry: Optional[TelemetryOverride] = None
    """Log output path for this overlay condition."""

    skills_dir: Optional[str] = None
    """Override skills directory.  ``null``/``~`` disables skill loading for this overlay."""

    skills_include: List[str] = field(default_factory=list)
    """Global skills to add to every agent in the MAS.  Complement of ``skills_exclude``.
    This covers the RFC 7396 limitation of not being able to append to an array without
    replacing it entirely.

    Example::

        skills_include:
          - trip-orchestration
          - fare-and-itinerary-assembly
    """

    tools_remove: List[str] = field(default_factory=list)
    """List of tool names to strip from every agent's tool set.
    Used in ablation experiments to measure individual tool contributions."""

    context_policy: Optional[ContextPolicySpec] = None
    """Input-side context freshness enforcement.  Declares which context keys
    each agent requires, their staleness thresholds, and what happens on
    missing or stale values.  See :class:`ContextPolicySpec`."""

    @classmethod
    def known_fields(cls) -> frozenset:
        return frozenset(f.name for f in dataclasses.fields(cls))

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OverlaySpec":
        cap_raw = data.get("capabilities")
        tel_raw = data.get("telemetry")
        ctx_raw = data.get("context_policy")
        return cls(
            params=data.get("params", {}),
            capabilities=CapabilityFlags.from_dict(cap_raw) if isinstance(cap_raw, dict) else None,
            agents=data.get("agents", {}),
            agents_add=data.get("agents_add", []),
            agents_remove=data.get("agents_remove", []),
            design_pattern=data.get("design_pattern"),
            telemetry=TelemetryOverride.from_dict(tel_raw) if isinstance(tel_raw, dict) else None,
            skills_dir=data.get("skills_dir"),
            skills_include=data.get("skills_include", []),
            tools_remove=data.get("tools_remove", []),
            context_policy=ContextPolicySpec.from_dict(ctx_raw) if isinstance(ctx_raw, dict) else None,
        )


# ---------------------------------------------------------------------------
# Top-level document
# ---------------------------------------------------------------------------


@dataclass
class OverlayDocument:
    """Parsed ``kind: Patch`` YAML document (schema layer)."""

    api_version: str
    metadata: OverlayMetadata
    spec: OverlaySpec

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "OverlayDocument":
        return cls(
            api_version=data.get("apiVersion", "mas/v1"),
            metadata=OverlayMetadata.from_dict(data.get("metadata", {})),
            spec=OverlaySpec.from_dict(data.get("spec", {}).get("patch", {})),
        )

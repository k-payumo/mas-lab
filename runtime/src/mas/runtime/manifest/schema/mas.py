"""Schema for ``kind: MAS`` manifests (``api_version: mas/v1``).

This module is the authoritative source for valid field names in a MAS
manifest.  The validator derives its allowed-field set from
``MASSpec.known_fields()`` — no separate frozenset maintenance needed.

Design principle — **identity only**:
    A MAS manifest declares *what* the system is — its agents, their
    composition, and how they route work to each other.  Infrastructure
    concerns (transport, observability, skill storage, …) belong in the
    flavour manifest or infra manifests, NOT here.

Machine-readable schema (JSON Schema Draft-07):
    ``agent-runtime/src/mas/runtime/manifest/schema/mas.schema.yaml``

Human-readable reference:
    ``docs/manifests/mas-manifest-reference.md`` § kind: MAS
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------


@dataclass
class MASMetadata:
    """``metadata:`` block for ``kind: MAS``."""

    name: str
    """Unique MAS identifier.  Used in run output paths and agent URNs."""

    version: str = "0.1.0"
    """Semantic version of this MAS application, e.g. ``"1.0.0-rc0"``."""

    description: str = ""
    """Human-readable description surfaced to orchestrators and dashboards."""

    tags: List[str] = field(default_factory=list)
    """Optional labels, e.g. ``["sre", "incident-triage"]``."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MASMetadata":
        return cls(
            name=data.get("name", ""),
            version=data.get("version", "0.1.0"),
            description=data.get("description", ""),
            tags=data.get("tags", []),
        )


# ---------------------------------------------------------------------------
# intent (optional)
# ---------------------------------------------------------------------------


@dataclass
class MASIntentSkillInput:
    name: str
    description: str = ""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MASIntentSkillInput":
        return cls(name=d["name"], description=d.get("description", ""))


@dataclass
class MASIntentSkill:
    """A single skill entry in ``intent.skills``."""

    id: str
    """Skill URN, e.g. ``agentskills.io/skill/incident_triage``."""

    name: str = ""
    description: str = ""
    inputs: List[MASIntentSkillInput] = field(default_factory=list)
    outputs: List[MASIntentSkillInput] = field(default_factory=list)
    constraints: List[str] = field(default_factory=list)
    taxonomy: List[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MASIntentSkill":
        return cls(
            id=d["id"],
            name=d.get("name", ""),
            description=d.get("description", ""),
            inputs=[MASIntentSkillInput.from_dict(i) for i in d.get("inputs", [])],
            outputs=[MASIntentSkillInput.from_dict(i) for i in d.get("outputs", [])],
            constraints=d.get("constraints", []),
            taxonomy=d.get("taxonomy", []),
        )


@dataclass
class MASIntentKnowledgeRef:
    id: str
    path: str = ""
    description: str = ""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MASIntentKnowledgeRef":
        return cls(id=d["id"], path=d.get("path", ""), description=d.get("description", ""))


@dataclass
class MASIntent:
    """``intent:`` block — optional, used by user emulation and agent cards."""

    summary: str = ""
    skills: List[MASIntentSkill] = field(default_factory=list)
    knowledge_refs: List[MASIntentKnowledgeRef] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MASIntent":
        return cls(
            summary=d.get("summary", ""),
            skills=[MASIntentSkill.from_dict(s) for s in d.get("skills", [])],
            knowledge_refs=[MASIntentKnowledgeRef.from_dict(r) for r in d.get("knowledge_refs", [])],
        )


# ---------------------------------------------------------------------------
# spec sub-sections
# ---------------------------------------------------------------------------


@dataclass
class AgentRef:
    """An entry in ``spec.agency.agents`` — reference to an agent YAML file."""

    id: str = ""
    """Agent ID — must match ``metadata.name`` in the referenced agent manifest.
    Inferred from the ``ref`` path stem when omitted."""

    ref: str = ""
    """Path to the agent manifest, relative to the MAS manifest directory."""

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "AgentRef":
        return cls(
            id=d.get("id", ""),
            ref=d.get("ref", ""),
        )


# ---------------------------------------------------------------------------
# MASSpec — the authoritative field list (identity only)
# ---------------------------------------------------------------------------


@dataclass
class MASSpec:
    """``spec:`` block for ``kind: MAS``.

    **Identity only** — this dataclass defines what makes a MAS *this* MAS:
    its agents and how they route work to each other.  Infrastructure concerns
    (transport, observability, skill storage, …) belong in the flavour or
    infra manifests.

    Adding a field here automatically makes it a recognised spec key in the
    validator (via ``MASSpec.known_fields()``).

    Fields deliberately excluded (not identity):
        ``transport``   — flavour concern (``spec.agent_comm``)
        ``skills_dir``  — convention (``./skills/`` relative to MAS manifest)
        ``ontologies``  — no backing contract
        ``middleware``   — no backing contract
        ``infra_refs``  — workspace / CLI concern
        ``telemetry``   — flavour / observability concern
    """

    agents: List[AgentRef] = field(default_factory=list)
    """Ordered list of agent references.  Each entry must have ``ref:``."""

    workflow: Optional[Any] = None
    """Workflow topology — how agents delegate work to each other.

    Either an inline dict or a path string (``workflows/default.yaml``)
    resolved by the loader.  The inline form::

        workflow:
          type: dynamic
          entry: sre
          nodes:
            - id: sre
              delegates_to: [telemetry, backend]
            - id: telemetry

    ``entry`` names the agent that receives the initial user prompt.
    ``nodes[].delegates_to`` define the delegation graph.
    ``type`` is one of: dynamic, sequential, hybrid, single.
    """

    tools_ref: Optional[str] = None
    """MAS-level logical tool-set name resolved by the infra manifest ToolRegistry.

    When set, this provides a default tool set for all agents in this MAS that
    do not declare their own ``spec.tools_ref``.  No file paths or extensions
    — a simple identifier only (e.g. ``sre-tools``).
    """

    @classmethod
    def known_fields(cls) -> frozenset:
        """Return the set of valid top-level ``spec:`` keys for this manifest kind.

        Used by the validator instead of a hand-maintained frozenset.
        """
        return frozenset(f.name for f in dataclasses.fields(cls))

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MASSpec":
        agents_raw = d.get("agents", []) or []
        parsed_agents = []
        for a in agents_raw:
            if isinstance(a, dict) and "ref" in a:
                parsed_agents.append(AgentRef.from_dict(a))
        return cls(
            agents=parsed_agents,
            workflow=d.get("workflow"),
            tools_ref=d.get("tools_ref"),
        )


# ---------------------------------------------------------------------------
# Top-level document
# ---------------------------------------------------------------------------


@dataclass
class MASDocument:
    """Parsed ``kind: MAS`` YAML document.

    This is the schema-layer representation — not the runtime ``MASManifest``.
    Use the runtime loader (``YAMLMASLoader``) to obtain a ``MASManifest``.
    """

    api_version: str
    metadata: MASMetadata
    spec: MASSpec
    mas_intent: Optional[MASIntent] = None
    """System-level intent. Read from ``intent:`` key in MAS YAML."""
    app: Optional[str] = None
    """Back-reference to a ``kind: App`` manifest (e.g. ``app.yaml``).
    Consumed by mas-ctl / mas-operator; ignored by the local runtime."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MASDocument":
        """Parse a raw YAML dict (output of ``yaml.safe_load()``)."""
        return cls(
            api_version=data.get("apiVersion", "mas/v1"),
            metadata=MASMetadata.from_dict(data.get("metadata", {})),
            spec=MASSpec.from_dict(data.get("spec", {})),
            mas_intent=(
                MASIntent.from_dict(data["intent"]) if "intent" in data else None
            ),
            app=data.get("app"),
        )

"""AgentManifest and AgentCard.

AgentManifest is the internal representation of a single agent's identity and
capabilities, regardless of the source format (MAS manifest YAML, inline MAS JSON, etc.).

AgentCard is the "tool interface" that an orchestrator sees when it delegates work
to a specialist.  It follows the Wayflow/AgentSpec pattern: the internal complexity
of a sub-agent is hidden behind a typed input/output interface so that the
orchestrator treats it like any other tool.

Loading is handled by ManifestContract loaders (yaml_mas.py, json_mas.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# AgentIdentity — transport-level identity for an agent
# ---------------------------------------------------------------------------


@dataclass
class AgentIdentity:
    """Transport and security identity for an agent.

    For now this is derived from the manifest, but the design is deliberately
    open so that future infrastructure can populate it from an identity
    registry, a service mesh, or an OAuth/mTLS provider.

    Fields
    ------
    urn:
        Stable, globally unique name.
        Convention: ``urn:mas:agent:<mas_id>/<agent_id>@<version>``
        e.g. ``urn:mas:agent:incident-triage/telemetry@0.1.0``
    url:
        A2A HTTP endpoint for the agent (production deployments).
        e.g. ``https://mas.example.com/agents/telemetry``
        None for in-process / local agents.
    auth_token:
        Bearer token used to authenticate calls to ``url``.
        Populated from env var, secret store, or mTLS handshake.
    public_key:
        PEM-encoded public key for message verification (future TBAC use).
    metadata:
        Arbitrary fields: DID documents, OTel resource attributes,
        service-mesh labels, etc.
    """

    urn: str
    url: Optional[str] = None
    auth_token: Optional[str] = None
    public_key: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_manifest(
        cls,
        agent_id: str,
        mas_id: str = "mas",
        version: str = "0.1.0",
        url: Optional[str] = None,
    ) -> "AgentIdentity":
        """Derive a minimal identity from manifest metadata."""
        return cls(
            urn=f"urn:mas:agent:{mas_id}/{agent_id}@{version}",
            url=url,
        )


# ---------------------------------------------------------------------------
# AgentCard — the "tool interface" visible to orchestrators
# ---------------------------------------------------------------------------

@dataclass
class AgentCard:
    """Public interface of an agent exposed as a tool.

    Inspired by Wayflow AgentSpec's Agent Card:
    - ``input_schema``  describes what the agent accepts as a task
    - ``output_schema`` describes what it returns
    - Orchestrators call the agent via a tool named ``delegate_to_<agent_id>``

    The card is auto-derived from AgentManifest but can be overridden in the
    manifest to express richer contracts.
    """

    agent_id: str
    """Unique ID matching the entry in ``agents[]`` of the MAS manifest."""

    name: str
    """Human-readable name (e.g. ``TelemetryAnalyst``)."""

    description: str
    """Concise description surfaced to the orchestrator's LLM as the tool description."""

    input_schema: Dict[str, Any] = field(default_factory=lambda: {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "The task or question delegated to this agent.",
            },
            "context": {
                "type": "object",
                "description": "Optional shared context passed from the orchestrator.",
                "additionalProperties": True,
            },
        },
        "required": ["task"],
    })
    """JSON-Schema for the tool call arguments accepted by this agent.

    Defaults to a simple ``{task: str, context?: dict}`` shape which is
    sufficient for autonomous ReAct delegation.  Richer schemas can be declared
    in the manifest's ``card.input_schema`` key.
    """

    output_schema: Dict[str, Any] = field(default_factory=lambda: {
        "type": "object",
        "properties": {
            "result": {"type": "string"},
            "metadata": {"type": "object"},
        },
    })
    """JSON-Schema describing the agent's response payload."""

    capabilities: List[str] = field(default_factory=list)
    """Capability tags, e.g. ``["metrics", "telemetry", "anomaly_detection"]``."""

    tags: List[str] = field(default_factory=list)
    """Free-form labels for filtering / routing."""

    identity: Optional[AgentIdentity] = None
    """Transport identity (URN, URL, auth token, public key).

    None  → local/in-process agent (no A2A endpoint yet).
    Set   → agent reachable over HTTP/A2A; ``A2AAgentDelegate`` will use
            ``identity.url`` and ``identity.auth_token``.
    """

    # ------------------------------------------------------------------

    def as_a2a_agent_card(self) -> Dict[str, Any]:
        """Return an A2A-compatible Agent Card JSON object.

        This is the format described in the A2A specification for agent
        discovery (served from ``.well-known/agent.json``).  It extends
        the tool spec with identity, capabilities, and endpoint information.
        """
        card: Dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "capabilities": [{"name": c} for c in self.capabilities],
            "tags": self.tags,
            "inputModes": ["text"],
            "outputModes": ["text"],
            "skills": [],
            "defaultInputModes": ["text"],
            "defaultOutputModes": ["text"],
        }
        if self.identity:
            card["urn"] = self.identity.urn
            if self.identity.url:
                card["url"] = self.identity.url
            if self.identity.public_key:
                card["publicKey"] = self.identity.public_key
            if self.identity.metadata:
                card["metadata"] = self.identity.metadata
        return card


# ---------------------------------------------------------------------------
# AgentManifest — internal representation of a single agent
# ---------------------------------------------------------------------------

@dataclass
class AgentManifest:
    """Normalized internal representation of an agent's manifest.

    Can be populated from:
    - A MAS manifest YAML file (``api_version: agent/v1``)
    - An inline agent dict in a MAS JSON config (``agents[i]``)
    - Any custom format via a ManifestContract loader plugin

    Fields mirror both sources — manifest metadata + MAS runtime config.
    """

    # Core identity
    agent_id: str
    name: str
    version: str = "0.1.0"
    description: str = ""
    """Routing-facing description from ``spec.description``.

    Used as AgentCard.description (what the orchestrator LLM reads in the
    ``delegate_to_<id>`` tool spec).  Optional in general; mandatory for
    subagents that are exposed as delegation tools.
    Falls back to ``role_description`` (legacy ``spec.role.description``),
    then ``intent``, then a generic default.
    """
    role_description: str = ""
    """Legacy routing-facing description from ``spec.role.description``.

    Deprecated in favour of ``spec.description``.  Kept for backward
    compatibility with manifests that still use ``spec.role`` as a dict.
    """

    intent: str = ""
    """Application-level purpose — shared context injected into the system prompt.

    Populated from ``spec.intent`` in the agent manifest.
    In multi-agent deployments, injected via overlay from the MAS config.
    Used as AgentCard description fallback when ``role_description`` is empty.
    """

    # Runtime configuration
    pattern_framework: str = "react"
    """Design pattern: ``orchestrator``, ``planner``, ``critic``, ``react``, etc."""

    llm_model: Optional[str] = None
    llm_api_base: Optional[str] = None

    # Artifact references (paths resolved relative to the config directory)
    instructions_ref: Optional[str] = None
    skills_ref: Optional[str] = None
    tools_ref: Optional[str] = None

    # Skills — flat list of skill names (v1: resolved implicitly from ./skills/)
    skills: List[str] = field(default_factory=list)

    # Context manager spec (raw dict, resolved by CMFactory at agent build time)
    context_manager_spec: Optional[Dict[str, Any]] = None
    """Raw ``spec.context_manager`` block from the manifest.

    Passed verbatim to ``CMFactory.create()`` by the agent builder so the
    builder can instantiate the right ``ConversationStrategy``.
    ``None`` → default (``StackConversation``, unbounded).
    """

    # Ontologies referenced by this agent
    ontologies: List[str] = field(default_factory=list)

    # Optional capabilities list (from spec.capabilities)
    capabilities: List[str] = field(default_factory=list)

    # Agent Card (for orchestrator delegation)
    card: Optional[AgentCard] = None
    """If None, a default AgentCard is derived automatically from agent identity."""

    # Raw source data (kept for round-trip serialization)
    _raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    # ------------------------------------------------------------------

    def get_card(self) -> AgentCard:
        """Return the AgentCard, deriving a default one if not explicitly set."""
        if self.card is not None:
            return self.card
        # Priority: spec.description (preferred) > spec.role.description (legacy)
        # > spec.intent (application purpose) > generic default.
        card_description = (
            self.description
            or self.role_description
            or self.intent
            or f"{self.name} specialist agent."
        )
        return AgentCard(
            agent_id=self.agent_id,
            name=self.name,
            description=card_description,
            capabilities=self.capabilities,
        )

    # ------------------------------------------------------------------
    # Convenience constructors (used by loaders)
    # ------------------------------------------------------------------

    @classmethod
    def from_inline_dict(cls, data: Dict[str, Any]) -> AgentManifest:
        """Build from an inline agent dict in a MAS JSON config.

        This is the dominant source format: each element of the ``agents[]``
        array in ``configs/*.json`` maps to one AgentManifest.
        """
        cap = data.get("capabilities", [])

        # Parse explicit card if declared
        card: Optional[AgentCard] = None
        if "card" in data:
            card_data = data["card"]
            card = AgentCard(
                agent_id=data["id"],
                name=data.get("name", data["id"]),
                description=card_data.get("description", ""),
                input_schema=card_data.get("input_schema", AgentCard.__dataclass_fields__["input_schema"].default_factory()),  # type: ignore[misc]
                output_schema=card_data.get("output_schema", AgentCard.__dataclass_fields__["output_schema"].default_factory()),  # type: ignore[misc]
                capabilities=card_data.get("capabilities", cap),
                tags=card_data.get("tags", []),
            )

        # design_pattern.type takes priority; pattern_framework is a legacy fallback
        dp_block = data.get("design_pattern")
        if isinstance(dp_block, dict):
            dp_type = dp_block.get("type") or dp_block.get("ref") or "react"
        else:
            dp_type = data.get("pattern_framework", "react")

        return cls(
            agent_id=data["id"],
            name=data.get("name", data["id"]),
            description=data.get("description", ""),
            pattern_framework=dp_type,
            llm_model=data.get("llm_model"),
            llm_api_base=data.get("llm_api_base"),
            instructions_ref=data.get("instructions_ref") or data.get("prompt_ref"),
            skills_ref=data.get("skills_ref"),
            tools_ref=data.get("tools_ref"),
            skills=data.get("skills", []),
            ontologies=data.get("ontologies", []),
            capabilities=cap if isinstance(cap, list) else list(cap),
            card=card,
            _raw=data,
        )

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AgentManifest:
        """Build from a parsed ``agent/v1`` YAML document.

        Expected top-level keys: ``api_version``, ``kind``, ``metadata``, ``spec``.
        """
        metadata = data.get("metadata", {})
        spec = data.get("spec", {})
        caps = [c["name"] for c in spec.get("capabilities", []) if "name" in c]

        card: Optional[AgentCard] = None
        if "card" in spec:
            cd = spec["card"]
            card = AgentCard(
                agent_id=metadata.get("name", ""),
                name=metadata.get("name", ""),
                description=cd.get("description", ""),
                input_schema=cd.get("input_schema", {}),
                output_schema=cd.get("output_schema", {}),
                capabilities=caps,
                tags=cd.get("tags", []),
            )

        # skills: flat list of names (v1) or legacy skills_refs list
        skills = spec.get("skills", [])
        if skills and isinstance(skills[0], dict):
            # legacy skills_refs format: [{name: ..., ...}] — extract names
            skills = [s["name"] for s in skills if "name" in s]

        # design_pattern: read type from spec.design_pattern OR spec.pattern_framework (legacy)
        dp_raw = spec.get("design_pattern")
        if isinstance(dp_raw, dict):
            pattern_framework = dp_raw.get("type") or dp_raw.get("ref") or "react"
        else:
            pattern_framework = spec.get("pattern_framework", "react")

        # models: first model's llm_model (structural intent)
        models_raw = spec.get("models", []) or []
        llm_model: Optional[str] = None
        if models_raw and isinstance(models_raw[0], dict):
            llm_model = models_raw[0].get("model")

        # intent: spec.intent (legacy) or spec.context.intent (new format)
        _context_raw = spec.get("context")
        _ctx_intent = _context_raw.get("intent", "") if isinstance(_context_raw, dict) else ""
        _intent = spec.get("intent", "") or _ctx_intent

        return cls(
            agent_id=metadata.get("name", ""),
            name=metadata.get("name", ""),
            version=metadata.get("version", "0.1.0"),
            description=spec.get("description", ""),
            intent=_intent,
            role_description=spec.get("role", {}).get("description", "") if isinstance(spec.get("role"), dict) else "",
            instructions_ref=(
                spec.get("role", {}).get("instructions_ref")
                if isinstance(spec.get("role"), dict) else None
            ),
            pattern_framework=pattern_framework,
            llm_model=llm_model,
            tools_ref=spec.get("tools_ref"),
            context_manager_spec=spec.get("context_manager") if isinstance(spec.get("context_manager"), dict) else None,
            skills=skills,
            ontologies=spec.get("ontologies", []),
            capabilities=caps,
            card=card,
            _raw=data,
        )

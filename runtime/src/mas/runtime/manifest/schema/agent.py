"""Schema for ``kind: Agent`` manifests (``apiVersion: mas/v1``).

This module is the authoritative source for valid field names in an agent
manifest.  The validator derives its allowed-field set from
``AgentSpec.known_fields()`` — no separate frozenset maintenance needed.

Machine-readable schema (JSON Schema Draft-07):
    ``agent-runtime/src/mas/runtime/manifest/schema/agent.schema.yaml``

Human-readable reference:
    ``docs/manifests/mas-manifest-reference.md`` § kind: Agent"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------


@dataclass
class AgentMetadata:
    """``metadata:`` block for ``kind: Agent``."""

    name: str
    """Agent ID — must match the workflow node ``id`` that references this agent."""

    version: str = "0.1.0"

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AgentMetadata":
        return cls(
            name=data.get("name", ""),
            version=data.get("version", "0.1.0"),
        )


# ---------------------------------------------------------------------------
# spec sub-sections
# ---------------------------------------------------------------------------


@dataclass
class ModelEntry:
    """A single entry in ``spec.models``."""

    id: str = "main"
    """Logical model ID within this agent.  Use ``main`` for the primary model."""

    model: str = ""
    """LiteLLM-style model string, e.g. ``vertex_ai/gemini-3-pro-preview``."""

    api_base: Optional[str] = None
    """Optional endpoint override (OpenAI-compatible proxy URL).  ``None`` = use default."""

    temperature: float = 0.7
    max_tokens: int = 2000
    modalities: List[str] = field(default_factory=lambda: ["text"])
    supports_tool_calling: bool = False
    supports_streaming: bool = False
    supports_realtime: bool = False
    context_window: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ModelEntry":
        return cls(
            id=data.get("id", "main"),
            model=data.get("model", ""),
            api_base=data.get("api_base"),
            temperature=data.get("temperature", 0.7),
            max_tokens=data.get("max_tokens", 2000),
            modalities=list(data.get("modalities") or ["text"]),
            supports_tool_calling=bool(data.get("supports_tool_calling", False)),
            supports_streaming=bool(data.get("supports_streaming", False)),
            supports_realtime=bool(data.get("supports_realtime", False)),
            context_window=data.get("context_window"),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class RoleSpec:
    """``spec.role`` block — the ONLY place for prompt configuration in ``kind: Agent``.

    Fields
    ------
    description:
        Routing-facing one-liner surfaced as the ``delegate_to_<id>`` tool
        description seen by the orchestrator's LLM.
        Write it from the delegator's perspective: "Call me when you need X.  I return Y."
        Used for AgentCard generation; falls back to ``spec.intent`` when empty.

    instructions:
        Inline system prompt — the full text injected before every LLM call.
        **Mutually exclusive** with ``instructions_ref``.

    instructions_ref:
        External reference to the system prompt.  Two forms:

        * Local file:  ``./prompts/broker.md``  (Markdown or plain text, Jinja2 supported)
        * PromptBundle entry:  ``bundle://<bundle-name>/<entry-key>``
          (e.g. ``bundle://sre-prompts/broker-role``)

        **Mutually exclusive** with ``instructions``.
    """

    description: str = ""
    """Routing-facing description — what the orchestrator LLM reads."""

    instructions: str = ""
    """Inline system prompt.  Mutually exclusive with ``instructions_ref``."""

    instructions_ref: Optional[str] = None
    """Path or XPointer reference to the system prompt.  Mutually exclusive with ``instructions``.

    Forms:

    * Plain text file: ``./prompts/broker.md``
    * PromptBundle entry: ``./prompts/sre-prompts.yaml#broker-role``
      (file must be a ``kind: PromptBundle`` YAML; ``#broker-role`` selects the entry key).
    """

    examples: List["ExampleEntry"] = field(default_factory=list)
    """Few-shot examples for this agent's role.

    Each entry is either an inline ``prompt``/``response`` pair,
    a plain YAML list file (``ref: ./examples/qa.yaml``), or a PromptBundle
    few-shot entry (``ref: ./prompts/sre.yaml#broker-examples``).
    """

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RoleSpec":
        examples_raw = data.get("examples", []) or []
        return cls(
            description=data.get("description", ""),
            instructions=data.get("instructions", ""),
            instructions_ref=data.get("instructions_ref"),
            examples=[ExampleEntry.from_dict(e) for e in examples_raw],
        )


@dataclass
class DesignPatternSpec:
    """``spec.design_pattern`` block.

    Either ``type`` (builtin shorthand) or ``ref`` (unified locator) must be
    set.  When both are set, ``ref`` takes priority.

    ``type`` is equivalent to a bare-name ``ref`` — it resolves via ``DPFactory``.
    """

    type: Optional[str] = None
    """Builtin name shorthand — mutually exclusive with ``ref``.

    ``react`` | ``cot`` | ``cot_native`` | ``plan_execute`` | ``tree_of_thoughts``
    | ``accumulator`` | role aliases (``analyst``, ``critic``, …).
    Equivalent to ``ref: <bare-name>``."""

    ref: Optional[str] = None
    """Unified plugin locator — mutually exclusive with ``type``.

    Forms (by scheme prefix):

    * Bare name: ``react``  → DPFactory registry
    * Local path: ``./plugins/my_dp.py``
    * Python module: ``module://mas.runtime.plugins.dp_react.ReactDP``
    * OCI: ``oci://registry.mas.io/patterns/cot:1.0.0@sha256:abc``
    """

    params: Dict[str, Any] = field(default_factory=dict)
    """Pattern-specific parameters (e.g. ``max_steps`` for CoT)."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DesignPatternSpec":
        return cls(
            type=data.get("type"),
            ref=data.get("ref"),
            params=data.get("params", {}),
        )

    def resolved_ref(self) -> str:
        """Return the effective ref string.

        Priority: ``ref`` > ``type`` > ``"react"`` (builtin default).
        """
        return self.ref or self.type or "react"


@dataclass
class ContextManagerSpec:
    """``spec.context_manager`` block — context window management strategy.

    Controls how the conversation history is trimmed or compressed before each
    LLM call.  Defaults to ``stack`` (unbounded history, ``StackConversation``)
    when absent from the agent manifest.

    Builtin strategies: ``stack`` | ``sliding-window`` | ``summarising`` | ``full-history``
    """

    type: Optional[str] = None
    """Builtin name shorthand — mutually exclusive with ``ref``.

    ``stack`` | ``sliding-window`` | ``summarising`` | ``full-history``
    Equivalent to ``ref: <name>`` (bare-name form)."""

    ref: Optional[str] = None
    """Unified plugin locator — mutually exclusive with ``type``.
    Same forms as ``DesignPatternSpec.ref``."""

    params: Dict[str, Any] = field(default_factory=dict)
    """Strategy-specific constructor kwargs, e.g. ``{max_turns: 10}`` for sliding-window."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ContextManagerSpec":
        return cls(
            type=data.get("type"),
            ref=data.get("ref"),
            params=data.get("params", {}),
        )

    def resolved_ref(self) -> str:
        """Return the effective ref string.

        Priority: ``ref`` > ``type`` > ``"stack"`` (builtin default).
        """
        return self.ref or self.type or "stack"


@dataclass
class CollaborationSpec:
    """``spec.collaboration`` block — how this agent decides where to delegate.

    The topology (who this agent can route to) is declared in the MAS manifest
    via ``workflow.nodes[].delegates_to``.  ``collaboration`` declares the
    *decision engine* that operates on that topology at runtime.

    Builtin types
    -------------
    ``llm-delegator``
        The agent's LLM decides which neighbor(s) to delegate to via tool
        calling.  This is the canonical implementation of the *moderator*
        pattern.  When absent from a node that has ``delegates_to`` entries,
        the runtime defaults to ``none``.

    ``none`` (default)
        No active delegation.  The agent executes its own task and returns;
        any ``delegates_to`` edges are available but not automatically
        traversed.  Appropriate for leaf / specialist agents and for
        sequential pipeline nodes where the runtime handles pass-through.

    Custom types follow the same unified locator syntax as ``design_pattern``:
        ``module://my.package.MyCollaborationEngine``
    """

    type: Optional[str] = None
    """Builtin shorthand.  ``llm-delegator`` | ``none``.
    Equivalent to a bare-name ``ref``."""

    ref: Optional[str] = None
    """Unified plugin locator (same forms as ``DesignPatternSpec.ref``).
    Mutually exclusive with ``type``."""

    params: Dict[str, Any] = field(default_factory=dict)
    """Engine-specific constructor kwargs."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CollaborationSpec":
        return cls(
            type=data.get("type"),
            ref=data.get("ref"),
            params=data.get("params", {}),
        )

    def resolved_ref(self) -> str:
        """Return the effective ref string.  Priority: ref > type > 'none'."""
        return self.ref or self.type or "none"


@dataclass
class ExampleEntry:
    """One few-shot example — inline, by local file ref, or by PromptBundle ref.

    Injected into the context window before the first user message.

    Three forms:

    * **Inline** — supply ``prompt`` and ``response`` directly.
    * **Local file** — ``ref: ./examples/latency-spike.yaml``
      (YAML file containing a list of ``{prompt, response}`` pairs).
    * **XPointer or @lib** — ``ref: ./prompts/sre.yaml#broker-examples``
      or ``ref: @sre-prompts#broker-examples`` — PromptBundle entry with
      ``type: few-shot``; its ``items[]`` are expanded at runtime.
    """

    ref: Optional[str] = None
    """Ref to a plain YAML list file, an XPointer (``./bundle.yaml#key``),
    or a library ref (``@lib-name#key``)."""

    prompt: Optional[str] = None
    """Inline user-side prompt text."""

    response: Optional[str] = None
    """Inline expected response text."""

    @classmethod
    def from_dict(cls, data: Any) -> "ExampleEntry":
        if isinstance(data, str):
            return cls(ref=data)
        return cls(
            ref=data.get("ref"),
            prompt=data.get("prompt"),
            response=data.get("response"),
        )


# ---------------------------------------------------------------------------
# AgentSpec — the authoritative field list
# ---------------------------------------------------------------------------


@dataclass
class AgentSpec:
    """``spec:`` block for ``kind: Agent``.

    Adding a field here automatically makes it a recognised ``spec:`` key in
    the validator (via ``AgentSpec.known_fields()``).

    Separation rules
    ----------------
    - ``models[].model``       — structural intent only (no ``api_base``, no ``api_key_env``)
    - ``system_prompt``        — inline prompt (do NOT move to flavour / overlay)
    - ``tools_ref``            — logical name resolved by the infra ToolRegistry (no paths)
    - ``skills``               — flat list; names resolved from ``artifacts/skills/``
    """

    intent: str = ""
    """Application-level purpose of this agent — shared context injected into the system prompt.

    In single-agent deployments, written directly in the manifest.
    In multi-agent deployments, defined once in the MAS config and injected via overlay into every agent.
    Used as the AgentCard description fallback when ``role.description`` is empty."""

    role: Optional[RoleSpec] = None
    """Identity + prompt block — the ONLY place for system prompt configuration.

    ``role.description``      → routing-facing description for orchestrators; falls back to ``intent``.
    ``role.instructions``     → inline system prompt (XOR ``instructions_ref``).
    ``role.instructions_ref`` → external prompt reference (XOR ``instructions``).
    """

    models: List[ModelEntry] = field(default_factory=list)
    """Preferred model(s).  The first entry is used as the primary LLM.

    Accepted fields per entry: ``id``, ``model``, ``api_base``, ``temperature``,
    ``max_tokens``.

    When empty, the agent has no declared model preference and the runtime
    falls back to a hardcoded default (``gpt-4``).  In practice, always
    declare at least one entry.
    """

    design_pattern: Optional[DesignPatternSpec] = None
    """Reasoning strategy.  Defaults to ``react`` if absent."""

    context_manager: Optional[ContextManagerSpec] = None
    """Context window management strategy.  Defaults to ``stack`` (unbounded) when absent."""

    skills: List[str] = field(default_factory=list)
    """Flat list of skill names passed to the runtime skill plugin.
    The resolution path is configured externally (``skills_dir`` in the MAS config)."""

    tools: List[Dict[str, Any]] = field(default_factory=list)
    """Tool declarations for this agent.  Two forms are accepted per entry.

    **Form A — ref to a** ``kind: Tool`` **manifest (recommended)**::

        tools:
          - ref: ./tools/calculator.tool.yaml
          - ref: bundle://sre-tools/check-health   # ToolBundle entry

    ``ref`` accepts:
    - ``./path/to/tool.tool.yaml``        — relative path to a ``kind: Tool`` manifest
    - ``bundle://<bundle>/<tool-id>``     — named entry in a ``kind: ToolBundle``

    The ``kind: Tool`` manifest separates the semantic interface (parameters,
    descriptions, examples) from the implementation (module_path, class_name).
    This is the preferred form for tools used in production because the
    description and parameter contract are verifiable independently of the code.

    **Form B — inline anonymous (backward-compatible)**::

        tools:
          - kind: python          # python | mcp | openapi  (default: python)
            module_path: mas.runtime.tools.calculator_tool
            class_name: CalculatorTool
            priority: 100
            params: {}            # optional init kwargs

    ``kind: python``  — ``ToolContract`` subclass loaded via ``module_path``.
    ``kind: mcp``     — remote MCP tool; ``module_path`` → ``MCPClient`` adapter.
    ``kind: openapi`` — OpenAPI endpoint; ``module_path`` → ``OpenAPITool`` adapter.

    Both forms are additive with ``tools_ref`` — all may be set simultaneously.
    """

    tools_ref: Optional[str] = None
    """Logical tool-set name resolved by the infra manifest ``ToolRegistry``.

    The infra manifest maps this name to the actual JSON tool-index file path.
    **No file paths or extensions** — only a simple identifier such as
    ``sre-tools`` or ``backend-tools``.

    The infra manifest provides the mapping::

        kind: ToolRegistry
        spec:
          tools:
            - id: sre-tools
              path: artifacts/tools/sre-tools.json
    """

    collaboration: Optional[CollaborationSpec] = None
    """Collaboration / decision engine for this agent.

    Declares *how* this agent decides to route work to neighbors declared in
    ``workflow.nodes[].delegates_to``.

    ``llm-delegator`` — moderator pattern: LLM picks which neighbor to call.
    ``none`` (default) — leaf agent; no active delegation.
    """

    plugins: List[Dict[str, Any]] = field(default_factory=list)
    """Declarative plugin list to load into this agent's plugin registry.

    Each entry:

    * ``name``        — logical key for registry lookup / overlay merge.
      Defaults to ``class_name`` when omitted.
    * ``module_path`` — dotted Python module path (required).
    * ``class_name``  — plugin class name (required).
    * ``config``      — init kwargs passed as ``plugin_cls(**config)`` (default ``{}``).
    * ``priority``    — lower runs first within a hook chain (default ``100``).
    * ``enabled``     — set to ``false`` to disable without removing (default ``true``).

    Example::

        plugins:
          - name: guardrails
            module_path: my_plugins.guardrails_plugin
            class_name: GuardrailsPlugin
            config:
              blocked_words: []
            priority: 10
            enabled: true
          - name: mitm
            module_path: mas.runtime.plugins.mitm_plugin
            class_name: MITMPlugin
            config: {}
            priority: 50
    """

    @classmethod
    def known_fields(cls) -> frozenset:
        """Return the set of valid top-level ``spec:`` keys for agent manifests.

        Used by the validator instead of a hand-maintained frozenset.
        """
        return frozenset(f.name for f in dataclasses.fields(cls))

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AgentSpec":
        models_raw = data.get("models", []) or []
        dp_raw = data.get("design_pattern")
        role_raw = data.get("role")
        cm_raw = data.get("context_manager")
        collab_raw = data.get("collaboration")
        return cls(
            intent=data.get("intent", ""),
            role=RoleSpec.from_dict(role_raw) if isinstance(role_raw, dict) else None,
            models=[ModelEntry.from_dict(m) for m in models_raw if isinstance(m, dict)],
            design_pattern=DesignPatternSpec.from_dict(dp_raw) if isinstance(dp_raw, dict) else None,
            context_manager=ContextManagerSpec.from_dict(cm_raw) if isinstance(cm_raw, dict) else None,
            collaboration=CollaborationSpec.from_dict(collab_raw) if isinstance(collab_raw, dict) else None,
            skills=data.get("skills", []),
            tools=data.get("tools", []) or [],
            tools_ref=data.get("tools_ref"),
            plugins=data.get("plugins") or [],
        )


# ---------------------------------------------------------------------------
# Top-level document
# ---------------------------------------------------------------------------


@dataclass
class AgentDocument:
    """Parsed ``kind: Agent`` YAML document.

    This is the schema-layer representation — not the runtime ``AgentManifest``.
    Use ``YAMLMASLoader`` (via a ``mas.yaml``) or ``AgentLoader`` (standalone) to
    obtain a runtime ``AgentManifest``.
    """

    api_version: str
    metadata: AgentMetadata
    spec: AgentSpec

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AgentDocument":
        """Parse a raw YAML dict (output of ``yaml.safe_load()``)."""
        return cls(
            api_version=data.get("apiVersion", "agent/v1"),
            metadata=AgentMetadata.from_dict(data.get("metadata", {})),
            spec=AgentSpec.from_dict(data.get("spec", {})),
        )

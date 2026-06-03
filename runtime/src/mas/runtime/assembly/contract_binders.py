"""Contract binders — declarative manifest → contract resolution.

This module codifies the 1:1 mapping between manifest sections and contracts:

    ┌──────────────────────┐     ┌─────────────────────┐     ┌──────────────────┐
    │  Agent Manifest      │ ──→ │  Capability Binders │ ──→ │  Plugin instances │
    │  (WHAT the agent is) │     │  (design space)     │     │  implementing    │
    │                      │     │                     │     │  contracts       │
    │  spec.models[]       │     │  ModelBinder        │     │  ModelContract   │
    │  spec.tools[]        │     │  ToolBinder         │     │  ToolContract    │
    │  spec.memory         │     │  MemoryBinder       │     │  MemoryContract  │
    │  spec.context        │     │  ContextBinder      │     │  ContextContract │
    │  spec.design_pattern │     │  PatternBinder      │     │  DPContract      │
    └──────────────────────┘     └─────────────────────┘     └──────────────────┘

    ┌──────────────────────┐     ┌─────────────────────┐     ┌──────────────────┐
    │  Control Manifest    │ ──→ │  Control Binders    │ ──→ │  Plugin instances │
    │  (HOW it operates)   │     │  (governance)       │     │  implementing    │
    │                      │     │                     │     │  contracts       │
    │  spec.llm            │     │  LLMAccessBinder    │     │  ModelContract   │
    │  spec.budget         │     │  BudgetBinder       │     │  BudgetContract  │
    │  spec.mocking        │     │  MockBinder         │     │  ModelContract   │
    │  spec.plugins[]      │     │  PluginBinder       │     │  (any)           │
    └──────────────────────┘     └─────────────────────┘     └──────────────────┘

    ┌──────────────────────┐     ┌─────────────────────┐     ┌──────────────────┐
    │  Infra Manifest      │ ──→ │  Infra Binders      │ ──→ │  Plugin instances │
    │  (WHERE it runs)     │     │  (resources)        │     │  implementing    │
    │                      │     │                     │     │  contracts       │
    │  spec.proxy          │     │  ProxyBinder        │     │  endpoint config │
    │  spec.models         │     │  ModelMapBinder     │     │  name mapping    │
    │  spec.mcp_servers    │     │  MCPBinder          │     │  ToolContract    │
    └──────────────────────┘     └─────────────────────┘     └──────────────────┘

Usage:
    binders = resolve_binders(agent_manifest, control_manifest, infra_manifest)
    plugins = [b.bind() for b in binders]
    for plugin in plugins:
        agent.register_plugin(plugin)
"""

from __future__ import annotations

import importlib
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Base binder protocol
# ---------------------------------------------------------------------------


class ContractBinder(ABC):
    """Base class for manifest→contract binders.

    A binder knows how to read a specific manifest section and produce
    zero or more plugin instances that implement the corresponding contract.
    """

    # The contract type this binder targets (for validation/introspection)
    contract_type: Optional[str] = None

    # Manifest layer this binder belongs to
    layer: str = "capability"  # "capability" | "control" | "infra"

    @abstractmethod
    def bind(self, context: BindContext) -> List[Any]:
        """Produce plugin instances from the manifest section.

        Returns a list because some manifest entries expand to multiple
        plugins (e.g. memory bundles → memory plugin + context plugin).
        """
        ...

    @abstractmethod
    def applicable(self, context: BindContext) -> bool:
        """Return True if this binder has work to do given the manifest."""
        ...


@dataclass
class BindContext:
    """Context passed to binders during resolution.

    Carries all the information a binder needs to resolve its manifest
    section into concrete plugin instances.
    """

    # The full parsed manifest dict (agent.yaml content)
    manifest: Dict[str, Any] = field(default_factory=dict)

    # The spec section (shortcut for manifest.get("spec", {}))
    spec: Dict[str, Any] = field(default_factory=dict)

    # Directory containing the manifest file (for relative path resolution)
    manifest_dir: Path = field(default_factory=Path)

    # Resolved flavour manifest (control layer)
    flavour: Any = None  # FlavourManifest | None

    # Resolved infra manifest
    infra: Any = None  # InfraManifest | None

    # Agent ID
    agent_id: str = ""

    @classmethod
    def from_manifest(
        cls,
        config: Dict[str, Any],
        manifest_dir: Path,
        agent_id: str,
        flavour: Any = None,
    ) -> "BindContext":
        spec = config.get("spec", {})
        infra = getattr(flavour, "infra", None) if flavour else None
        return cls(
            manifest=config,
            spec=spec,
            manifest_dir=manifest_dir,
            flavour=flavour,
            infra=infra,
            agent_id=agent_id,
        )


# ---------------------------------------------------------------------------
# Capability binders (Agent Manifest → design space contracts)
# ---------------------------------------------------------------------------


class ModelBinder(ContractBinder):
    """spec.models[] → ModelSpec entries in the model registry."""

    contract_type = "model"
    layer = "capability"

    def applicable(self, context: BindContext) -> bool:
        return bool(context.spec.get("models") or context.spec.get("llm"))

    def bind(self, context: BindContext) -> List[Any]:
        """Returns ModelSpec dicts (not plugins — these configure the registry)."""
        from mas.runtime.contracts.model_contract import ModelSpec

        specs = []
        if "models" in context.spec:
            for ms in context.spec["models"]:
                specs.append(ModelSpec(
                    id=ms.get("id", "default"),
                    model=ms.get("model", "gpt-4"),
                    provider=ms.get("provider", "openai"),
                    temperature=ms.get("temperature", 0.7),
                    max_tokens=ms.get("max_tokens", 1500),
                    modalities=list(ms.get("modalities") or ["text"]),
                    supports_tool_calling=bool(ms.get("supports_tool_calling", False)),
                    supports_streaming=bool(ms.get("supports_streaming", False)),
                    supports_realtime=bool(ms.get("supports_realtime", False)),
                    context_window=ms.get("context_window"),
                    metadata=dict(ms.get("metadata") or {}),
                ))
        elif "llm" in context.spec:
            llm = context.spec["llm"]
            specs.append(ModelSpec(
                id="default",
                model=llm.get("model", "gpt-4"),
                provider=llm.get("provider", "openai"),
                temperature=llm.get("temperature", 0.7),
                max_tokens=llm.get("max_tokens", 1500),
            ))
        return specs


class PatternBinder(ContractBinder):
    """spec.design_pattern → DPContract plugin."""

    contract_type = "dp"
    layer = "capability"

    def applicable(self, context: BindContext) -> bool:
        return bool(context.spec.get("design_pattern", {}).get("type"))

    def bind(self, context: BindContext) -> List[Any]:
        from mas.runtime.contracts.dp_factory import DPFactory

        dp_spec = context.spec["design_pattern"]
        dp_type = dp_spec["type"]
        dp_params = dict(dp_spec.get("params", {}))

        # Inject objective/success_condition from spec
        for _field in ("objective", "success_condition"):
            if _field not in dp_params and _field in context.spec:
                dp_params[_field] = context.spec[_field]

        # External plugin registration
        plugin_path = dp_spec.get("plugin_path")
        if plugin_path:
            resolved = (context.manifest_dir / plugin_path).resolve()
            DPFactory.register_from_path(resolved, dp_type)

        return [DPFactory.create(dp_type, **dp_params)]


class ContextBinder(ContractBinder):
    """spec.context → ContextContract plugin(s)."""

    contract_type = "context"
    layer = "capability"

    def applicable(self, context: BindContext) -> bool:
        return "context" in context.spec

    def bind(self, context: BindContext) -> List[Any]:
        _context = context.spec["context"]
        plugins = []

        if isinstance(_context, dict):
            # New format: spec.context as key-value dict
            from mas.library.standard.plugins.context.default import DefaultContextPlugin
            plugins.append(DefaultContextPlugin(
                sections=_context,
                manifest_dir=str(context.manifest_dir),
            ))
        elif isinstance(_context, list) and _context:
            # Legacy list format
            from mas.library.standard.plugins.context.facet_provider import ContextFacetProvider
            from mas.runtime.contracts.context_facet import parse_facets_from_manifest
            facets = parse_facets_from_manifest(_context)
            if facets:
                plugins.append(ContextFacetProvider(
                    facets=facets,
                    manifest_dir=str(context.manifest_dir),
                ))

        return plugins


class MemoryBinder(ContractBinder):
    """spec.memory → MemoryContract plugin bundle."""

    contract_type = "memory"
    layer = "capability"

    # Known memory bundles (name → plugin specs)
    _BUNDLES: Dict[str, List[Dict[str, Any]]] = {
        "semantic": [
            {
                "module": "mas.library.standard.plugins.memory.memory_semantic",
                "class": "SemanticMemoryPlugin",
                "name": "semantic_memory",
                "priority": 60,
            },
        ],
        "semantic-persistent": [
            {
                "module": "mas.library.standard.plugins.memory.memory_semantic",
                "class": "SemanticMemoryPlugin",
                "name": "semantic_memory",
                "priority": 60,
                "params": {
                    "db_path": str(Path.home() / ".mas" / "memory" / "{agent_id}.sqlite"),
                },
            },
        ],
    }

    def applicable(self, context: BindContext) -> bool:
        return bool(context.spec.get("memory"))

    def bind(self, context: BindContext) -> List[Any]:
        _memory_spec = context.spec["memory"]
        names = [_memory_spec] if isinstance(_memory_spec, str) else list(_memory_spec)
        plugins = []

        for name in names:
            bundle = self._BUNDLES.get(name)
            if not bundle:
                logger.warning(
                    "Unknown memory type '%s' — skipped (available: %s)",
                    name, list(self._BUNDLES),
                )
                continue
            for entry in bundle:
                try:
                    mod = importlib.import_module(entry["module"])
                    cls = getattr(mod, entry["class"])
                    plugins.append(cls(**(entry.get("params") or {})))
                except Exception as exc:
                    logger.error(
                        "Failed to load memory plugin '%s': %s",
                        entry.get("name", name), exc,
                    )

        return plugins


# ---------------------------------------------------------------------------
# Control binders (Flavour/Control Manifest → governance contracts)
# ---------------------------------------------------------------------------


class LLMAccessBinder(ContractBinder):
    """Flavour spec.llm / spec.providers → ModelContract provider plugin."""

    contract_type = "model"
    layer = "control"

    def applicable(self, context: BindContext) -> bool:
        fm = context.flavour
        if fm is None:
            return False
        return bool(fm.use_mock or fm.select_provider("llm") or fm.has_llm)

    def bind(self, context: BindContext) -> List[Any]:
        import os

        fm = context.flavour
        if fm.use_mock:
            from mas.library.standard.plugins.llm.mock import MockModelAccess
            return [MockModelAccess()]

        prov = fm.select_provider("llm")
        if prov:
            from mas.library.standard.plugins.llm.openai import OpenAIModelAccess
            api_key = os.getenv(prov.api_key_env, "") if prov.api_key_env else ""
            if not api_key:
                raise RuntimeError(
                    f"API key env var {prov.api_key_env!r} is not set. "
                    "Export the variable before running the benchmark."
                )
            return [OpenAIModelAccess(api_base=prov.api_base, api_key=api_key)]

        if fm.has_llm:
            from mas.library.standard.plugins.llm.openai import OpenAIModelAccess
            api_key = os.getenv(fm.llm.api_key_env, "")
            if not api_key:
                raise RuntimeError(
                    f"API key env var {fm.llm.api_key_env!r} is not set. "
                    "Export the variable before running the benchmark."
                )
            return [OpenAIModelAccess(api_base=fm.llm.api_base, api_key=api_key)]

        return []


# ---------------------------------------------------------------------------
# Registry of all binders
# ---------------------------------------------------------------------------

# Ordered list: capability binders first, then control, then infra
CAPABILITY_BINDERS: List[Type[ContractBinder]] = [
    ModelBinder,
    PatternBinder,
    ContextBinder,
    MemoryBinder,
]

CONTROL_BINDERS: List[Type[ContractBinder]] = [
    LLMAccessBinder,
]

INFRA_BINDERS: List[Type[ContractBinder]] = []


def resolve_binders(context: BindContext) -> List[ContractBinder]:
    """Resolve all applicable binders for the given context.

    Returns instantiated binder objects that are applicable to the
    current manifest configuration. Call .bind() on each to get plugins.
    """
    all_binder_types = CAPABILITY_BINDERS + CONTROL_BINDERS + INFRA_BINDERS
    applicable = []
    for binder_type in all_binder_types:
        binder = binder_type()
        if binder.applicable(context):
            applicable.append(binder)
    return applicable

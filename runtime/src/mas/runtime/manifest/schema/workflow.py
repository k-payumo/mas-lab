"""Schema for ``kind: Workflow`` manifests (``api_version: workflow/v1``).

Defines the delegation topology — which agent delegates to which.
The YAML key in MAS manifests is ``workflow:``.

Machine-readable schema (JSON Schema Draft-07):
    ``agent-runtime/src/mas/runtime/manifest/schema/workflow.schema.yaml``

Human-readable reference:
    ``docs/manifests/mas-manifest-reference.md`` § kind: Workflow

Naming note
-----------
The class ``WorkflowSpec`` in this module is the schema-layer dataclass.
The runtime class ``WorkflowSpec`` in ``mas.runtime.manifest.workflow``
is the execution object.  The ``schema/__init__.py`` re-exports this class
as ``WorkflowSchemaSpec`` to avoid the name clash.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------


@dataclass
class WorkflowMetadata:
    """``metadata:`` block for ``kind: Workflow``."""

    name: str = ""
    description: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowMetadata":
        return cls(
            name=data.get("name", ""),
            description=data.get("description", ""),
        )


# ---------------------------------------------------------------------------
# spec sub-sections
# ---------------------------------------------------------------------------


@dataclass
class WorkflowNodeSpec:
    """A single node in ``spec.nodes``."""

    id: str
    """Node ID — must match the agent ``metadata.name`` declared in the MAS manifest."""

    agent: str = ""
    """Agent ID to bind to this node.  Defaults to ``id`` when absent."""

    role: str = "specialist"
    """Semantic role.  One of: ``broker``, ``specialist``, ``verifier``, ``human``, ``tool``."""

    delegates_to: List[str] = field(default_factory=list)
    """IDs of nodes this node can delegate sub-tasks to.
    Empty list → leaf node (no delegation).
    Only populated for ``broker`` / ``orchestrator`` nodes."""

    config: Dict[str, Any] = field(default_factory=dict)
    """Optional node-level config passed to the agent at startup."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowNodeSpec":
        return cls(
            id=data["id"],
            agent=data.get("agent", data["id"]),
            role=data.get("role", "specialist"),
            delegates_to=data.get("delegates_to", []),
            config=data.get("config", {}),
        )


@dataclass
class WorkflowEdgeSpec:
    """A directed edge in ``spec.edges`` for deterministic flows."""

    from_: str
    """Source node ID.  Stored as ``from_`` to avoid shadowing the Python keyword ``from``."""

    to: str
    """Target node ID."""

    condition: Optional[str] = None
    """Optional routing condition (Python-like expression evaluated at runtime)."""

    label: str = ""
    """Human-readable label describing when this edge fires."""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowEdgeSpec":
        return cls(
            from_=data["from"],
            to=data["to"],
            condition=data.get("condition"),
            label=data.get("label", ""),
        )

    def to_dict(self) -> Dict[str, Any]:
        """Round-trip back to YAML-compatible dict (restores ``from`` key name)."""
        d: Dict[str, Any] = {"from": self.from_, "to": self.to}
        if self.condition:
            d["condition"] = self.condition
        if self.label:
            d["label"] = self.label
        return d


# ---------------------------------------------------------------------------
# WorkflowSpec (schema layer)
# ---------------------------------------------------------------------------


@dataclass
class WorkflowSpec:
    """``spec:`` block for ``kind: Workflow`` / ``routing:`` in MAS manifests.

    Defines the delegation topology — which agent receives user input
    (``entry``) and which agents can delegate to which (``nodes``).

    Exported as ``WorkflowSchemaSpec`` in ``schema/__init__.py`` to avoid
    collision with the runtime ``WorkflowSpec`` in ``manifest.workflow``.
    """

    entry: str = ""
    """ID of the entry-point agent — receives the initial user prompt."""

    nodes: List[WorkflowNodeSpec] = field(default_factory=list)
    """All agent nodes and their delegation edges."""

    edges: List[WorkflowEdgeSpec] = field(default_factory=list)
    """Explicit routing edges (for deterministic / conditional flows).
    When absent, delegation is inferred from ``nodes[].delegates_to``."""

    context_schema: Dict[str, Any] = field(default_factory=dict)
    """Optional JSON-Schema fragment describing shared context keys."""

    type: str = ""
    """Legacy field — accepted for backward compatibility but not consumed.
    Canonical values: ``llm-routed | sequential | hybrid | single``.
    Deprecated aliases ``autonomous`` and ``deterministic`` still accepted."""

    @classmethod
    def known_fields(cls) -> frozenset:
        return frozenset(f.name for f in dataclasses.fields(cls))

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowSpec":
        return cls(
            entry=data.get("entry", ""),
            nodes=[WorkflowNodeSpec.from_dict(n) for n in data.get("nodes", [])],
            edges=[WorkflowEdgeSpec.from_dict(e) for e in data.get("edges", [])],
            context_schema=data.get("context_schema", {}),
            type=data.get("type", ""),
        )


# ---------------------------------------------------------------------------
# Top-level document
# ---------------------------------------------------------------------------


@dataclass
class WorkflowDocument:
    """Parsed ``kind: Workflow`` YAML document (schema layer)."""

    api_version: str
    metadata: WorkflowMetadata
    spec: WorkflowSpec

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowDocument":
        return cls(
            api_version=data.get("apiVersion", "workflow/v1"),
            metadata=WorkflowMetadata.from_dict(data.get("metadata", {})),
            spec=WorkflowSpec.from_dict(data.get("spec", {})),
        )

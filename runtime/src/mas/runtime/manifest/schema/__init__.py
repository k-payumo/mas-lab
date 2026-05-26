"""Schema classes for MAS framework manifests.

This package defines typed dataclasses that mirror the YAML structure
of every manifest kind supported by the MAS framework.

Three layers separate the manifest lifecycle:

1. **Schema** (this package) — typed dataclasses whose field names and
   docstrings are the authoritative source for valid YAML keys.
   - ``from_dict(data)`` parses raw YAML dicts with tolerance for unknown fields.
   - ``known_fields()`` returns the set of valid ``spec:`` keys — used by the
     validator instead of hand-maintained frozensets.

2. **Runtime objects** (``mas_manifest.py``, ``agent_manifest.py``, …) — fully
   resolved, cross-referenced, ready-to-use objects.

3. **Legacy** (``legacy/`` sub-package) — typed dataclasses for the old JSON
   ``configs/*.json`` format plus migration utilities.

Usage::

    from mas.runtime.manifest.schema import MASDocument, AgentDocument

    with open("mas.yaml") as f:
        doc = MASDocument.from_dict(yaml.safe_load(f))
    print(doc.metadata.name)
    print(doc.spec.workflow)
"""

from mas.runtime.manifest.schema.agent import (
    AgentDocument,
    AgentMetadata,
    AgentSpec,
    DesignPatternSpec,
    ModelEntry,
)
from mas.runtime.manifest.schema.mas import (
    AgentRef,
    MASDocument,
    MASIntent,
    MASIntentSkill,
    MASMetadata,
    MASSpec,
)
from mas.runtime.manifest.schema.overlay import (
    AgentContextPolicy,
    ContextKeyRequirement,
    ContextPolicySpec,
    OverlayDocument,
    OverlayMetadata,
    OverlaySpec,
)
from mas.runtime.manifest.schema.prompt_bundle import (
    PromptBundleDocument,
    PromptBundleSpec,
    PromptEntry,
)
from mas.runtime.manifest.schema.tool import (
    ToolDocument,
    ToolEvent,
    ToolImpl,
    ToolParameter,
    ToolSpec,
)
from mas.runtime.manifest.schema.tool_bundle import (
    ToolBundleDocument,
    ToolBundleSpec,
    ToolEntry,
)
from mas.runtime.manifest.schema.workflow import (
    WorkflowDocument,
    WorkflowEdgeSpec,
    WorkflowNodeSpec,
)
from mas.runtime.manifest.schema.workflow import (
    WorkflowSpec as WorkflowSchemaSpec,
)
from mas.runtime.manifest.schema.workspace import (
    MasCtlConfig,
    MasLabConfig,
    WorkspaceDocument,
)

__all__ = [
    # MAS
    "MASDocument", "MASMetadata", "MASSpec", "AgentRef", "MASIntentSkill", "MASIntent",
    # Agent
    "AgentDocument", "AgentMetadata", "AgentSpec", "ModelEntry", "DesignPatternSpec",
    # Workflow
    "WorkflowDocument", "WorkflowSchemaSpec", "WorkflowNodeSpec", "WorkflowEdgeSpec",
    # Overlay
    "OverlayDocument", "OverlayMetadata", "OverlaySpec",
    "ContextPolicySpec", "AgentContextPolicy", "ContextKeyRequirement",
    # Workspace
    "WorkspaceDocument", "MasCtlConfig", "MasLabConfig",
    # PromptBundle
    "PromptBundleDocument", "PromptBundleSpec", "PromptEntry",
    # ToolBundle
    "ToolBundleDocument", "ToolBundleSpec", "ToolEntry",
    # Tool (standalone kind: Tool manifest)
    "ToolDocument", "ToolSpec", "ToolParameter", "ToolImpl", "ToolEvent",
]

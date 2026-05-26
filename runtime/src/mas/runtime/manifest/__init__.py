"""Manifest package — typed representations of agent and MAS manifests.

Public API::

    from mas.runtime.manifest import AgentManifest, AgentCard
    from mas.runtime.manifest import MASManifest
    from mas.runtime.manifest import WorkflowSpec, WorkflowNode, WorkflowEdge
    from mas.runtime.manifest import FlowType, NodeRole
    from mas.runtime.manifest import WorkflowContext
    from mas.runtime.manifest.contract import get_mas_loader, get_agent_loader
    from mas.runtime.manifest import ManifestValidationError, validate_separation
    from mas.runtime.manifest import ValidatorFactory, VersionedValidator, V1Validator, LegacyValidator
    from mas.runtime.manifest import SeparationValidator, AgentSeparationValidator

Quickstart::

    # Load a MAS config (auto-derives workflow for legacy configs)
    from mas.runtime.manifest.contract import get_mas_loader
    mas = get_mas_loader("json").load_mas("configs/baseline.json")
    wf = mas.ensure_workflow()
    entry = wf.entry_node()   # WorkflowNode(id='sre', role=<NodeRole.BROKER>)

    # Load an OASF agent manifest (validates model/access separation by default)
    from mas.runtime.manifest.contract import get_agent_loader
    agent = get_agent_loader("oasf").load_agent("agents/sre.yaml")
    card = agent.get_card()   # AgentCard ready for delegate_to_ tool injection

    # Disable validation globally for tests
    import os; os.environ["MAS_MANIFEST_VALIDATE"] = "0"
"""

from mas.runtime.manifest.agent_manifest import AgentCard, AgentIdentity, AgentManifest
from mas.runtime.manifest.flavour_manifest import FlavourManifest
from mas.runtime.manifest.infra_manifest import (
    EndpointSpec,
    InfraManifest,
    MCPServerSpec,
    ModelDefaults,
    ModelsSpec,
    ProxySpec,
    TokenRef,
)
from mas.runtime.manifest.mas_manifest import MASManifest
from mas.runtime.manifest.validator import (
    AgentManifestValidator,
    AgentSeparationValidator,
    FlavourManifestValidator,
    FlavourSeparationValidator,
    LegacyValidator,
    ManifestValidationError,
    # Backward-compatible aliases for the separation validators
    ManifestValidator,
    MASManifestValidator,
    MASSeparationValidator,
    OverlayManifestValidator,
    OverlaySeparationValidator,
    # Separation validators (step 3) — enforce model/access field ownership
    SeparationValidator,
    V1Validator,
    ValidatorFactory,
    # Versioned validators + factory
    VersionedValidator,
    # Public entry points
    validate_separation,
)
from mas.runtime.manifest.workflow import (
    FlowType,
    NodeRole,
    WorkflowContext,
    WorkflowEdge,
    WorkflowNode,
    WorkflowSpec,
)

__all__ = [
    "AgentManifest",
    "AgentCard",
    "AgentIdentity",
    "MASManifest",
    "WorkflowSpec",
    "WorkflowNode",
    "WorkflowEdge",
    "WorkflowContext",
    "FlowType",
    "NodeRole",
    "InfraManifest",
    "MCPServerSpec",
    "EndpointSpec",
    "TokenRef",
    "ProxySpec",
    "ModelsSpec",
    "ModelDefaults",
    "FlavourManifest",
    "ManifestValidationError",
    # Separation validators
    "SeparationValidator",
    "AgentSeparationValidator",
    "FlavourSeparationValidator",
    "MASSeparationValidator",
    "OverlaySeparationValidator",
    # Backward-compat aliases
    "ManifestValidator",
    "AgentManifestValidator",
    "FlavourManifestValidator",
    "MASManifestValidator",
    "OverlayManifestValidator",
    # Versioned validators + factory
    "VersionedValidator",
    "ValidatorFactory",
    "V1Validator",
    "LegacyValidator",
    "validate_separation",
]

"""Pydantic models for MAS framework manifests.

This package provides strongly-typed Pydantic v2 models for all manifest kinds:
- Agent manifests (apiVersion: mas/v1, kind: Agent)
- Flavour manifests (apiVersion: flavour/v1, kind: Flavour)
- Infrastructure manifests (apiVersion: infra/v1, kind: LLMProxy|LLMLocal|...)
- MAS manifests (apiVersion: mas/v1, kind: MAS)
- Workflow manifests (apiVersion: mas/v1, kind: Workflow)
- Overlay manifests (apiVersion: overlay/v1, kind: Overlay)

Benefits over dataclasses:
- Automatic validation with clear error messages
- Type coercion (str → int, dict → nested models)
- Native YAML/JSON serialization via .model_dump()
- JSON Schema generation via .model_json_schema()
- Field validation via Field(ge=, le=, pattern=, ...)
- Computed fields via @computed_field

Migration strategy:
1. Create Pydantic models in parallel to existing dataclasses
2. Add compatibility layer: MyModel.from_dataclass(old_obj)
3. Gradually switch runtime code to use Pydantic models
4. Remove old dataclasses and validator.py once migration complete
"""

from mas.runtime.manifest.models.agent import AgentManifestModel
from mas.runtime.manifest.models.flavour import FlavourManifestModel
from mas.runtime.manifest.models.infra import InfraManifestModel

__all__ = [
    "AgentManifestModel",
    "FlavourManifestModel",
    "InfraManifestModel",
]

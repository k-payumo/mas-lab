"""Pydantic models for Agent manifests (apiVersion: mas/v1, kind: Agent).

Example usage:
    import yaml
    from mas.runtime.manifest.models import AgentManifestModel
    
    # Load and validate from YAML
    with open("agents/planner.yaml") as f:
        data = yaml.safe_load(f)
        agent = AgentManifestModel.model_validate(data)
    
    # Access validated fields
    print(f"Agent: {agent.metadata.name}")
    print(f"Role: {agent.spec.role.instructions[:100]}")
    
    # Validate models list
    for model in agent.spec.models:
        print(f"Model: {model.model}, temp={model.temperature}")
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Spec components
# ---------------------------------------------------------------------------


class ModelEntryModel(BaseModel):
    """A single model entry in spec.models[]."""
    
    id: str = Field(
        default="main",
        description="Logical model ID within this agent (use 'main' for primary)"
    )
    model: str = Field(
        ...,
        description="LiteLLM-style model string (e.g. vertex_ai/gemini-3-pro-preview)"
    )
    api_base: Optional[str] = Field(
        default=None,
        description="Optional endpoint override (resolved from infra manifest if None)"
    )
    temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
        description="Sampling temperature"
    )
    max_tokens: int = Field(
        default=2000,
        ge=1,
        description="Maximum response tokens"
    )
    modalities: List[str] = Field(
        default_factory=lambda: ["text"],
        description="Supported modalities (text, image, audio, video)"
    )
    supports_tool_calling: bool = Field(
        default=False,
        description="Whether this model supports function/tool calling"
    )
    supports_streaming: bool = Field(
        default=False,
        description="Whether this model supports streaming responses"
    )
    supports_realtime: bool = Field(
        default=False,
        description="Whether this model supports realtime bidirectional communication"
    )
    context_window: Optional[int] = Field(
        default=None,
        description="Context window size in tokens"
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Additional model metadata"
    )


class RoleSpecModel(BaseModel):
    """Role specification for the agent's system prompt."""
    
    description: str = Field(
        default="",
        description="Routing-facing description for delegation (shown in delegate_to_<id> tool)"
    )
    instructions: Optional[str] = Field(
        default=None,
        description="Inline system prompt text (mutually exclusive with instructions_ref)"
    )
    instructions_ref: Optional[str] = Field(
        default=None,
        description="Path to instructions file (mutually exclusive with instructions)"
    )
    
    @field_validator("instructions", mode="before")
    @classmethod
    def validate_instructions_xor(cls, v, info):
        """Ensure instructions and instructions_ref are mutually exclusive."""
        if v is not None and info.data.get("instructions_ref"):
            raise ValueError(
                "spec.role.instructions and spec.role.instructions_ref are mutually exclusive. "
                "Use one or the other, not both."
            )
        return v


class DesignPatternSpecModel(BaseModel):
    """Design pattern configuration."""
    
    type: Literal["react", "cot", "orchestrator", "planner", "critic"] = Field(
        default="react",
        description="Agent design pattern (default: react)"
    )
    config: Dict[str, Any] = Field(
        default_factory=dict,
        description="Pattern-specific configuration"
    )


class ContextManagerSpecModel(BaseModel):
    """Context manager configuration."""
    
    strategy: Literal["stack", "windowed", "summary"] = Field(
        default="stack",
        description="Conversation context strategy"
    )
    max_turns: Optional[int] = Field(
        default=None,
        description="Maximum conversation turns to retain"
    )
    config: Dict[str, Any] = Field(
        default_factory=dict,
        description="Strategy-specific configuration"
    )


# ---------------------------------------------------------------------------
# Top-level Agent manifest
# ---------------------------------------------------------------------------


class AgentMetadataModel(BaseModel):
    """Metadata for Agent manifest."""
    
    name: str = Field(
        ...,
        description="Agent ID (must match workflow node id if used in MAS)"
    )
    version: str = Field(
        default="0.1.0",
        description="Agent version (semver format)"
    )


class AgentSpecModel(BaseModel):
    """Spec section of Agent manifest."""
    
    role: RoleSpecModel = Field(
        default_factory=RoleSpecModel,
        description="Agent role and system prompt configuration"
    )
    description: str = Field(
        default="",
        description="Agent description (used for routing and delegation)"
    )
    intent: str = Field(
        default="",
        description="Application-level purpose injected into system prompt"
    )
    models: List[ModelEntryModel] = Field(
        default_factory=list,
        description="Model configurations for this agent"
    )
    design_pattern: DesignPatternSpecModel = Field(
        default_factory=DesignPatternSpecModel,
        description="Design pattern configuration"
    )
    context_manager: Optional[ContextManagerSpecModel] = Field(
        default=None,
        description="Context management strategy"
    )
    skills: List[str] = Field(
        default_factory=list,
        description="List of skill names to load"
    )
    skills_ref: Optional[str] = Field(
        default=None,
        description="Path to skills directory"
    )
    tools: List[str] = Field(
        default_factory=list,
        description="List of tool names to enable"
    )
    tools_ref: Optional[str] = Field(
        default=None,
        description="Path to tools JSON bundle"
    )
    plugins: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Declarative plugin list (module_path, class_name, config)"
    )
    ontologies: List[str] = Field(
        default_factory=list,
        description="Ontology references"
    )
    capabilities: List[str] = Field(
        default_factory=list,
        description="Agent capability list"
    )
    context: Dict[str, Any] = Field(
        default_factory=dict,
        description="Free-form context dict (can be set via --set CLI flags)"
    )
    
    @field_validator("models", mode="before")
    @classmethod
    def ensure_main_model(cls, v):
        """Ensure at least one model with id='main' exists if models list is not empty."""
        if not v:
            return v
        # Check if 'main' model exists
        has_main = any(
            (m.get("id") if isinstance(m, dict) else m.id) == "main"
            for m in v
        )
        if not has_main:
            import warnings
            warnings.warn(
                "spec.models[] should contain at least one model with id='main'",
                UserWarning,
                stacklevel=2
            )
        return v


class AgentManifestModel(BaseModel):
    """Complete Agent manifest (apiVersion: mas/v1, kind: Agent)."""
    
    apiVersion: Literal["mas/v1", "oasf.mas/v1alpha1"] = Field(
        default="mas/v1",
        alias="api_version"
    )
    kind: Literal["Agent"] = "Agent"
    metadata: AgentMetadataModel
    spec: AgentSpecModel = Field(default_factory=AgentSpecModel)
    
    model_config = {
        "populate_by_name": True,
        "extra": "allow",
    }
    
    @classmethod
    def from_yaml_file(cls, path: str) -> "AgentManifestModel":
        """Load and validate an Agent manifest from a YAML file."""
        import yaml
        from pathlib import Path
        
        with open(path) as f:
            data = yaml.safe_load(f)
        return cls.model_validate(data)
    
    def to_yaml_file(self, path: str) -> None:
        """Export Agent manifest to a YAML file."""
        import yaml
        from pathlib import Path
        
        data = self.model_dump(mode="json", exclude_none=True, by_alias=True)
        Path(path).write_text(yaml.dump(data, sort_keys=False, default_flow_style=False))

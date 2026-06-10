"""Pydantic models for Flavour manifests (apiVersion: flavour/v1).

Example usage:
    import yaml
    from mas.runtime.manifest.models import FlavourManifestModel
    
    # Load and validate from YAML
    with open("flavours/local.yaml") as f:
        data = yaml.safe_load(f)
        flavour = FlavourManifestModel.model_validate(data)
    
    # Access validated fields
    print(f"Provider: {flavour.spec.llm.provider}")
    print(f"Temperature: {flavour.spec.llm.temperature}")
    
    # Export back to dict
    flavour_dict = flavour.model_dump(exclude_none=True)
    
    # Generate JSON Schema
    schema = FlavourManifestModel.model_json_schema()
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Nested spec components
# ---------------------------------------------------------------------------


class LLMSpecModel(BaseModel):
    """LLM configuration within a Flavour."""
    
    provider: Literal["openai", "mock"] = Field(
        default="openai",
        description="LLM provider type (openai for OpenAI-compatible, mock for testing)"
    )
    model: Optional[str] = Field(
        default=None,
        description="DEPRECATED: Model selection belongs in Agent manifest spec.models, not Flavour"
    )
    api_base: Optional[str] = Field(
        default=None,
        description="DEPRECATED: api_base belongs in infra/v1 LLMProxy manifest, not Flavour"
    )
    api_key_env: str = Field(
        default="OPENAI_API_KEY",
        description="Environment variable name holding the API key"
    )
    temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
        description="Sampling temperature for LLM responses"
    )
    max_tokens: int = Field(
        default=2000,
        ge=1,
        description="Maximum tokens for LLM responses"
    )
    
    @field_validator("model", mode="before")
    @classmethod
    def validate_model_deprecated(cls, v):
        """Warn if model is set in Flavour (should be in Agent manifest)."""
        if v is not None:
            import warnings
            warnings.warn(
                "spec.llm.model in Flavour is deprecated. "
                "Move model selection to Agent manifest spec.models[]",
                DeprecationWarning,
                stacklevel=2
            )
        return v


class AgentSkillsSpecModel(BaseModel):
    """Skills backend configuration."""
    
    backend: Literal["auto", "llamaindex", "keyword", "none"] = Field(
        default="auto",
        description="Skills backend: auto (RAG if embed_model set, else keyword), llamaindex, keyword, none"
    )
    embed_model: Optional[str] = Field(
        default=None,
        description="Embedding model for RAG-based skills (e.g. bedrock/amazon.titan-embed-text-v2:0)"
    )
    embed_api_base: Optional[str] = Field(
        default=None,
        description="Optional embedding API endpoint override"
    )
    embed_api_key_env: Optional[str] = Field(
        default=None,
        description="Environment variable for embedding API key"
    )


class AgentCommSpecModel(BaseModel):
    """Agent communication configuration."""
    
    protocol: Literal["local", "http", "grpc"] = Field(
        default="local",
        description="Agent communication protocol"
    )
    mode: Literal["local", "distributed"] = Field(
        default="local",
        description="Deployment mode"
    )
    emulation: bool = Field(
        default=True,
        description="Enable emulation mode for agent delegation"
    )


class ToolsSpecModel(BaseModel):
    """Tool configuration."""
    
    mcp_enabled: bool = Field(
        default=False,
        description="Enable Model Context Protocol (MCP) tool servers"
    )
    allowed: List[str] = Field(
        default_factory=lambda: ["*"],
        description="List of allowed tool names or patterns (* = all)"
    )


class MockingSpecModel(BaseModel):
    """Mocking configuration for testing."""
    
    enabled: bool = Field(
        default=False,
        description="Enable mocking mode (no real LLM calls)"
    )


class TelemetrySpecModel(BaseModel):
    """Telemetry configuration."""
    
    backend: Literal["file", "none"] = Field(
        default="file",
        description="Telemetry backend"
    )
    path: str = Field(
        default="logs/",
        description="Path for file-based telemetry logs"
    )


class ObservabilitySpecModel(BaseModel):
    """Observability plugins configuration."""
    
    plugins: List[str] = Field(
        default_factory=lambda: ["native"],
        description="List of observability plugins (native, otel, observe-sdk)"
    )
    otlp_endpoint_env: Optional[str] = Field(
        default=None,
        description="Environment variable for OTLP endpoint"
    )
    trace_content: bool = Field(
        default=True,
        description="Include message content in traces"
    )
    
    @field_validator("plugins", mode="before")
    @classmethod
    def normalize_plugins(cls, v):
        """Normalize observability plugin names."""
        if isinstance(v, str):
            v = [v]
        # Normalize names: observe_sdk → observe-sdk, otel_sdk → otel
        normalized = []
        for plugin in v:
            if plugin == "observe_sdk":
                normalized.append("observe-sdk")
            elif plugin == "otel_sdk":
                normalized.append("otel")
            else:
                normalized.append(plugin)
        # Ensure native is always first if present
        if "native" in normalized:
            normalized.remove("native")
            normalized.insert(0, "native")
        return normalized


class ProviderSpecModel(BaseModel):
    """Provider specification for multi-provider setups."""
    
    id: str = Field(
        ...,
        description="Unique provider ID",
        alias="name"  # Accept both 'id' and 'name'
    )
    api_base: Optional[str] = Field(
        default=None,
        description="API endpoint base URL"
    )
    api_key_env: str = Field(
        default="OPENAI_API_KEY",
        description="Environment variable for API key"
    )
    locality: Literal["local", "remote"] = Field(
        default="remote",
        description="Provider locality (local or remote)"
    )
    cost_tier: Literal["free", "paid"] = Field(
        default="paid",
        description="Cost tier for this provider"
    )
    priority: int = Field(
        default=0,
        description="Provider priority (higher = preferred)"
    )
    model: Optional[str] = Field(
        default=None,
        description="Default model for this provider",
        alias="llm_model"
    )
    embed_model: Optional[str] = Field(
        default=None,
        description="Embedding model for this provider"
    )
    
    model_config = {
        "populate_by_name": True,  # Accept both field name and alias
    }


# ---------------------------------------------------------------------------
# Top-level Flavour manifest
# ---------------------------------------------------------------------------


class FlavourMetadataModel(BaseModel):
    """Metadata for Flavour manifest."""
    
    name: str = Field(
        ...,
        description="Flavour name (typically matches filename without .yaml)"
    )
    description: str = Field(
        default="",
        description="Human-readable description of this flavour"
    )


class FlavourSpecModel(BaseModel):
    """Spec section of Flavour manifest."""
    
    llm: LLMSpecModel = Field(default_factory=LLMSpecModel)
    skills: AgentSkillsSpecModel = Field(default_factory=AgentSkillsSpecModel)
    agent_comm: AgentCommSpecModel = Field(default_factory=AgentCommSpecModel)
    tools: ToolsSpecModel = Field(default_factory=ToolsSpecModel)
    mocking: MockingSpecModel = Field(default_factory=MockingSpecModel)
    telemetry: TelemetrySpecModel = Field(default_factory=TelemetrySpecModel)
    observability: ObservabilitySpecModel = Field(default_factory=ObservabilitySpecModel)
    providers: List[ProviderSpecModel] = Field(
        default_factory=list,
        description="DEPRECATED: infrastructure coordinates belong in infra/v1, not Flavour."
    )
    prefer_local: bool = Field(
        default=False,
        description="Prefer local providers over remote"
    )
    config: Dict[str, Any] = Field(
        default_factory=dict,
        description="Free-form deployment configuration"
    )
    tool_providers: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict,
        description="Tool provider mappings"
    )
    plugins: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Declarative plugin list"
    )


class FlavourManifestModel(BaseModel):
    """Complete Flavour manifest (apiVersion: flavour/v1, kind: Flavour)."""
    
    apiVersion: Literal["flavour/v1"] = Field(
        default="flavour/v1",
        alias="api_version"
    )
    kind: Literal["Flavour"] = "Flavour"
    metadata: FlavourMetadataModel
    spec: FlavourSpecModel = Field(default_factory=FlavourSpecModel)
    
    model_config = {
        "populate_by_name": True,  # Accept both snake_case and camelCase
        "extra": "allow",  # Allow unknown fields (forward compatibility)
    }
    
    @classmethod
    def from_yaml_file(cls, path: str) -> "FlavourManifestModel":
        """Load and validate a Flavour manifest from a YAML file."""
        import yaml
        from pathlib import Path
        
        with open(path) as f:
            data = yaml.safe_load(f)
        return cls.model_validate(data)
    
    def to_yaml_file(self, path: str) -> None:
        """Export Flavour manifest to a YAML file."""
        import yaml
        from pathlib import Path
        
        data = self.model_dump(mode="json", exclude_none=True, by_alias=True)
        Path(path).write_text(yaml.dump(data, sort_keys=False, default_flow_style=False))

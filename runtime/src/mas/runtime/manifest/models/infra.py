"""Pydantic models for Infrastructure manifests (apiVersion: infra/v1).

Supports multiple kinds:
- kind: LLMProxy — remote LLM proxy endpoint
- kind: LLMLocal — local inference endpoint (e.g. Ollama)
- kind: MCPRegistry — MCP server registry
- kind: InfraBundle — meta-manifest that includes other infra files

Example usage:
    from mas.runtime.manifest.models import InfraManifestModel
    
    # Load and validate
    infra = InfraManifestModel.from_yaml_file("infra/llm-proxy.yaml")
    
    # Access validated fields
    print(f"Proxy URL: {infra.spec.proxy.api_base}")
    print(f"Default model: {infra.spec.defaults.llm}")
"""

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Spec components
# ---------------------------------------------------------------------------


class ProxySpecModel(BaseModel):
    """LLM proxy endpoint configuration."""
    
    api_base: str = Field(
        ...,
        description="Base URL for the LLM proxy (e.g. https://llm-proxy.example.com/v1)"
    )
    api_key_env: str = Field(
        default="OPENAI_API_KEY",
        description="Environment variable holding the API key"
    )
    
    @field_validator("api_base")
    @classmethod
    def validate_api_base(cls, v):
        """Ensure api_base is a valid URL."""
        if not v.startswith(("http://", "https://")):
            raise ValueError(f"api_base must be a valid HTTP(S) URL, got: {v}")
        return v


class DefaultsSpecModel(BaseModel):
    """Default model selections."""
    
    llm: Optional[str] = Field(
        default=None,
        description="Default LLM model name (e.g. azure/gpt-4o-mini)"
    )
    embed: Optional[str] = Field(
        default=None,
        description="Default embedding model name"
    )


class ModelsSpecModel(BaseModel):
    """Model catalog for the proxy."""
    
    allowed: List[str] = Field(
        default_factory=list,
        description="List of allowed model names (empty = all allowed)"
    )
    available: List[str] = Field(
        default_factory=list,
        description="List of available model names (for local endpoints)"
    )


class MCPServerModel(BaseModel):
    """MCP server configuration."""
    
    id: str = Field(
        ...,
        description="Unique server ID"
    )
    url: str = Field(
        ...,
        description="Server URL"
    )
    transport: Literal["http", "stdio"] = Field(
        default="http",
        description="Transport protocol"
    )
    config: Dict[str, Any] = Field(
        default_factory=dict,
        description="Server-specific configuration"
    )


class ApplicationEndpointModel(BaseModel):
    """Application service endpoint."""
    
    id: str = Field(
        ...,
        description="Application ID"
    )
    url: str = Field(
        ...,
        description="Service URL"
    )
    api_key_env: Optional[str] = Field(
        default=None,
        description="Environment variable for API key"
    )


class ToolRegistryEntryModel(BaseModel):
    """Tool registry entry mapping logical name to file path."""
    
    id: str = Field(
        ...,
        description="Logical tool set name (referenced in agent manifest)"
    )
    path: str = Field(
        ...,
        description="Path to tool JSON bundle file"
    )


# ---------------------------------------------------------------------------
# Spec models for different kinds
# ---------------------------------------------------------------------------


class LLMProxySpecModel(BaseModel):
    """Spec for kind: LLMProxy."""
    
    proxy: ProxySpecModel
    defaults: DefaultsSpecModel = Field(default_factory=DefaultsSpecModel)
    models: ModelsSpecModel = Field(default_factory=ModelsSpecModel)


class LLMLocalSpecModel(BaseModel):
    """Spec for kind: LLMLocal (e.g. Ollama)."""
    
    server: ProxySpecModel = Field(
        ...,
        description="Local server endpoint (same structure as proxy)"
    )
    defaults: DefaultsSpecModel = Field(default_factory=DefaultsSpecModel)
    models: ModelsSpecModel = Field(default_factory=ModelsSpecModel)


class MCPRegistrySpecModel(BaseModel):
    """Spec for kind: MCPRegistry."""
    
    servers: List[MCPServerModel] = Field(
        default_factory=list,
        description="List of MCP servers"
    )


class InfraBundleSpecModel(BaseModel):
    """Spec for kind: InfraBundle (meta-manifest)."""
    
    includes: List[str] = Field(
        default_factory=list,
        description="List of infra manifest paths to include (resolved relative to bundle file)"
    )


class ApplicationSpecModel(BaseModel):
    """Spec for kind: Application."""
    
    endpoints: List[ApplicationEndpointModel] = Field(
        default_factory=list,
        description="List of application service endpoints"
    )


class ToolRegistrySpecModel(BaseModel):
    """Spec for kind: ToolRegistry."""
    
    tools: List[ToolRegistryEntryModel] = Field(
        default_factory=list,
        description="Tool registry mappings"
    )


class PersonalSecretsSpecModel(BaseModel):
    """Spec for kind: PersonalSecrets (must be gitignored)."""
    
    tokens: Dict[str, str] = Field(
        default_factory=dict,
        description="Mapping of logical token IDs to environment variable names"
    )


# ---------------------------------------------------------------------------
# Top-level Infra manifest
# ---------------------------------------------------------------------------


class InfraMetadataModel(BaseModel):
    """Metadata for Infra manifest."""
    
    name: str = Field(
        ...,
        description="Infrastructure manifest name"
    )
    description: str = Field(
        default="",
        description="Human-readable description"
    )


class InfraManifestModel(BaseModel):
    """Complete Infrastructure manifest (apiVersion: infra/v1, kind: LLMProxy|LLMLocal|...)."""
    
    apiVersion: Literal["infra/v1", "oasf.infra/v1alpha1"] = Field(
        default="infra/v1",
        alias="api_version"
    )
    kind: Literal[
        "LLMProxy",
        "LLMLocal",
        "MCPRegistry",
        "InfraBundle",
        "Application",
        "ToolRegistry",
        "PersonalSecrets",
        "Infrastructure"  # Legacy alias for LLMProxy
    ]
    metadata: InfraMetadataModel
    spec: Union[
        LLMProxySpecModel,
        LLMLocalSpecModel,
        MCPRegistrySpecModel,
        InfraBundleSpecModel,
        ApplicationSpecModel,
        ToolRegistrySpecModel,
        PersonalSecretsSpecModel,
    ] = Field(
        ...,
        description="Spec section (structure depends on kind)"
    )
    
    model_config = {
        "populate_by_name": True,
        "extra": "allow",
    }
    
    @field_validator("spec", mode="before")
    @classmethod
    def infer_spec_type(cls, v, info):
        """Infer the correct spec type based on kind."""
        kind = info.data.get("kind")
        
        # Map kind to spec model
        spec_map = {
            "LLMProxy": LLMProxySpecModel,
            "Infrastructure": LLMProxySpecModel,  # Legacy alias
            "LLMLocal": LLMLocalSpecModel,
            "MCPRegistry": MCPRegistrySpecModel,
            "InfraBundle": InfraBundleSpecModel,
            "Application": ApplicationSpecModel,
            "ToolRegistry": ToolRegistrySpecModel,
            "PersonalSecrets": PersonalSecretsSpecModel,
        }
        
        if kind not in spec_map:
            raise ValueError(f"Unknown infra kind: {kind}")
        
        # Parse spec with the correct model
        if isinstance(v, dict):
            return spec_map[kind].model_validate(v)
        return v
    
    @classmethod
    def from_yaml_file(cls, path: str) -> "InfraManifestModel":
        """Load and validate an Infra manifest from a YAML file."""
        import yaml
        from pathlib import Path
        
        with open(path) as f:
            data = yaml.safe_load(f)
        return cls.model_validate(data)
    
    def to_yaml_file(self, path: str) -> None:
        """Export Infra manifest to a YAML file."""
        import yaml
        from pathlib import Path
        
        data = self.model_dump(mode="json", exclude_none=True, by_alias=True)
        Path(path).write_text(yaml.dump(data, sort_keys=False, default_flow_style=False))

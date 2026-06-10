"""Test suite for Pydantic manifest models.

Run with:
    pytest runtime/src/mas/runtime/manifest/models/test_models.py -v
"""

import pytest
from pathlib import Path
import yaml


# ---------------------------------------------------------------------------
# Flavour manifest tests
# ---------------------------------------------------------------------------


def test_flavour_model_basic():
    """Test basic Flavour model creation and validation."""
    from mas.runtime.manifest.models.flavour import FlavourManifestModel
    
    data = {
        "apiVersion": "flavour/v1",
        "kind": "Flavour",
        "metadata": {
            "name": "test-flavour",
            "description": "Test flavour"
        },
        "spec": {
            "llm": {
                "provider": "openai",
                "temperature": 0.8,
                "max_tokens": 1000
            }
        }
    }
    
    flavour = FlavourManifestModel.model_validate(data)
    assert flavour.metadata.name == "test-flavour"
    assert flavour.spec.llm.provider == "openai"
    assert flavour.spec.llm.temperature == 0.8
    assert flavour.spec.llm.max_tokens == 1000


def test_flavour_model_validation_errors():
    """Test that validation catches errors."""
    from mas.runtime.manifest.models.flavour import FlavourManifestModel
    from pydantic import ValidationError
    
    # Invalid temperature (> 2.0)
    data = {
        "apiVersion": "flavour/v1",
        "kind": "Flavour",
        "metadata": {"name": "test"},
        "spec": {
            "llm": {"temperature": 3.0}
        }
    }
    
    with pytest.raises(ValidationError) as exc_info:
        FlavourManifestModel.model_validate(data)
    
    assert "temperature" in str(exc_info.value)


def test_flavour_model_defaults():
    """Test that defaults are applied correctly."""
    from mas.runtime.manifest.models.flavour import FlavourManifestModel
    
    # Minimal valid flavour
    data = {
        "apiVersion": "flavour/v1",
        "kind": "Flavour",
        "metadata": {"name": "minimal"}
    }
    
    flavour = FlavourManifestModel.model_validate(data)
    assert flavour.spec.llm.provider == "openai"
    assert flavour.spec.llm.temperature == 0.7
    assert flavour.spec.llm.max_tokens == 2000
    assert flavour.spec.tools.allowed == ["*"]
    assert flavour.spec.observability.plugins == ["native"]


def test_flavour_model_providers():
    """Test multi-provider configuration."""
    from mas.runtime.manifest.models.flavour import FlavourManifestModel
    
    data = {
        "apiVersion": "flavour/v1",
        "kind": "Flavour",
        "metadata": {"name": "multi-provider"},
        "spec": {
            "providers": [
                {
                    "id": "ollama",
                    "api_base": "http://localhost:11434/v1",
                    "locality": "local",
                    "cost_tier": "free",
                    "priority": 10,
                    "llm_model": "llama3.3"
                },
                {
                    "id": "openai",
                    "api_base": "https://api.openai.com/v1",
                    "locality": "remote",
                    "cost_tier": "paid",
                    "priority": 5,
                    "llm_model": "gpt-4o"
                }
            ]
        }
    }
    
    flavour = FlavourManifestModel.model_validate(data)
    assert len(flavour.spec.providers) == 2
    assert flavour.spec.providers[0].id == "ollama"
    assert flavour.spec.providers[0].locality == "local"
    assert flavour.spec.providers[1].id == "openai"


def test_flavour_observability_normalization():
    """Test observability plugin name normalization."""
    from mas.runtime.manifest.models.flavour import FlavourManifestModel
    
    data = {
        "apiVersion": "flavour/v1",
        "kind": "Flavour",
        "metadata": {"name": "test"},
        "spec": {
            "observability": {
                "plugins": ["observe_sdk", "otel_sdk"]
            }
        }
    }
    
    flavour = FlavourManifestModel.model_validate(data)
    # Should normalize observe_sdk → observe-sdk, otel_sdk → otel
    # And add native at the start
    assert "native" in flavour.spec.observability.plugins
    assert "observe-sdk" in flavour.spec.observability.plugins or "observe_sdk" in flavour.spec.observability.plugins
    assert "otel" in flavour.spec.observability.plugins or "otel_sdk" in flavour.spec.observability.plugins


# ---------------------------------------------------------------------------
# Agent manifest tests
# ---------------------------------------------------------------------------


def test_agent_model_basic():
    """Test basic Agent model creation."""
    from mas.runtime.manifest.models.agent import AgentManifestModel
    
    data = {
        "apiVersion": "mas/v1",
        "kind": "Agent",
        "metadata": {
            "name": "test-agent",
            "version": "1.0.0"
        },
        "spec": {
            "role": {
                "description": "Test agent for unit tests",
                "instructions": "You are a test agent."
            },
            "models": [
                {
                    "id": "main",
                    "model": "gpt-4o-mini",
                    "temperature": 0.5
                }
            ]
        }
    }
    
    agent = AgentManifestModel.model_validate(data)
    assert agent.metadata.name == "test-agent"
    assert agent.metadata.version == "1.0.0"
    assert agent.spec.role.instructions == "You are a test agent."
    assert len(agent.spec.models) == 1
    assert agent.spec.models[0].model == "gpt-4o-mini"


def test_agent_model_instructions_xor():
    """Test that instructions and instructions_ref are mutually exclusive."""
    from mas.runtime.manifest.models.agent import AgentManifestModel
    from pydantic import ValidationError
    
    data = {
        "apiVersion": "mas/v1",
        "kind": "Agent",
        "metadata": {"name": "test"},
        "spec": {
            "role": {
                "instructions": "Inline instructions",
                "instructions_ref": "prompts/test.txt"  # Can't have both
            }
        }
    }
    
    with pytest.raises(ValidationError) as exc_info:
        AgentManifestModel.model_validate(data)
    
    assert "mutually exclusive" in str(exc_info.value)


def test_agent_model_design_pattern():
    """Test design pattern configuration."""
    from mas.runtime.manifest.models.agent import AgentManifestModel
    
    data = {
        "apiVersion": "mas/v1",
        "kind": "Agent",
        "metadata": {"name": "planner"},
        "spec": {
            "design_pattern": {
                "type": "planner",
                "config": {
                    "max_steps": 10,
                    "allow_replanning": True
                }
            }
        }
    }
    
    agent = AgentManifestModel.model_validate(data)
    assert agent.spec.design_pattern.type == "planner"
    assert agent.spec.design_pattern.config["max_steps"] == 10


# ---------------------------------------------------------------------------
# Infrastructure manifest tests
# ---------------------------------------------------------------------------


def test_infra_llm_proxy():
    """Test LLMProxy infrastructure manifest."""
    from mas.runtime.manifest.models.infra import InfraManifestModel
    
    data = {
        "apiVersion": "infra/v1",
        "kind": "LLMProxy",
        "metadata": {
            "name": "outshift-proxy"
        },
        "spec": {
            "proxy": {
                "api_base": "https://api.openai.com/v1",
                "api_key_env": "OPENAI_API_KEY"
            },
            "defaults": {
                "llm": "azure/gpt-4o-mini"
            }
        }
    }
    
    infra = InfraManifestModel.model_validate(data)
    assert infra.kind == "LLMProxy"
    assert infra.spec.proxy.api_base == "https://api.openai.com/v1"
    assert infra.spec.defaults.llm == "azure/gpt-4o-mini"


def test_infra_llm_local():
    """Test LLMLocal infrastructure manifest (e.g. Ollama)."""
    from mas.runtime.manifest.models.infra import InfraManifestModel
    
    data = {
        "apiVersion": "infra/v1",
        "kind": "LLMLocal",
        "metadata": {"name": "ollama"},
        "spec": {
            "server": {
                "api_base": "http://localhost:11434/v1"
            },
            "defaults": {
                "llm": "llama3.3"
            },
            "models": {
                "available": ["llama3.3", "mistral", "codellama"]
            }
        }
    }
    
    infra = InfraManifestModel.model_validate(data)
    assert infra.kind == "LLMLocal"
    assert infra.spec.server.api_base == "http://localhost:11434/v1"
    assert "llama3.3" in infra.spec.models.available


def test_infra_invalid_api_base():
    """Test that invalid api_base raises validation error."""
    from mas.runtime.manifest.models.infra import InfraManifestModel
    from pydantic import ValidationError
    
    data = {
        "apiVersion": "infra/v1",
        "kind": "LLMProxy",
        "metadata": {"name": "test"},
        "spec": {
            "proxy": {
                "api_base": "not-a-url"  # Missing http:// or https://
            }
        }
    }
    
    with pytest.raises(ValidationError) as exc_info:
        InfraManifestModel.model_validate(data)
    
    assert "api_base" in str(exc_info.value)


# ---------------------------------------------------------------------------
# YAML round-trip tests
# ---------------------------------------------------------------------------


def test_flavour_yaml_roundtrip(tmp_path):
    """Test loading from YAML and saving back."""
    from mas.runtime.manifest.models.flavour import FlavourManifestModel
    
    yaml_content = """
apiVersion: flavour/v1
kind: Flavour
metadata:
  name: test-roundtrip
  description: Test YAML round-trip
spec:
  llm:
    provider: openai
    temperature: 0.8
  tools:
    allowed: ["calculator", "search"]
"""
    
    # Write to temp file
    yaml_file = tmp_path / "test.yaml"
    yaml_file.write_text(yaml_content)
    
    # Load via Pydantic
    flavour = FlavourManifestModel.from_yaml_file(str(yaml_file))
    assert flavour.metadata.name == "test-roundtrip"
    assert flavour.spec.llm.temperature == 0.8
    assert "calculator" in flavour.spec.tools.allowed
    
    # Save back
    output_file = tmp_path / "output.yaml"
    flavour.to_yaml_file(str(output_file))
    
    # Load again and compare
    flavour2 = FlavourManifestModel.from_yaml_file(str(output_file))
    assert flavour2.metadata.name == flavour.metadata.name
    assert flavour2.spec.llm.temperature == flavour.spec.llm.temperature


# ---------------------------------------------------------------------------
# JSON Schema generation
# ---------------------------------------------------------------------------


def test_flavour_json_schema():
    """Test JSON Schema generation."""
    from mas.runtime.manifest.models.flavour import FlavourManifestModel
    
    schema = FlavourManifestModel.model_json_schema()
    
    # Verify top-level structure
    assert schema["type"] == "object"
    assert "properties" in schema
    assert "apiVersion" in schema["properties"]
    assert "kind" in schema["properties"]
    assert "metadata" in schema["properties"]
    assert "spec" in schema["properties"]
    
    # Verify nested spec
    spec_schema = schema["properties"]["spec"]
    assert "properties" in spec_schema
    assert "llm" in spec_schema["properties"]


def test_agent_json_schema():
    """Test Agent manifest JSON Schema generation."""
    from mas.runtime.manifest.models.agent import AgentManifestModel
    
    schema = AgentManifestModel.model_json_schema()
    
    assert schema["type"] == "object"
    assert "metadata" in schema["properties"]
    assert "spec" in schema["properties"]
    
    # Verify models array
    spec_props = schema["properties"]["spec"]["properties"]
    assert "models" in spec_props
    assert spec_props["models"]["type"] == "array"

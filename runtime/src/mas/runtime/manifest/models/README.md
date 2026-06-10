# Pydantic Manifest Models

Strongly-typed Pydantic v2 models for MAS framework manifests.

## Overview

This package provides Pydantic models for all manifest types in the MAS framework:

| Manifest Type | Class | File |
|--------------|-------|------|
| Agent | `AgentManifestModel` | `agent.py` |
| Flavour | `FlavourManifestModel` | `flavour.py` |
| Infrastructure | `InfraManifestModel` | `infra.py` |

## Benefits Over Dataclasses

The existing `schema/` package uses `@dataclass` with manual validation. Migrating to Pydantic provides:

1. **Automatic validation** — Type checking and constraints enforced at parse time
2. **Better error messages** — Clear field-level errors with context
3. **Type coercion** — Automatic conversion (e.g., `"0.8"` → `0.8`)
4. **Native serialization** — Built-in YAML/JSON export via `.model_dump()`
5. **JSON Schema generation** — Automatic schema via `.model_json_schema()`
6. **Field constraints** — Declarative validation (`ge=0, le=2, pattern=...`)

## Usage Examples

### Load and Validate a Flavour

```python
from mas.runtime.manifest.models import FlavourManifestModel

# Load from YAML file
flavour = FlavourManifestModel.from_yaml_file("flavours/local.yaml")

# Access validated fields
print(f"Provider: {flavour.spec.llm.provider}")
print(f"Temperature: {flavour.spec.llm.temperature}")

# Export to dict
data = flavour.model_dump(exclude_none=True)

# Save to YAML
flavour.to_yaml_file("output.yaml")
```

### Load and Validate an Agent

```python
from mas.runtime.manifest.models import AgentManifestModel

# Load from YAML
agent = AgentManifestModel.from_yaml_file("agents/planner.yaml")

# Validate models configuration
for model in agent.spec.models:
    print(f"Model: {model.model}, temp={model.temperature}")

# Check if instructions are inline or referenced
if agent.spec.role.instructions:
    print("Inline instructions:", agent.spec.role.instructions[:100])
elif agent.spec.role.instructions_ref:
    print("Instructions file:", agent.spec.role.instructions_ref)
```

### Load and Validate Infrastructure

```python
from mas.runtime.manifest.models import InfraManifestModel

# Load LLM proxy config
infra = InfraManifestModel.from_yaml_file("infra/llm-proxy.yaml")

if infra.kind == "LLMProxy":
    print(f"Proxy URL: {infra.spec.proxy.api_base}")
    print(f"Default model: {infra.spec.defaults.llm}")
```

### Validation Errors

Pydantic provides clear validation errors:

```python
from mas.runtime.manifest.models import FlavourManifestModel
from pydantic import ValidationError

data = {
    "apiVersion": "flavour/v1",
    "kind": "Flavour",
    "metadata": {"name": "test"},
    "spec": {
        "llm": {
            "temperature": 3.0  # Invalid: must be <= 2.0
        }
    }
}

try:
    flavour = FlavourManifestModel.model_validate(data)
except ValidationError as e:
    print(e)
    # Output:
    # 1 validation error for FlavourManifestModel
    # spec.llm.temperature
    #   Input should be less than or equal to 2.0 [type=less_than_equal, ...]
```

### Generate JSON Schema

```python
from mas.runtime.manifest.models import AgentManifestModel
import json

schema = AgentManifestModel.model_json_schema()
print(json.dumps(schema, indent=2))
```

## Field Validation Examples

### Constraints

```python
class LLMSpecModel(BaseModel):
    temperature: float = Field(
        default=0.7,
        ge=0.0,      # Greater than or equal to 0
        le=2.0,      # Less than or equal to 2
        description="Sampling temperature"
    )
    max_tokens: int = Field(
        default=2000,
        ge=1,        # Must be positive
        description="Maximum response tokens"
    )
```

### Validators

```python
@field_validator("api_base")
@classmethod
def validate_api_base(cls, v):
    """Custom validation for URL fields."""
    if not v.startswith(("http://", "https://")):
        raise ValueError(f"api_base must be a valid HTTP(S) URL, got: {v}")
    return v
```

### Mutual Exclusion

```python
@field_validator("instructions", mode="before")
@classmethod
def validate_instructions_xor(cls, v, info):
    """Ensure instructions and instructions_ref are mutually exclusive."""
    if v is not None and info.data.get("instructions_ref"):
        raise ValueError(
            "spec.role.instructions and spec.role.instructions_ref are mutually exclusive"
        )
    return v
```

## Migration Strategy

### Phase 1: Parallel Implementation ✅ (Current)

- [x] Create Pydantic models in `manifest/models/`
- [x] Add unit tests in `test_models.py`
- [x] Document usage patterns
- [ ] Add to runtime dependencies: `pydantic>=2.0` in `pyproject.toml`

### Phase 2: Integration

- [ ] Add compatibility layer in existing classes:

  ```python
  @classmethod
  def from_pydantic(cls, model: FlavourManifestModel) -> "FlavourManifest":
      """Create from Pydantic model."""
      return cls(
          name=model.metadata.name,
          llm=LLMSpec(
              provider=model.spec.llm.provider,
              temperature=model.spec.llm.temperature,
              ...
          ),
          ...
      )
  ```

- [ ] Switch `cli.py` to use Pydantic models for manifest loading
- [ ] Update `AgentBuilder._from_parsed_manifest()` to accept Pydantic models

### Phase 3: Replacement

- [ ] Replace all usage of dataclass manifests with Pydantic models
- [ ] Remove `validator.py` (Pydantic handles validation)
- [ ] Remove old `schema/` dataclasses (keep as legacy if needed)
- [ ] Update documentation and examples

### Phase 4: Enhancement

- [ ] Generate JSON Schema files from Pydantic models
- [ ] Add OpenAPI spec generation for MAS REST API
- [ ] Implement manifest diff/merge via Pydantic models
- [ ] Add manifest migration utilities (v1alpha1 → v1)

## Testing

Run tests with pytest:

```bash
cd runtime
pytest src/mas/runtime/manifest/models/test_models.py -v
```

Test coverage includes:

- Basic model creation and validation
- Field constraints (temperature, max_tokens, URLs)
- Mutual exclusion (instructions vs instructions_ref)
- Default values and auto-normalization
- YAML round-trip (load → save → load)
- JSON Schema generation

## Dependencies

Pydantic v2 is already installed as a transitive dependency via `openai>=1.0.0`.

To make it explicit, add to `runtime/pyproject.toml`:

```toml
dependencies = [
    ...
    "pydantic>=2.0",
]
```

## Comparison: Dataclass vs Pydantic

### Before (Dataclass)

```python
@dataclass
class LLMSpec:
    provider: str = "openai"
    temperature: float = 0.7
    max_tokens: int = 2000
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LLMSpec":
        return cls(
            provider=data.get("provider", "openai"),
            temperature=float(data.get("temperature", 0.7)),
            max_tokens=int(data.get("max_tokens", 2000)),
        )
```

**Problems:**

- Manual type conversion (`float(...)`, `int(...)`)
- No validation (can set `temperature=999.0`)
- Verbose `from_dict()` methods
- No schema generation

### After (Pydantic)

```python
class LLMSpecModel(BaseModel):
    provider: Literal["openai", "mock"] = "openai"
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2000, ge=1)
```

**Benefits:**

- Automatic validation (`temperature=999.0` → ValidationError)
- Type coercion (no manual `float()` calls)
- Declarative constraints (`ge=`, `le=`)
- Built-in `model_validate(data)` replaces `from_dict()`
- JSON Schema via `model_json_schema()`

## See Also

- [Pydantic v2 documentation](https://docs.pydantic.dev/latest/)
- [MAS manifest reference](../../../docs/manifests/manifest-reference.md)
- [Existing validator.py](../validator.py) (to be replaced)
- [Existing schema/ dataclasses](../schema/) (migration target)

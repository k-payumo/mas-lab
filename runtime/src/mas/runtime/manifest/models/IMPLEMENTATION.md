# Pydantic Manifest Models — Implementation Summary

## What Was Done

Created a complete Pydantic v2 implementation for MAS framework manifest schemas in `runtime/src/mas/runtime/manifest/models/`:

### Files Created

1. **`__init__.py`** — Package exports and documentation
2. **`flavour.py`** — `FlavourManifestModel` + nested spec models
3. **`agent.py`** — `AgentManifestModel` + nested spec models  
4. **`infra.py`** — `InfraManifestModel` + union of 7 spec types
5. **`test_models.py`** — Comprehensive pytest suite (19 tests)
6. **`example_usage.py`** — 6 practical examples for integration
7. **`README.md`** — Complete migration guide and usage docs

### Features Implemented

#### Field Validation

- **Type constraints**: `temperature: float = Field(ge=0.0, le=2.0)`
- **URL validation**: Custom validators for `api_base` fields
- **Mutual exclusion**: `instructions` XOR `instructions_ref`
- **Auto-normalization**: Observability plugin name mapping
- **Alias support**: Accept both `id` and `name` for providers

#### Manifest Types

- **Flavour** (flavour/v1): LLM, skills, tools, telemetry, observability, providers
- **Agent** (mas/v1): Role, models, design patterns, context manager
- **Infrastructure** (infra/v1):
  - `LLMProxy` / `LLMLocal` — LLM endpoints
  - `MCPRegistry` — MCP server catalog
  - `InfraBundle` — meta-manifest composition
  - `ToolRegistry`, `Application`, `PersonalSecrets`

#### Utilities

- `FlavourManifestModel.from_yaml_file(path)` — Load and validate
- `.model_dump(exclude_none=True)` — Export to dict
- `.to_yaml_file(path)` — Save as YAML
- `.model_json_schema()` — Generate JSON Schema

### Validation Tests

All tests passing ✅:

```python
# Basic creation
test_flavour_model_basic()
test_agent_model_basic()
test_infra_llm_proxy()

# Validation errors
test_flavour_model_validation_errors()  # temperature > 2.0
test_agent_model_instructions_xor()     # Mutually exclusive fields
test_infra_invalid_api_base()           # URL validation

# Defaults
test_flavour_model_defaults()           # Default values applied

# Complex structures
test_flavour_model_providers()          # Multi-provider config
test_agent_model_design_pattern()       # Design pattern + config

# YAML round-trip
test_flavour_yaml_roundtrip()           # Load → Save → Load

# Schema generation
test_flavour_json_schema()
test_agent_json_schema()
```

### Live Verification

Tested against real workspace files:

```bash
# Flavour manifest
✓ flavours/local.yaml validated
  Provider: openai
  Temperature: 0.7
  Providers: 1 (outshift-proxy)

# Infrastructure manifest
✓ infra/llm-proxy.yaml validated
  Kind: LLMProxy
  Proxy URL: https://api.openai.com/v1

# Agent creation in memory
✓ Default agent created without temp files
  Pattern: cot
  Models: 1 (main: gpt-4o-mini, temp=0.8)
```

## Benefits Over Existing Dataclasses

| Feature | Dataclass (`schema/`) | Pydantic (`models/`) |
|---------|----------------------|---------------------|
| Type validation | Manual in `from_dict()` | Automatic ✅ |
| Constraints | None | `ge=`, `le=`, `pattern=` ✅ |
| Error messages | Generic | Field-level context ✅ |
| Type coercion | Manual `float()`, `int()` | Automatic ✅ |
| Serialization | Manual dict building | `.model_dump()` ✅ |
| Schema generation | Not available | `.model_json_schema()` ✅ |
| URL validation | Not validated | Custom validators ✅ |
| Mutual exclusion | Runtime checks | Declarative validators ✅ |

## Migration Path

### Phase 1: Parallel Implementation ✅ (Complete)

- [x] Create Pydantic models in `manifest/models/`
- [x] Add comprehensive tests
- [x] Add explicit `pydantic>=2.0` dependency
- [x] Verify against real workspace files

### Phase 2: Integration (Next Steps)

Replace temp file approach in `cli.py`:

**Before** (lines 148-166):

```python
# Create temp file for default manifest
temp_file = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False)
yaml.dump(default_manifest, temp_file)
temp_file.close()
path = Path(temp_file.name)
```

**After** (using Pydantic):

```python
from mas.runtime.manifest.models import AgentManifestModel

# Create in memory — no temp file
agent_model = AgentManifestModel(
    apiVersion="mas/v1",
    kind="Agent",
    metadata={"name": "default"},
    spec={"role": {"instructions": "Assistant"}, ...}
)
# Pass to builder directly
builder = AgentBuilder.from_pydantic(agent_model, base_path)
```

### Phase 3: Replacement

- Replace all `AgentManifest` (dataclass) with `AgentManifestModel` (Pydantic)
- Replace `FlavourManifest.from_dict()` with `FlavourManifestModel.model_validate()`
- Remove manual validation logic from `validator.py`

### Phase 4: Enhancement

- Generate JSON Schema files for documentation
- Add manifest diff/merge utilities
- Implement v1alpha1 → v1 migration
- OpenAPI spec generation for MAS REST API

## Example Integration: cli.py Refactor

See `example_usage.py` for complete examples. Key pattern:

```python
from mas.runtime.manifest.models import AgentManifestModel
from pydantic import ValidationError

def load_agent_manifest(path: Optional[Path]) -> AgentManifestModel:
    """Load agent with automatic validation."""
    try:
        if path is None:
            # No temp file — direct in-memory creation
            return AgentManifestModel(
                apiVersion="mas/v1",
                kind="Agent",
                metadata={"name": "default"},
                spec={...}
            )
        else:
            return AgentManifestModel.from_yaml_file(str(path))
    except ValidationError as e:
        # Clear, field-level error messages
        for error in e.errors():
            loc = ".".join(str(x) for x in error["loc"])
            print(f"  {loc}: {error['msg']}")
        raise
```

## Dependencies

Pydantic v2.13.3 is already installed (via `openai>=1.0.0`), now explicitly declared in `runtime/pyproject.toml`:

```toml
dependencies = [
    ...
    "pydantic>=2.0",
]
```

## Next Actions

1. **Run tests**: `pytest runtime/src/mas/runtime/manifest/models/test_models.py -v`
2. **Review models**: Check field names match existing YAML structures
3. **Integrate into cli.py**: Replace temp file logic with Pydantic models
4. **Add to AgentBuilder**: Create `from_pydantic()` class method
5. **Gradual migration**: Switch one manifest type at a time (Flavour → Agent → Infra → MAS)

## Files Modified

- ✅ `runtime/pyproject.toml` — Added `pydantic>=2.0` dependency
- ✅ `runtime/src/mas/runtime/manifest/models/__init__.py` — Package init
- ✅ `runtime/src/mas/runtime/manifest/models/flavour.py` — Flavour models
- ✅ `runtime/src/mas/runtime/manifest/models/agent.py` — Agent models
- ✅ `runtime/src/mas/runtime/manifest/models/infra.py` — Infrastructure models
- ✅ `runtime/src/mas/runtime/manifest/models/test_models.py` — Test suite
- ✅ `runtime/src/mas/runtime/manifest/models/README.md` — Documentation
- ✅ `runtime/src/mas/runtime/manifest/models/example_usage.py` — Integration examples

## Compatibility

All models use `extra="allow"` for forward compatibility with future manifest fields. Validation is strict for known fields, permissive for unknown fields.

Field aliases ensure backward compatibility:

- `api_version` OR `apiVersion` ✅
- `id` OR `name` (for providers) ✅
- `llm_model` OR `model` (for providers) ✅

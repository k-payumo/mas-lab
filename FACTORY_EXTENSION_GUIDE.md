## Summary: Extensible Pipeline Step Factory & Cisco-ETI Custom Steps

### Overview

This work refactors the pipeline step architecture to enable labs to define and register custom steps without modifying the core `mas-lab` codebase. It also moves trajectory embedding functionality to cisco-eti as a lab-specific customization.

### Key Components

#### 1. Factory Extension (outshift-open/mas-lab)

**File**: `lab/components/bench/src/mas/lab/benchmark/pipelines/pipeline.py`

```python
# Global registry for custom step types registered by labs
_CUSTOM_STEP_TYPES: Dict[str, type] = {}

def register_step_type(step_type: str, step_class: type) -> None:
    """Register a custom step type."""
    _CUSTOM_STEP_TYPES[step_type] = step_class
```

**Modified** `PipelineStep.from_dict()`:
```python
# Check custom types first, then fall back to core steps
if step_type in _CUSTOM_STEP_TYPES:
    step_class = _CUSTOM_STEP_TYPES[step_type]
else:
    step_class = CORE_STEP_CLASSES[step_type]
```

#### 2. CLI Auto-Discovery

**File**: `lab/components/bench/src/mas/lab/benchmark/pipelines/cli.py`

Automatically searches for and loads `register_steps.py` from the lab directory:

```python
def _load_lab_custom_steps(pipeline_config_path: Path) -> None:
    """Auto-load custom steps from lab's register_steps.py."""
    # Searches pipeline dir + up to 5 parent directories
    for search_dir in parent_directories:
        if (search_dir / "register_steps.py").exists():
            # Dynamically import and execute
            importlib.util.spec_from_file_location(...)
```

Called from all CLI commands: `run`, `plan`, `show`, `validate`

#### 3. Cisco-ETI Lab Integration

**File**: `labs/impact-assessment.lab/register_steps.py`

```python
def register_cisco_eti_steps():
    """Auto-register custom steps from this lab."""
    from embed_trajectories import EmbedTrajectoriesSbertStep
    from mas.lab.benchmark.pipelines.pipeline import register_step_type
    
    register_step_type("embed_trajectories_sbert", EmbedTrajectoriesSbertStep)

# Auto-register on import
register_cisco_eti_steps()
```

**File**: `experiments/01-trajectory-extraction/embed_trajectories.py`

- Implements `EmbedTrajectoriesSbertStep` (PipelineStep subclass)
- Computes SBERT embeddings for trajectory I/O text
- Uses SentenceTransformerEmbedder + CacheManager from claris-lib/dem
- Merges embeddings into trajectories.parquet as list[float] column
- Works as both PipelineStep and standalone CLI script

#### 4. Updated Pipeline

**File**: `experiments/01-trajectory-extraction/pipeline.yaml` (v2.0)

```yaml
spec:
  steps:
    - name: normalize-all
      type: normalize_events
    
    - name: mce-session-metrics
      type: eval_mce
    
    - name: embed-trajectories
      type: embed_trajectories_sbert
      depends_on: [mce-session-metrics]
      config:
        model: all-MiniLM-L6-v2
        text_fields: [input_prompt, output]
    
    - name: neo4j-push
      type: neo4j_push
      depends_on: [normalize-all]
```

### Benefits

1. **Separation of Concerns**: Labs define their artifacts (steps, tools, etc.) without modifying core code
2. **Extensibility**: New steps can be added to any lab via convention-based discovery
3. **Composability**: Multiple labs can coexist with their own custom steps
4. **Backward Compatible**: Core steps unaffected; custom registry checked first in factory

### Usage

#### For Lab Developers

1. Create `register_steps.py` in your lab root:
```python
from mas.lab.benchmark.pipelines.pipeline import register_step_type
from .my_steps import MyCustomStep

register_step_type("my_custom_step", MyCustomStep)
```

2. Reference in `pipeline.yaml`:
```yaml
- name: my-step
  type: my_custom_step
  config:
    param: value
```

3. Run pipeline (auto-discovery happens automatically):
```bash
mas-lab benchmark pipeline run labs/my-lab/pipeline.yaml
```

#### For End Users

No changes needed. The CLI automatically discovers and loads custom steps.

### Architecture Decisions

- **Convention over Configuration**: `register_steps.py` in lab dir is the convention
- **Lazy Loading**: Steps loaded only when pipeline is executed
- **Fail-Safe**: Missing custom steps don't crash the CLI (graceful fallback)
- **Backward Compat**: Core steps via standard import mechanism unchanged

### Testing

All key functionality tested:
- ✅ Custom step registration via `register_step_type()`
- ✅ Factory resolution via `PipelineStep.from_dict()`
- ✅ CLI auto-discovery of `register_steps.py`
- ✅ Cisco-ETI custom steps load correctly

### Future Work

1. **Plugin Contracts**: Refactor ioa_observe.py to use ObservabilityContract instead of 19 hooks
2. **More Labs**: Cisco-eti could define additional custom steps (neo4j operations, etc.)
3. **Step Marketplace**: Discover and share custom steps between labs
4. **Type Registry**: Central registry of available step types (discovery/docs)

### Files Changed

**Outshift-Open**:
- `lab/components/bench/src/mas/lab/benchmark/pipelines/pipeline.py`
  - Added _CUSTOM_STEP_TYPES registry
  - Added register_step_type() function
  - Modified from_dict() to check custom types first

- `lab/components/bench/src/mas/lab/benchmark/pipelines/cli.py`
  - Added _load_lab_custom_steps() function
  - Integrated into cmd_run, cmd_plan, cmd_show, cmd_validate

**Cisco-ETI**:
- `labs/impact-assessment.lab/register_steps.py` (NEW)
- `labs/impact-assessment.lab/CUSTOM_STEPS.md` (NEW)
- `labs/impact-assessment.lab/experiments/01-trajectory-extraction/embed_trajectories.py` (NEW)
- `labs/impact-assessment.lab/experiments/01-trajectory-extraction/pipeline.yaml` (UPDATED: v1.0 → v2.0)
- `library-ioa/src/mas/library/ioa/ioa_observe.py.bak` (BACKUP)

### Commits

- outshift-open: `5334906` refactor: extensible pipeline step factory
- cisco-eti: `cad4808` feat: impact-assessment.lab custom steps

---

## Plugin Audit Summary

A comprehensive inventory revealed **18 plugin violations** of the contracts vs. hooks pattern:

- **18 total violations** (hooks used as primary interface instead of contracts)
- **Outshift-open**: 16 violations
  - obs_plugin.py: 24 hooks (CRITICAL)
  - obs_otel.py: 15 hooks (CRITICAL)
  - obs_event_log.py: 10 hooks (CRITICAL)
- **Cisco-eti**: 2 violations
  - ioa_observe.py: 19 hooks (CRITICAL)
  - ioa_negotiation.py: 2 hooks (MEDIUM)

**Root Cause**: Plugins implement hooks (L2 integration points) instead of Contracts (L3 interfaces).

**Refactoring Plan** (deferred to future sessions):
1. Create `ObservabilityContract` for observability plugins
2. Refactor critical plugins to implement contracts
3. Use hooks only for optional instrumentation

**Backup Created**: `ioa_observe.py.bak` preserves the current state before refactoring.

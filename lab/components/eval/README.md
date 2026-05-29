# mas-lab-library-eval

Evaluation component for MAS Lab — quality metrics and LLM-as-judge scoring using **MCE** (metrics-computation-engine).

## Architecture

This component provides:

1. **Library code**: MCE integration, session entity construction, metric computation
2. **Pipeline steps**: Evaluation steps for benchmark pipelines
3. **CLI commands**: `mas-lab eval` shortcut for standalone evaluation

## Dependencies

- **metrics-computation-engine** — MCE core (public package from telemetry-hub)
- **mce_metrics_plugin** — Quality metrics plugin (GoalSuccessRate, Groundedness, ResponseCompleteness, etc.)

## Package Structure

```
src/mas/lab/library/eval/
├── __init__.py
├── mce/                    # MCE integration
│   ├── __init__.py
│   ├── runner.py              # Core metric computation logic
│   ├── session_builder.py    # Build SessionEntity from OTEL spans
│   ├── trace_loader.py        # Load traces from jsonl/kg.json
│   └── metrics.py             # Metric registry and helpers
├── steps/                     # Pipeline steps
│   ├── __init__.py
│   ├── eval_mce_step.py       # Evaluation step for benchmarks
│   └── eval_batch_step.py     # Batch evaluation step
└── cli/                       # CLI commands
    ├── __init__.py
    └── eval_cmd.py            # mas-lab eval command

```

## MCE vs MCE v2

| Feature | MCE (this component) | MCE v2 (cisco-eti, eval-ext) |
|---------|------------------------|------------------------------|
| Package | `metrics-computation-engine` | `mce` (claris-lib) |
| Input | OTEL spans (jsonl) | Custom trace format |
| Metrics | Native + mce_metrics_plugin | mce.providers.native.metrics |
| LLM setup | `LLMJudgeConfig` + `Jury` | `LLMService` (patched) |
| API | `async compute(SessionEntity)` | `compute(resource_id, context)` |
| Status | ✅ Public, stable | ⚠️  Private, complex |

## Usage

### Standalone CLI

```bash
# Score a single trace
mas-lab eval path/to/events.jsonl --metric GoalSuccessRate --metric Groundedness

# Score a KG
mas-lab eval path/to/kg.json --metric ResponseCompleteness --json

# Batch scoring
mas-lab eval path/to/experiment/ --metric GoalSuccessRate --recursive
```

### In Benchmarks

```yaml
# experiment.yaml
pipeline:
  - step: run-mas
    # ... execution config
  - step: eval-mce
    metrics:
      - GoalSuccessRate
      - Groundedness
      - ResponseCompleteness
    model: azure/gpt-4o
    api_key_env: OPENAI_API_KEY
```

### Programmatic

```python
from mas.lab.library.eval.mce import compute_session_metrics, build_session_entity_from_trace

# Load trace
session_entity = build_session_entity_from_trace("path/to/events.jsonl")

# Compute metrics
results = await compute_session_metrics(
    session=session_entity,
    metrics=["GoalSuccessRate", "Groundedness"],
    llm_config={
        "LLM_MODEL_NAME": "azure/gpt-4o",
        "LLM_BASE_MODEL_URL": "https://llm-proxy.prod.outshift.ai/v1",
        "LLM_API_KEY": os.environ["OPENAI_API_KEY"],
    },
)
```

## Migration from MCE v2

**Before (MCE v2, broken)**:

```python
from mas.lab.library.eval.mce import install_openai_llm_service, compute_session_metrics
install_openai_llm_service(model_override="azure/gpt-4o")
results = compute_session_metrics(trace_path, ["goal_success_rate"])
```

**After (MCE, this component)**:

```python
from mas.lab.library.eval.mce import compute_session_metrics, build_session_from_trace
session = build_session_from_trace(trace_path)
results = await compute_session_metrics(session, ["GoalSuccessRate"], llm_config)
```

## Metric Names

The `eval_mce_batch` pipeline step accepts **snake_case** names (from `METRIC_MAP`
in `runner.py`).  The `library.eval.mce` Python API uses **CamelCase** class names.

| snake_case (YAML / runner.py) | CamelCase (Python API) |
|-------------------------------|------------------------|
| `goal_success_rate` | `GoalSuccessRate` |
| `groundedness` | `Groundedness` |
| `response_completeness` | `ResponseCompleteness` |
| `workflow_cohesion_index` | `WorkflowCohesionIndex` |
| `workflow_efficiency` | `WorkflowEfficiency` |
| `consistency` | `Consistency` |
| `context_preservation` | `ContextPreservation` |
| `information_retention` | `InformationRetention` |
| `intent_recognition_accuracy` | `IntentRecognitionAccuracy` |
| `component_conflict_rate` | `ComponentConflictRate` |

> **Note**: `task_delegation` and `answer_relevancy` are **not valid** metric names.
> `TaskDelegationAccuracy` exists in `metrics_computation_engine.metrics.span` as
> an unfinished span-level stub (incomplete prompt) and is not wired into the
> session runner.  Use `workflow_cohesion_index` for multi-agent coordination quality.

## Configuration

LLM config is provided via `LLMJudgeConfig`:

```python
from metrics_computation_engine.models.requests import LLMJudgeConfig

llm_config = LLMJudgeConfig(
    LLM_MODEL_NAME="azure/gpt-4o",
    LLM_BASE_MODEL_URL="https://llm-proxy.prod.outshift.ai/v1",
    LLM_API_KEY=os.environ["OPENAI_API_KEY"],
)
```

Or as a dict:

```python
llm_config = {
    "LLM_MODEL_NAME": "azure/gpt-4o",
    "LLM_BASE_MODEL_URL": "https://llm-proxy.prod.outshift.ai/v1",
    "LLM_API_KEY": os.environ["OPENAI_API_KEY"],
}
```

## See Also

- [MCE documentation](https://github.com/agntcy/telemetry-hub/tree/main/metrics_computation_engine)
- [mce_metrics_plugin](https://github.com/agntcy/telemetry-hub/tree/main/metrics_computation_engine/plugins/mce_metrics_plugin)
- [Tutorial: Output Quality Evaluation](../../docs/tutorial-evaluation.md)

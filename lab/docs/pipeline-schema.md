# Pipeline Schema Reference

Complete specification for defining data processing pipelines in experiments.

## Overview

A pipeline processes runs after execution, computing metrics and aggregating results. Pipelines are sequences of processing steps that transform experiment data.

## Root Schema

```yaml
# Pipeline definition (in experiment.yaml spec.pipeline)
spec:
  pipeline:
    - step: "normalize"
      config:
        format: "parquet"
        compression: "snappy"
    
    - step: "compute_metrics"
      config:
        metrics:
          - name: "correctness"
            type: "exact_match"
    
    - step: "aggregate"
      config:
        group_by: ["scenario"]
```

## Pipeline Step Schema

Each pipeline step has:

```yaml
step: "step_name"
config:
  param1: "value1"
  param2: "value2"
```

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `step` | string | ✅ | Step name or module path |
| `config` | object | ❌ | Step-specific configuration |

## Built-in Steps

### normalize

Standardize trajectory data format.

```yaml
- step: "normalize"
  config:
    format: "parquet"                # output format
    compression: "snappy"             # optional: snappy, gzip, none
    exclude_fields: []                # optional: fields to skip
    output_path: "runs.parquet"       # optional: custom output name
```

**Fields:**

- `format`: Output format (`"parquet"`, `"csv"`, `"json"`)
- `compression`: Compression codec
- `exclude_fields`: Fields to remove from output
- `output_path`: Custom output filename

**Output:** Normalized data in specified format

---

### compute_metrics

Calculate metrics for each run.

```yaml
- step: "compute_metrics"
  config:
    metrics:
      - name: "correctness"
        type: "exact_match"
        params:
          field: "output"
          compare_to: "expected"
      
      - name: "similarity"
        type: "similarity"
        params:
          threshold: 0.8
          model: "sentence-transformers/all-MiniLM-L6-v2"
      
      - name: "latency_p95"
        type: "percentile"
        params:
          field: "response_time_ms"
          p: 95
      
      - name: "tool_count"
        type: "count"
        params:
          field: "tool_calls"
```

**Metric Types:**

| Type | Compares | Output | Parameters |
| --- | --- | --- | --- |
| `exact_match` | `output == expected` | 1.0 or 0.0 | `field`, `compare_to` |
| `similarity` | Semantic similarity | 0.0–1.0 | `threshold`, `model` |
| `token_efficiency` | tokens / seconds | ratio | `field`, `time_field` |
| `percentile` | Distribution percentile | numeric | `field`, `p` (0-100) |
| `count` | Occurrences of field | int | `field` |

**Output:** New columns in dataframe with metric values

---

### aggregate

Group and summarize metrics.

```yaml
- step: "aggregate"
  config:
    group_by:
      - "scenario"
      - "flavour"
    aggregations:
      - "mean"
      - "std"
      - "min"
      - "max"
      - "median"
      - "count"
```

**Fields:**

- `group_by`: Columns to group by
- `aggregations`: Aggregation functions to apply

**Output:** Grouped dataframe with aggregated metrics

---

## Advanced Pipeline Patterns

### Metric Computation with Thresholds

```yaml
- step: "compute_metrics"
  config:
    metrics:
      - name: "pass_rate"
        type: "similarity"
        params:
          threshold: 0.85          # answers scoring > 0.85 are "pass"
          model: "all-MiniLM-L6-v2"
```

### Multi-Level Aggregation

```yaml
- step: "aggregate"
  config:
    group_by: ["scenario"]
    aggregations: ["mean", "std"]

- step: "aggregate"
  config:
    group_by: []                   # empty = global aggregation
    aggregations: ["mean", "min", "max"]
```

### Comparison Pipeline

```yaml
- step: "compute_metrics"
  config:
    metrics:
      - name: "correctness"
        type: "exact_match"

- step: "compare_baseline"        # custom step
  config:
    baseline_scenario: "baseline"
    metrics: ["correctness", "latency"]
```

---

## Custom Pipeline Steps

Implement `PipelineStep` contract:

```python
from mas.lab.pipeline import PipelineStep
import pandas as pd

class CustomStep(PipelineStep):
    name = "my_step"
    
    def __init__(self, config: dict):
        self.config = config
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        """Transform dataframe."""
        df = df.copy()
        # Processing logic
        return df
```

### Custom Step Schema

```yaml
- step: "my_company.pipeline.CustomStep"
  config:
    param1: "value"
    param2: 123
```

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `step` | string | ✅ | Module path to PipelineStep class |
| `config` | object | ❌ | Custom configuration for step |

---

## Processing Patterns

### Feature Extraction

```python
class FeatureStep(PipelineStep):
    name = "features"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        # Extract from trajectory
        def extract_features(traj):
            calls = traj.get("calls", [])
            return {
                "n_calls": len(calls),
                "n_tools": len([c for c in calls if c.get("tool_calls")]),
                "total_tokens": sum(
                    c.get("tokens", 0) for c in calls
                ),
            }
        
        features_df = df["trajectory"].apply(
            lambda t: pd.Series(extract_features(t))
        )
        
        return pd.concat([df, features_df], axis=1)
```

YAML usage:

```yaml
- step: "my_company.pipeline.FeatureStep"
```

### Filtering

```python
class FilterStep(PipelineStep):
    name = "filter"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        # Remove timeouts
        df = df[df["status"] == "completed"]
        
        # Remove nulls
        df = df.dropna(subset=self.config.get("required_cols", []))
        
        return df
```

YAML usage:

```yaml
- step: "my_company.pipeline.FilterStep"
  config:
    required_cols: ["output", "expected"]
```

### Normalization

```python
class NormalizeStep(PipelineStep):
    name = "normalize_scores"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        # Min-max normalize score columns
        for col in self.config.get("score_cols", []):
            min_val = df[col].min()
            max_val = df[col].max()
            if max_val > min_val:
                df[col] = (df[col] - min_val) / (max_val - min_val)
        
        return df
```

YAML usage:

```yaml
- step: "my_company.pipeline.NormalizeStep"
  config:
    score_cols: ["correctness", "latency_normalized"]
```

---

## Complete Pipeline Example

```yaml
spec:
  pipeline:
    # Step 1: Normalize data format
    - step: "normalize"
      config:
        format: "parquet"
        compression: "snappy"
    
    # Step 2: Compute correctness & performance metrics
    - step: "compute_metrics"
      config:
        metrics:
          - name: "answer_correctness"
            type: "similarity"
            params:
              threshold: 0.8
              model: "all-MiniLM-L6-v2"
          
          - name: "response_latency_p95"
            type: "percentile"
            params:
              field: "response_time_ms"
              p: 95
          
          - name: "tool_efficiency"
            type: "count"
            params:
              field: "tool_calls"
    
    # Step 3: Aggregate by scenario & model
    - step: "aggregate"
      config:
        group_by: ["scenario", "flavour"]
        aggregations:
          - "mean"
          - "std"
          - "min"
          - "max"
          - "median"
    
    # Step 4: Compare to baseline (custom)
    - step: "my_company.pipeline.CompareBaseline"
      config:
        baseline_scenario: "baseline"
        metrics: ["answer_correctness", "response_latency_p95"]
```

---

## Data Flow

```
Raw Runs
   ↓
[normalize] ← standardize format
   ↓
Normalized Data
   ↓
[compute_metrics] ← calculate scores
   ↓
Data with Metrics
   ↓
[aggregate] ← summarize groups
   ↓
Aggregated Results
   ↓
[custom steps] ← domain-specific processing
   ↓
Final Output
```

---

## Usage in Experiments

```yaml
apiVersion: "mas.framework/v1"
kind: "Experiment"
metadata:
  name: "my-experiment"
spec:
  type: "benchmark"
  
  vars:
    metrics:
      - "answer_correctness"
      - "response_time"
  
  # ... scenarios, benchmark ...
  
  pipeline:
    - step: "normalize"
      config:
        format: "parquet"
    
    - step: "compute_metrics"
      config:
        metrics:
          - name: "answer_correctness"
            type: "similarity"
    
    - step: "aggregate"
      config:
        group_by: ["scenario"]
```

Run experiment:

```bash
mas-lab benchmark run experiment.yaml
```

Access results in Python:

```python
from mas.lab.labs import Lab

lab = Lab()
exp = lab.experiment("my-experiment")
art = exp.artifact(kind="dataframe")
results_df = art.load()  # includes pipeline outputs

print(results_df.groupby("scenario")["answer_correctness"].mean())
```

---

## Best Practices

1. **Order matters**: Steps execute sequentially
2. **Preserve data**: Each step should copy before modifying
3. **Test steps**: Write unit tests for custom steps
4. **Document config**: Explain all configuration parameters
5. **Validate inputs**: Check dataframe structure before processing
6. **Handle missing data**: Use `.fillna()` or `.dropna()` explicitly
7. **Type safety**: Use pandas dtypes appropriately

For more:

- [developer-guide.md](../developer-guide.md#pipeline-design)
- [pipeline.md](../pipeline.md)
- [pipeline-processors.md](../pipeline-processors.md)

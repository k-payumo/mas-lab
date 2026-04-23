# Writing Experiments, Pipelines & Steps

Complete guide for designing and implementing experiments, pipelines, and custom processing steps.

## Experiment Design Workflow

### Step 1: Define Research Question

Clarify what you want to measure:

```yaml
# What question?
# "How does tool use frequency affect answer quality?"

# Example variables:
# - `tool_usage_level` (scenario config)
# - `answer_correctness` (metric)
# - `tool_calls_count` (metric)
```

---

### Step 2: Create Scenarios

Scenarios are test configurations. Each scenario runs against one or more agents.

```yaml
# experiment.yaml
spec:
  scenarios:
    - name: "no_tools"
      description: "Agent without tool access"
      agent_config: "agents/no-tools.yaml"
      tests:
        - input: "What is the capital of France?"
          expected: "Paris"
        - input: "How many sides does a triangle have?"
          expected: "3"
    
    - name: "with_tools"
      description: "Agent with search tool"
      agent_config: "agents/with-tools.yaml"
      tests:
        - input: "What is the capital of France?"
          expected: "Paris"
```

**Test Format:**

| Field | Type | Required | Purpose |
| --- | --- | --- | --- |
| `input` | string | ✅ | User query |
| `expected` | string | ❌ | Expected output (for validation) |
| `setup` | string | ❌ | Pre-test setup (e.g., database state) |
| `context` | object | ❌ | Additional context |

---

### Step 3: Define Metrics

Declare what to measure.

```yaml
spec:
  vars:
    metrics:
      - "answer_correctness"
      - "response_time_ms"
      - "tool_calls_count"
      - "token_efficiency"
```

Metrics are calculated by pipeline processors (see **Pipelines** below).

---

### Step 4: Configure Benchmark

Set up flavours (model variants) and run settings.

```yaml
spec:
  benchmark:
    flavours:
      - name: "gpt4"
        llm_model: "openai/gpt-4"
      - name: "claude"
        llm_model: "anthropic/claude-3-opus"
    
    runs_per_scenario: 5
    timeout_per_run: 120
    max_workers: 8
    skip_scenarios: []
```

---

### Step 5: Add Post-Processing Pipeline

Define how to compute metrics and aggregate results.

```yaml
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
            type: "similarity"
            params:
              threshold: 0.8
          - name: "latency"
            type: "percentile"
            params:
              p: 95
    
    - step: "aggregate"
      config:
        group_by: ["scenario", "flavour"]
        aggregations: ["mean", "std", "min", "max"]
```

---

## Pipeline Design

Pipelines process runs after execution, computing metrics and aggregating results.

### Built-in Steps

#### `normalize`

Convert trajectory data to standard format.

```yaml
- step: "normalize"
  config:
    format: "parquet"              # output format
    compression: "snappy"           # optional: snappy, gzip, etc
    exclude_fields: ["full_trace"]  # optional: fields to skip
```

---

#### `compute_metrics`

Calculate metrics for each run.

```yaml
- step: "compute_metrics"
  config:
    metrics:
      - name: "correctness"
        type: "exact_match"        # compare output == expected
      
      - name: "similarity"
        type: "similarity"          # semantic similarity
        params:
          threshold: 0.8            # what counts as correct
          model: "sentence-transformers/all-MiniLM-L6-v2"
      
      - name: "latency_p95"
        type: "percentile"          # per-run latency percentile
        params:
          p: 95                     # 95th percentile
      
      - name: "tool_count"
        type: "count"               # count LLM tool calls
        params:
          field: "tool_calls_in_call"
```

**Metric Types:**

| Type | Compares | Output |
| --- | --- | --- |
| `exact_match` | output == expected (string equality) | 1.0 or 0.0 |
| `similarity` | semantic similarity (embedding-based) | 0.0–1.0 score |
| `token_efficiency` | tokens_used / tokens_per_second | efficiency ratio |
| `percentile` | latency distribution | percentile value |
| `count` | count field occurrences | integer |

---

#### `aggregate`

Group and summarize metrics across runs.

```yaml
- step: "aggregate"
  config:
    group_by: ["scenario", "flavour"]
    aggregations:
      - "mean"
      - "std"
      - "min"
      - "max"
      - "median"
```

Output: one row per group with aggregated values.

---

### Custom Pipeline Steps

Implement custom metrics or processing.

```python
# my_company/pipeline/custom_step.py
from mas.lab.pipeline import PipelineStep
import pandas as pd

class CustomMetricStep(PipelineStep):
    name = "custom_metric"
    
    def process(self, runs_df: pd.DataFrame) -> pd.DataFrame:
        """Compute custom metric for each run."""
        runs_df = runs_df.copy()
        
        # Access trajectory data
        runs_df["my_score"] = runs_df["trajectory"].apply(
            self._compute_score
        )
        
        return runs_df
    
    def _compute_score(self, trajectory: dict) -> float:
        # Custom scoring logic
        calls = trajectory.get("calls", [])
        return len(calls) / max(len(trajectory.get("session", {})), 1)
```

Register in experiment:

```yaml
pipeline:
  - step: "my_company.pipeline.custom_step.CustomMetricStep"
    config:
      param1: "value1"
```

---

## Steps (Pipeline Components)

Pipeline steps are building blocks for post-processing.

### Step Interface

Implement `PipelineStep` contract:

```python
from mas.lab.pipeline import PipelineStep
import pandas as pd

class MyStep(PipelineStep):
    name = "my_step"
    
    def __init__(self, config: dict):
        self.config = config
    
    def process(self, input_df: pd.DataFrame) -> pd.DataFrame:
        """Transform dataframe."""
        df = input_df.copy()
        
        # Processing logic here
        df["new_column"] = df["old_column"].apply(
            lambda x: transform(x)
        )
        
        return df
```

### Common Step Patterns

#### Data Cleaning

```python
class CleanStep(PipelineStep):
    name = "clean"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        # Remove failed runs
        df = df[df["status"] == "completed"]
        
        # Drop nulls
        df = df.dropna(subset=self.config.get("required_cols", []))
        
        return df
```

#### Feature Extraction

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
                "avg_output_len": sum(
                    len(c.get("output", "")) for c in calls
                ) / len(calls) if calls else 0,
            }
        
        features_df = df["trajectory"].apply(
            lambda t: pd.Series(extract_features(t))
        )
        
        return pd.concat([df, features_df], axis=1)
```

#### Comparison

```python
class ComparisonStep(PipelineStep):
    name = "compare"
    
    def process(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        # Compare across flavours
        baseline = self.config.get("baseline_flavour", "gpt4")
        
        for col in self.config.get("compare_cols", []):
            baseline_vals = df[df["flavour"] == baseline][col]
            baseline_mean = baseline_vals.mean()
            
            df[f"{col}_vs_baseline"] = (
                (df[col] - baseline_mean) / baseline_mean * 100
            )
        
        return df
```

---

## Complete Example: Experiment

```yaml
# experiments/qa-evaluation.yaml
apiVersion: "mas.framework/v1"
kind: "Experiment"
metadata:
  name: "qa-evaluation"
  version: "1.0.0"
  description: "Compare QA systems across models"

spec:
  type: "comparison"
  
  vars:
    metrics:
      - "answer_correctness"
      - "response_latency_ms"
      - "tool_calls_count"
      - "token_efficiency"
  
  scenarios:
    - name: "simple_qa"
      description: "Simple factual questions"
      agent_config: "configs/qa-agent.yaml"
      tests:
        - input: "What is 2+2?"
          expected: "4"
        - input: "Capital of France?"
          expected: "Paris"
        - input: "Largest planet?"
          expected: "Jupiter"
    
    - name: "reasoning"
      description: "Multi-step reasoning"
      agent_config: "configs/qa-agent.yaml"
      tests:
        - input: |
            A train leaves at 10am going 60mph.
            Another leaves at 11am going 80mph.
            When do they meet?
          expected: null  # free-form, will verify by semantic similarity
  
  benchmark:
    flavours:
      - name: "gpt4"
        llm_model: "openai/gpt-4"
        llm_temperature: 0.5
      
      - name: "gpt35"
        llm_model: "openai/gpt-3.5-turbo"
        llm_temperature: 0.5
      
      - name: "claude"
        llm_model: "anthropic/claude-3-opus"
        llm_temperature: 0.5
    
    runs_per_scenario: 10
    timeout_per_run: 120
    max_workers: 8
  
  pipeline:
    - step: "normalize"
      config:
        format: "parquet"
        compression: "snappy"
    
    - step: "compute_metrics"
      config:
        metrics:
          - name: "answer_correctness"
            type: "similarity"
            params:
              threshold: 0.8
              model: "sentence-transformers/all-MiniLM-L6-v2"
          
          - name: "response_latency_ms"
            type: "percentile"
            params:
              p: 95
          
          - name: "tool_calls_count"
            type: "count"
            params:
              field: "tool_calls"
    
    - step: "aggregate"
      config:
        group_by: ["scenario", "flavour"]
        aggregations: ["mean", "std", "min", "max"]
```

---

## Running Experiments

### CLI

```bash
# Run experiment
mas-lab benchmark run experiments/qa-evaluation.yaml

# Check before running
mas-lab check experiments/qa-evaluation.yaml -v

# Resume
mas-lab benchmark run experiments/qa-evaluation.yaml --resume <benchmark_id>
```

### Python

```python
from mas.lab.labs import Lab

lab = Lab("path/to/lab")
exp = lab.experiment("qa-evaluation")

# Get results
art = exp.artifact(kind="dataframe")
results_df = art.load()

# Analyze
print(results_df.groupby("flavour")[
    ["answer_correctness", "response_latency_ms"]
].mean())
```

---

## Best Practices

1. **Start simple**: Minimal scenarios, 1-2 runs per scenario first
2. **Version experiments**: Use semantic versioning (1.0.0, 1.1.0, etc.)
3. **Document metrics**: Explain what each metric measures
4. **Timeout wisely**: Set reasonable timeouts (usually 30-60 seconds)
5. **Use flavours for A/B testing**: Compare models systematically
6. **Validate pipeline**: Run `mas-lab check-run` before full benchmark
7. **Save intermediate results**: Enable checkpoints for long runs

See [designing-experiments.md](designing-experiments.md) for advanced patterns.

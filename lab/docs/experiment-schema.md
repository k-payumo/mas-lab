# Experiment Schema Reference

Complete specification for experiment YAML/JSON files used with `mas-lab`.

## Overview

An experiment definition specifies:

- What agent/scenario combinations to run
- Test cases and scenarios
- Benchmark settings (models, flavours, variations)
- Data collection and artifact generation
- Analysis pipeline configuration

## Root Schema

```yaml
# experiment.yaml
apiVersion: "mas.framework/v1"
kind: "Experiment"
metadata:
  name: "my-experiment"
  version: "1.0.0"
spec:
  # Experiment type & configuration
  type: "benchmark"
  
  # Variables to track (results schema)
  vars:
    metrics:
      - "answer_correctness"
      - "response_time"
      - "tool_efficiency"
  
  # Scenarios: test configurations
  scenarios:
    - name: "baseline"
      description: "Baseline scenario"
      agent_config: "agent.yaml"
      tests:
        - input: "What is 2+2?"
          expected: "4"
        - input: "What is the capital of France?"
          expected: "Paris"
  
  # Benchmark settings
  benchmark:
    flavours:
      - name: "local"
        llm_model: "openai/gpt-4"
      - name: "alternate"
        llm_model: "anthropic/claude-3-opus"
    runs_per_scenario: 3
    timeout_per_run: 60
  
  # Pipeline processors (analysis)
  pipeline:
    - step: "normalize"
      config:
        output_format: "parquet"
    - step: "compute_metrics"
      config:
        metrics: ["correctness", "latency", "tool_count"]
```

## Metadata (`metadata`)

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `name` | string | ✅ | Experiment identifier (alphanumeric, hyphens) |
| `version` | string | ✅ | Semantic version (e.g., "1.0.0") |
| `description` | string | ❌ | Human-readable description |
| `tags` | string[] | ❌ | Labels for categorization |

## Spec Fields (`spec`)

### Type (`spec.type`)

| Type | Purpose |
| --- | --- |
| `benchmark` | Run multiple scenarios, collect metrics, analyze results |
| `ablation` | Compare agent configurations systematically |
| `comparison` | Run multiple models/flavours on same tests |
| `validation` | Verify correctness against expected outputs |

### Variables (`spec.vars`)

Declare what data will be collected per run.

```yaml
vars:
  metrics:
    - "answer_correctness"        # 0-1 score
    - "response_time_ms"          # milliseconds
    - "tool_calls_count"          # number of tools used
    - "context_tokens_used"       # tokens in context
  
  custom_fields:
    - "reasoning_chain"           # captured during run
    - "agent_state"               # final agent state
```

### Scenarios (`spec.scenarios[]`)

Define test configurations.

```yaml
scenarios:
  - name: "baseline"
    description: "Baseline agent configuration"
    agent_config: "agent.yaml"
    flavour: "local"              # optional: override default
    tests:
      - input: "What is 2+2?"
        expected: "4"
      - input: "What is the capital of France?"
        expected: "Paris"
  
  - name: "with_memory"
    description: "Agent with memory enabled"
    agent_config: "agent-with-memory.yaml"
    tests:
      - { input: "Remember this: the answer is 42", expected: null }
      - { input: "What did I tell you?", expected: "42" }
```

#### Test Fields

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `input` | string | ✅ | User input/query for the agent |
| `expected` | string | ❌ | Expected output (for validation) |
| `setup` | string | ❌ | Pre-run setup (e.g., database state) |
| `context` | object | ❌ | Additional context for this test |

### Benchmark Settings (`spec.benchmark`)

```yaml
benchmark:
  # Flavours: runtime configurations (model, endpoint, etc.)
  flavours:
    - name: "gpt4"
      llm_model: "openai/gpt-4"
      llm_api_base: "https://api.openai.com/v1"
    
    - name: "claude"
      llm_model: "anthropic/claude-3-opus"
  
  # How many times to run each scenario/flavour combo
  runs_per_scenario: 3
  
  # Timeout per run (seconds)
  timeout_per_run: 60
  
  # Skip scenarios matching pattern
  skip_scenarios: ["debug"]
  
  # Parallel execution
  max_workers: 4
```

### Pipeline (`spec.pipeline[]`)

Post-run data processing steps.

```yaml
pipeline:
  - step: "normalize"
    config:
      format: "parquet"
      compression: "snappy"
  
  - step: "compute_metrics"
    config:
      metrics:
        - name: "correctness"
          type: "exact_match"  # exact_match, similarity, custom
        - name: "latency"
          type: "percentile"
          params: { p: 95 }
  
  - step: "aggregate"
    config:
      group_by: ["scenario", "flavour"]
      aggregations: ["mean", "std", "min", "max"]
```

## Complete Example

```yaml
apiVersion: "mas.framework/v1"
kind: "Experiment"
metadata:
  name: "qa-system-evaluation"
  version: "1.0.0"
  description: "Evaluate QA system across model variants"
  tags:
    - "qa"
    - "production"
spec:
  type: "comparison"
  
  vars:
    metrics:
      - "answer_correctness"
      - "response_time_ms"
      - "tool_calls_count"
      - "citation_accuracy"
  
  scenarios:
    - name: "simple_qa"
      description: "Simple factual questions"
      agent_config: "qa-agent.yaml"
      tests:
        - input: "What is the capital of France?"
          expected: "Paris"
        - input: "Who won the 2024 Olympics?"
          expected: null  # free-form answer
    
    - name: "complex_reasoning"
      description: "Multi-step reasoning required"
      agent_config: "qa-agent.yaml"
      tests:
        - input: "If Alice has 5 apples and Bob has 3, how many total?"
          expected: "8"
  
  benchmark:
    flavours:
      - name: "gpt4"
        llm_model: "openai/gpt-4"
      - name: "gpt35"
        llm_model: "openai/gpt-3.5-turbo"
      - name: "claude"
        llm_model: "anthropic/claude-3-opus"
    
    runs_per_scenario: 5
    timeout_per_run: 120
    max_workers: 8
  
  pipeline:
    - step: "normalize"
      config:
        format: "parquet"
    
    - step: "compute_metrics"
      config:
        metrics:
          - name: "correctness"
            type: "similarity"
            params:
              threshold: 0.8
    
    - step: "aggregate"
      config:
        group_by: ["scenario", "flavour"]
```

## Usage

### Run Experiment

```bash
mas-lab benchmark run experiment.yaml
```

### Check Experiment

```bash
mas-lab check experiment.yaml -v
```

### Access Results

```python
from mas.lab.labs import Lab

lab = Lab("path/to/lab")
exp = lab.experiment("my-experiment")

# Get results
runs_df = exp.artifact().load()
print(runs_df[["scenario", "answer_correctness"]].groupby("scenario").mean())
```

## Validation

On load, experiments validate:

- All required fields present
- Scenarios reference existing agent configs
- Metrics are valid names
- Pipeline steps are known processors
- Timeout and runs values are reasonable

See [mas-lab/lab/docs/](../../lab/docs) for pipeline step documentation and how to write custom processors.

# Mas-Lab API Reference

Core library API for experiment design, benchmarking, and analysis.

## Overview

The mas-lab API provides:

- `Lab` — access experiments and results
- `Experiment` — run configurations and scenarios
- `Benchmark` — execution and management
- `Artifacts` — data collection and storage
- `Pipeline` — post-run processing

## Lab

Top-level access point for lab data.

### Constructor

```python
from mas.lab.labs import Lab

lab = Lab()                              # default lab
lab = Lab("path/to/lab")               # specific lab directory
lab = Lab("path/to/lab", name="v2")    # custom name
```

**Parameters:**

- `path`: Lab root directory (default: current working directory)
- `name`: Lab identifier (default: folder name)

---

### Methods

#### `experiment(name: str) -> Experiment`

Get experiment by name.

```python
exp = lab.experiment("01-baseline")
```

**Parameters:**

- `name`: Experiment folder name or ID

**Returns:** `Experiment` instance

**Raises:**

- `KeyError`: Experiment not found

---

#### `experiments() -> list[Experiment]`

List all experiments.

```python
for exp in lab.experiments():
    print(f"{exp.name}: {len(exp.runs)} runs")
```

**Returns:** List of `Experiment` instances

---

#### `benchmarks() -> list[dict]`

List all benchmark runs.

```python
for bmark in lab.benchmarks():
    print(f"{bmark['id']}: {bmark['status']}")
```

**Returns:** List of benchmark metadata dicts

---

### Properties

#### `path: Path`

Lab root directory.

```python
print(lab.path)  # /path/to/lab
```

---

#### `palette: Palette`

Color palette for visualizations.

```python
palette = lab.palette
print(palette.agent)    # primary color
print(palette.failure)  # error color
```

---

## Experiment

Single experiment configuration and results.

### Access

```python
exp = lab.experiment("01-baseline")
```

---

### Methods

#### `scenarios() -> list[Scenario]`

Get all scenarios in experiment.

```python
for scenario in exp.scenarios:
    print(f"{scenario.name}: {len(scenario.runs)} runs")
```

**Returns:** List of `Scenario` instances

---

#### `scenario(name: str) -> Scenario`

Get specific scenario.

```python
scenario = exp.scenario("baseline")
```

**Parameters:**

- `name`: Scenario name

**Returns:** `Scenario` instance

---

#### `artifact(kind: str = "dataframe", name: str = None)`

Get artifacts (results data).

```python
# Get runs dataframe
art = exp.artifact(kind="dataframe", name="impact")
runs_df = art.load()

# Get knowledge graphs (one per run)
kgs = exp.artifacts(kind="knowledge_graph")

# Get plot files
plots = exp.artifacts(kind="plot_file")
```

**Parameters:**

- `kind`: `"dataframe"`, `"knowledge_graph"`, `"plot_file"`
- `name`: Optional artifact name filter

**Returns:** Single artifact or list

---

#### `artifacts(kind: str = None, name: str = None)`

Get multiple artifacts.

```python
# All artifacts
all_arts = exp.artifacts()

# By kind
dfs = exp.artifacts(kind="dataframe")
plots = exp.artifacts(kind="plot_file")

# By name
impact = exp.artifacts(name="impact")
```

**Returns:** List of artifacts

---

#### `runs_list() -> list[Run]`

All runs in experiment.

```python
for run in exp.runs_list():
    print(f"{run.run_id}: {run.metrics}")
```

**Returns:** List of `Run` instances

---

### Properties

#### `name: str`

Experiment name/ID.

```python
print(exp.name)  # "01-baseline"
```

---

#### `path: Path`

Experiment directory.

```python
print(exp.path)  # /lab/experiments/01-baseline
```

---

#### `runs: QuerySet`

Queryable run collection (see `QuerySet` below).

```python
# Get one run
run = exp.runs.one()

# Query by scenario
baseline_runs = exp.runs.filter(scenario="baseline")

# All runs
all_runs = exp.runs.all()
```

---

#### `vars: dict`

Experiment configuration variables.

```python
metrics = exp.vars.get("metrics", [])
print(metrics)  # ["correctness", "latency"]
```

---

#### `benchmark_path: Path`

Path to benchmark data.

```python
print(exp.benchmark_path)  # /lab/.mas-lab/benchmarks/cdf7f49b
```

---

#### `trajectory: dict`

First run's full trajectory (calls, state, outputs).

```python
first_run = exp.runs.one()
traj = first_run.trajectory
print(traj.get("calls"))
```

---

## Scenario

Test configuration within an experiment.

### Access

```python
scenario = exp.scenario("baseline")
# or
scenario = exp.scenarios[0]
```

---

### Properties

#### `name: str`

Scenario name.

```python
print(scenario.name)  # "baseline"
```

---

#### `runs: list[Run]`

Runs for this scenario.

```python
for run in scenario.runs:
    print(f"{run.run_id}: {run.status}")
```

---

#### `tests: list[dict]`

Test cases in scenario.

```python
for test in scenario.tests:
    print(f"Input: {test['input']}")
    print(f"Expected: {test.get('expected')}")
```

---

## Run

Single agent execution record.

### Access

```python
run = exp.runs.one()
run = scenario.runs[0]
```

---

### Properties

#### `run_id: str`

Unique run identifier.

```python
print(run.run_id)  # "run-abc123"
```

---

#### `scenario: str`

Scenario this run belongs to.

```python
print(run.scenario)  # "baseline"
```

---

#### `status: str`

Run status.

```python
print(run.status)  # "completed", "failed", "timeout"
```

---

#### `metrics: dict`

Computed metrics for this run.

```python
print(run.metrics)
# {
#     "correctness": 0.95,
#     "latency_ms": 234,
#     "tool_calls": 3
# }
```

---

#### `trajectory: dict`

Full execution trace (calls, reasoning, outputs).

```python
calls = run.trajectory.get("calls", [])
for call in calls:
    print(f"Agent: {call['agent_id']}")
    print(f"Output: {call['output']}")
    print(f"Tools: {call.get('tool_calls')}")
```

---

#### `artifacts(kind: str = None)`

Artifacts for this run.

```python
# Knowledge graph for this run
kgs = run.artifacts(kind="knowledge_graph")
```

---

## Artifact Types

### DataFrameArtifact

Tabular results (parquet-backed).

```python
art = exp.artifact(kind="dataframe")

# Load full dataframe
df = art.load()

# Load call-level data (if available)
calls_df = art.load_calls()

# Get companion parquet if present
trajectories = art.load()  # automatic companion merging
```

**Methods:**

- `load() -> pd.DataFrame` — Load primary parquet (with companion merge if available)
- `load_calls() -> pd.DataFrame` — Load companion call-level data

**Properties:**

- `name: str` — Artifact name (e.g., "impact")
- `parquet_file: Path` — Path to parquet file

---

### KnowledgeGraph

Execution trace as graph structure.

```python
kgs = exp.artifacts(kind="knowledge_graph")

kg = kgs[0]
print(kg.data)  # full trajectory dict
```

**Properties:**

- `data: dict` — Trajectory data
- `run_id: str` — Associated run ID

---

### PlotFile

Generated visualization.

```python
plots = exp.artifacts(kind="plot_file")

for plot in plots:
    plot.display(width=900)  # inline IPython render
    print(plot.path)         # file path
```

**Methods:**

- `display(width: int = 900)` — Inline IPython render (SVG/HTML/PNG)

**Properties:**

- `path: Path` — File path
- `format: str` — `"svg"`, `"png"`, `"html"`

---

## Pipeline

Post-run data processing.

### Available Steps

| Step | Purpose | Config |
| --- | --- | --- |
| `normalize` | Convert to standard format | `format: "parquet"` |
| `compute_metrics` | Calculate metrics | `metrics: [...]` |
| `aggregate` | Summarize by groups | `group_by: [...]` |

### Custom Steps

Extend post-processing:

```python
from mas.lab.pipeline import PipelineStep

class CustomMetric(PipelineStep):
    name = "custom_metric"
    
    def process(self, runs_df):
        runs_df["my_score"] = ...
        return runs_df
```

Then reference in experiment:

```yaml
pipeline:
  - step: "my_company.custom.CustomMetric"
    config:
      param: "value"
```

---

## QuerySet

Queryable collection of runs.

```python
runs = exp.runs  # QuerySet

# Filter
baseline = runs.filter(scenario="baseline")

# All
all_runs = runs.all()

# One (raises if 0 or >1)
first = runs.one()

# First
first = runs.first()

# Count
n = runs.count()
```

---

## Complete Example

```python
from mas.lab.labs import Lab
import pandas as pd

# Load lab
lab = Lab("path/to/lab")
exp = lab.experiment("01-baseline")

# Get results
art = exp.artifact(kind="dataframe", name="impact")
runs_df = art.load()

# Analyze by scenario
summary = runs_df.groupby("scenario")[
    ["correctness", "latency_ms", "tool_calls"]
].agg(["mean", "std", "min", "max"])

print(summary)

# Plot first run's execution chain
from mas.lab.execution_chain import execution_chain_graph
import matplotlib.pyplot as plt

run = exp.runs.one()
execution_chain_graph(run.trajectory, level="agents", palette=lab.palette)
plt.show()
```

For more details:

- [experiment-schema.md](../schemas/experiment-schema.md)
- [designing-experiments.md](../../lab/docs/designing-experiments.md)
- [benchmark.md](../../lab/docs/benchmark.md)

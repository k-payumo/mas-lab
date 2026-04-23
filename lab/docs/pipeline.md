# mas-lab benchmark pipeline — overview

> The declarative post-processing layer that runs on top of benchmark results:
> normalize traces → evaluate → build knowledge graph → visualize.

---

## What the pipeline is

The benchmark pipeline is a **YAML-declared DAG of steps** that runs after
(or during) a `benchmark run`. Its purpose is to turn raw `events.jsonl`
traces into evaluated, structured, visualised artifacts — without writing
ad-hoc scripts.

```
benchmark run experiment.yaml
          ↓
    output/benchmark/runs/
      {scenario}__{item}__{r}/
        traces/events.jsonl    ←── raw trace per run
                               │
    pipeline.yaml ─────────────┤
          ↓                    ↓
    normalize_manifold      extract_trajectories
          ↓                    ↓
    neo4j_push          annotate_metrics / embed
          ↓                    ↓
    trajectory plots      eval_ioc / analysis
          ↓                    ↓
           ────────── plot ────────
                           ↓
                      SVG / HTML reports
```

---

## Quick start

```bash
# 1. Run the benchmark (produces events.jsonl per run)
mas-lab benchmark run experiments/01-exploration/experiment.yaml --single-run

# 2. Run the post-processing pipeline
mas-lab benchmark pipeline run experiments/01-exploration/pipeline.yaml

# 3. Inspect and debug
mas-lab benchmark pipeline validate pipeline.yaml
mas-lab benchmark pipeline plan pipeline.yaml
mas-lab benchmark pipeline show pipeline.yaml

# 4. If a step fails, restart it without re-running everything
mas-lab benchmark step list <benchmark_id>
mas-lab benchmark step restart <benchmark_id> normalize-item1
```

---

## Navigation

| Document | Contents |
|----------|----------|
| **[pipeline.md](pipeline.md)** (this file) | Architecture, YAML schemas, quickstart |
| **[pipeline-steps.md](pipeline-steps.md)** | Step type reference (experiment, dataset, normalize_manifold, neo4j_push, eval_ioc, annotate_metrics, embed, plot, …) |
| **[pipeline-processors.md](pipeline-processors.md)** | Processor registry, plot library specs (ioc_radar, shapley_bars, ablation_heatmap, trajectory_gantt) |
| **[cognitive-mas/docs/ioc-eval.md](../../cognitive-mas/docs/ioc-eval.md)** | Evaluation functions: IoC scoring, MCE metrics, MASTraceProvider, eval-output |

---

## Key concepts

### Artifacts

Artifacts are typed data containers that flow between pipeline steps.

| Artifact | Kind string | Description |
|----------|-------------|-------------|
| `Trajectory` | `trajectory` | Raw or loaded MAS execution trace (events list + optional path) |
| `AnnotatedTrajectory` | `annotated_trajectory` | `Trajectory` + analyst highlights + notes |
| `PlotFile` | `plot_file` | Rendered visualisation (HTML / SVG / PNG). Has `.path` or `.data` |

```python
from mas.lab.artifacts import Trajectory, AnnotatedTrajectory, PlotFile

# Load a trace
t = Trajectory(path=Path("events.jsonl"))
t.load()  # populated t.events list

# Or from run_id — auto-resolved from ~/.mas-data/trace-cache/
t = Trajectory(run_id="d823045faace91c1d550")
t.load()
```

### Processors

A `Processor` is a stateless callable that transforms one artifact kind into
another. They are registered by name and can be used:

1. **In a `type: processor` pipeline step** via the `processor:` key
2. **Via `mas-lab run processor`** from the CLI

See [pipeline-processors.md](pipeline-processors.md) for the full registry.

### Step types

Each step in a pipeline YAML has a `type:` that maps to a built-in class.
Dependencies flow via `depends_on:` — a step receives the upstream step's
`StepOutput.data` dict automatically.

See [pipeline-steps.md](pipeline-steps.md) for the full reference.

---

## experiment.yaml schema

The experiment YAML configures the benchmark run (what MAS to run, on what
dataset, with which scenario overlays, how many repetitions).

```yaml
experiment:
  name: "01-semantic-grouping"      # short identifier
  version: "v1"
  description: >
    Human-readable description of the experiment's objective.

  # ── MAS configuration ───────────────────────────────────────────────────
  mas:
    manifest: "path/to/mas.yaml"                # optional — use when one MAS
    configs_dir: "path/to/overlays/"             # directory with scenario YAML
    base_scenario: "baseline"                    # default overlay applied first

  # ── Dataset ─────────────────────────────────────────────────────────────
  dataset:
    path: "datasets/benchmark.json"              # JSON file with "items" list
                                                 # each item: {id, prompt, ...}

  # ── Scenarios ───────────────────────────────────────────────────────────
  scenarios:
    - id: baseline
      overlay: baseline                          # overlay YAML filename (no ext)
      description: "Reference — no capability overlays"
      tags: ["reference", "baseline"]

    - id: full
      overlay: full
      description: "All capabilities enabled"
      tags: ["treatment"]

  # ── Output ──────────────────────────────────────────────────────────────
  output_dir: "output/01-semantic-grouping"      # relative to experiment.yaml

  # ── Execution ───────────────────────────────────────────────────────────
  execution:
    n_runs: 3                   # repetitions per (scenario × item) cell
    strategy: coverage          # coverage (breadth-first) | depth (depth-first)
    timeout_s: 120              # per-run timeout
    pause_between_runs_s: 2.0   # sleep between runs (rate-limiting)
```

**Run output layout** (produced by the benchmark loop):

```
output/01-semantic-grouping/
  baseline/
    item1/r1/        run_info.json + .run_ref
    item1/r2/
    item51/r1/
    ...
  full/
    item1/r1/
    ...
```

Traces are stored in the trace-cache (`~/.mas-data/trace-cache/{run_hash}/traces/events.jsonl`).

---

## pipeline.yaml schema

The pipeline YAML configures the post-processing DAG.

```yaml
pipeline:
  name: "my-experiment-plots"
  version: "v1"
  description: >
    Post-processing pipeline for my-experiment.

  output:
    base_dir: "../../output/my-plots"       # base for all step output paths

  steps:

    # ── Step definition ───────────────────────────────────────────────────
    - name: normalize-item1           # unique step identifier
      type: normalize_manifold        # step type (see pipeline-steps.md)
      phase: pre                      # optional: "pre" = runs before main loop
      depends_on: []                  # list of step names (empty = no deps)
      config:                         # type-specific config dict
        log_path: output/baseline/item1/r1/traces/events.jsonl
        run_id: baseline__item1__r1

    - name: trajectory-item1
      type: processor
      processor: multilevel-trajectory-plotter
      depends_on: [normalize-item1]
      config:
        fmt: html
        title: "My experiment — item 1"
        output: reports/trajectory-item1.html
```

### Dependency protocol

When step B declares `depends_on: [A]`:

- B receives the `StepOutput.data` dict from A
- Standard keys that steps pass downstream:
  - `trace_path` — path to `events.jsonl`
  - `kg_path` — path to `kg.json`
  - `nodes`, `edges` — in-memory graph node/edge lists
  - `trajectories` — list of trajectory dicts
  - `dataframe` — pandas DataFrame (from analysis step)
  - `scores`, `shapley_values` — eval result dicts (for plot steps)
  - `artifact` — any `Artifact` subclass (for processor steps)

### `phase: pre`

Steps with `phase: pre` run **before** the benchmark loop. Used for:

- `generate_dataset` — LLM-generated dataset written before runs start
- Dataset pre-processing

---

## Full example: knowledge graph pipeline

```yaml
pipeline:
  name: "trip-planner-kg"
  output:
    base_dir: "../../output/kg"

  steps:

    - name: normalize-item1
      type: normalize_manifold
      config:
        log_path: "../../output/01/baseline/item1/r1/traces/events.jsonl"
        run_id: baseline__item1__r1

    - name: push-item1
      type: neo4j_push
      depends_on: [normalize-item1]
      config:
        dry_run: false
        clear_run: true

    - name: trajectory-item1
      type: processor
      processor: multilevel-trajectory-plotter
      depends_on: [normalize-item1]
      config:
        fmt: html
        output: reports/trajectory-item1.html
```

---

## Full example: IoC evaluation pipeline

```yaml
pipeline:
  name: "sre-triage-ioc-eval"
  output:
    base_dir: "../../output/eval"

  steps:

    - name: extract
      type: extract_trajectories
      config:
        runs_dir: "../../output/01-exploration/runs"

    - name: ioc-baseline
      type: eval_ioc
      config:
        log_path: "../../output/01/runs/baseline__item0__r1/traces/events.jsonl"
        overlay: baseline
        fixture_path: "datasets/incidents/payment-async-timeout.yaml"

    - name: ioc-full
      type: eval_ioc
      config:
        log_path: "../../output/01/runs/full__item0__r1/traces/events.jsonl"
        overlay: full
        fixture_path: "datasets/incidents/payment-async-timeout.yaml"

    - name: radar
      type: plot
      depends_on: [ioc-baseline, ioc-full]
      config:
        spec: ioc_radar
        params:
          title: "SRE-Triage — IoC capability radar"
```

---

## Command reference

```bash
# Validate pipeline YAML (schema + dep graph)
mas-lab benchmark pipeline validate pipeline.yaml

# Show step list + dependency graph
mas-lab benchmark pipeline show pipeline.yaml

# Show execution plan (step order, what would run)
mas-lab benchmark pipeline plan pipeline.yaml

# Run the pipeline
mas-lab benchmark pipeline run pipeline.yaml

# Inspect steps of a completed benchmark
mas-lab benchmark step list <benchmark_id>
mas-lab benchmark step show <benchmark_id> <step_name>
mas-lab benchmark step restart <benchmark_id> <step_name>
```

---

## Related

- [pipeline-steps.md](pipeline-steps.md) — step type reference
- [pipeline-processors.md](pipeline-processors.md) — processor registry + plot library
- [cognitive-mas/docs/ioc-eval.md](../../cognitive-mas/docs/ioc-eval.md) — IoC scoring, MCE, annotate_metrics
- [benchmark.md](benchmark.md) — benchmark run configuration
- [designing-experiments.md](designing-experiments.md) — experiment design guide

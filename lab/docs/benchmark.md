# Benchmark — Guide

> Declarative, reproducible benchmarking for multi-agent systems.
> Run experiments, track results, score with IoC metrics, push to the knowledge graph.

---

## Contents

| Section | Description |
|---------|-------------|
| [What it is](#what-it-is) | Role in the stack, key properties |
| [Quickstart](#quickstart) | End-to-end tutorial in 5 steps |
| [Core concepts](#core-concepts) | Runs, scenarios, strategies, idempotency |
| [experiment.yaml schema](#experimentyaml-schema) | Full annotated YAML reference |
| [Output layout](#output-layout) | Where files land, trace-cache |
| [Run lifecycle](#run-lifecycle) | State machine, locking, resume |
| [CLI reference](#cli-reference) | All commands and options — including `benchmark migrate` |
| [Data layout and ~/mas-data/](#data-layout-and-mas-data) | Canonical data root, migration convention |
| [Post-processing pipeline](#post-processing-pipeline) | Pipeline YAML overview + link to sub-docs |
| [Pattern overlays](#pattern-overlays) | Design-pattern overlay format |
| [Python API](#python-api) | Programmatic usage |
| [Related docs](#related-docs) | Map to sub-documents |

---

## What it is

The benchmark module is the **experiment runner** of `mas-lab`. It wraps `mas-ctl`
to run a full MAS across a dataset × scenario × repetition matrix, persists all
traces, and provides tooling to resume interrupted runs, score outputs, and render
visualisations.

```
experiment.yaml          ← declarative experiment definition
       │
mas-lab benchmark run
       │
mas-ctl run-mas          ← actually executes the MAS for each run
       │
events.jsonl (per run)   ← raw execution trace (in trace-cache)
       │
pipeline.yaml            ← optional post-processing DAG
       │
kg.json → Neo4j          ← knowledge graph
IoC scores               ← capability metrics
SVG / HTML reports       ← visualisations
```

**Key properties:**

- **Idempotent** — re-running resumes from the last successful run; no duplicate execution.
- **Declarative** — `experiment.yaml` is committed to git; the run is fully reproducible.
- **Observable** — every trace lands in `~/.mas-data/trace-cache/`; nothing is lost.
- **Composable** — the post-processing pipeline is a separate YAML DAG that consumes traces.

---

## Quickstart

### Prerequisites

```bash
# Install mas-lab in editable mode
uv pip install -e "mas-lab[all]"

# Verify
mas-lab --version
```

### Step 1 — Write experiment.yaml

Create `experiments/01-my-exp/experiment.yaml`:

```yaml
experiment:
  name: "01-my-exp"
  version: "v1"
  description: >
    Compare baseline vs full capability overlay on 3 dataset items.

  mas:
    manifest: "../../examples/fault-injection.lab/mas.yaml"
    configs_dir: "../../examples/fault-injection.lab/overlays/"
    base_scenario: "baseline"

  dataset:
    path: "../../datasets/benchmark.json"

  scenarios:
    - id: baseline
      description: "All capabilities OFF"
      tags: ["reference", "lower-bound"]
    - id: full
      description: "All capabilities ON"
      tags: ["reference", "upper-bound"]

  execution:
    n_runs: 1          # use 5 for final runs
    timeout_s: 120
    pause_between_runs_s: 2.0
    strategy: coverage

  output_dir: "output/01-my-exp"
```

### Step 2 — Dry-run (validate config)

```bash
mas-lab benchmark run experiments/01-my-exp/experiment.yaml --dry-run
```

This validates the YAML, checks MAS manifest resolution, and prints the
execution plan without calling `mas-ctl`.

### Step 3 — Single scenario sanity check

```bash
mas-lab benchmark run experiments/01-my-exp/experiment.yaml --single-run
```

Runs exactly one scenario to verify LLM connectivity and plugin loading
before committing to the full matrix.

### Step 4 — Full benchmark

```bash
mas-lab benchmark run experiments/01-my-exp/experiment.yaml
```

Runs all `scenarios × items × n_runs`. A progress bar shows live status.
If interrupted, re-running the same command resumes from where it stopped.

### Step 5 — Inspect results

```bash
# List all runs
mas-lab benchmark list

# Show details of the latest run
mas-lab benchmark show last

# Watch live progress (if still running)
mas-lab benchmark follow experiments/01-my-exp/experiment.yaml
```

---

## Core concepts

### Run

A **run** is the atomic unit of execution: one MAS call for one dataset item
in one scenario with one repetition index.

```
run = scenario × item × repetition
```

Example: `baseline__item1__r2` — scenario `baseline`, item 1, 2nd repetition.

### Benchmark

A **benchmark** groups all runs produced by one invocation of
`mas-lab benchmark run`. It has a UUID, a name derived from the experiment,
status metadata, and a reference to the experiment YAML.

### Scenario

A **scenario** is a named overlay applied on top of the base MAS manifest.
Overlays inject design patterns, capability flags, or fault plugins.
See [Pattern overlays](#pattern-overlays).

### Dataset item

A record from `dataset.path`. Each item has an `id` and a `prompt` (at minimum).
Items are held fixed across scenarios to ensure comparability.

### Strategy

Controls the order in which runs are scheduled:

| Strategy | Behaviour | Use when |
|----------|-----------|---------|
| `coverage` | Breadth-first: one run per scenario before any scenario gets a second run | Default; ensures early coverage across all scenarios |
| `depth` | Depth-first: complete all runs for each scenario before moving on | Useful for live inspection of a single scenario |

### Idempotency

Runs that already have `status: completed` are **never re-executed**.
Runs that are `stale` (process died mid-run) are automatically retried on resume.
Use `--force` to start a fresh benchmark even if one already exists.

### Trace cache

All `events.jsonl` traces are stored in a content-addressed cache:

```
~/.mas-data/trace-cache/{run_hash}/traces/events.jsonl
```

Run output directories in `output/` contain a `.run_ref` file pointing to the
cache entry. The cache is never deleted automatically.

---

## experiment.yaml schema

Below is the complete annotated schema for `experiment.yaml`.

```yaml
experiment:

  # ── Identity ─────────────────────────────────────────────────────────────
  name: "my-experiment-01"   # unique identifier across all experiments
  version: "v1"                            # bump when breaking changes are made
  description: >
    One-paragraph summary of the experiment's objective and methodology.

  # ── MAS configuration ────────────────────────────────────────────────────
  mas:
    manifest: "path/to/mas.yaml"           # path to the MAS manifest
    configs_dir: "path/to/overlays/"       # directory containing overlay YAMLs
    base_scenario: "baseline"              # default overlay applied first

  # ── Dataset ──────────────────────────────────────────────────────────────
  dataset:
    path: "datasets/benchmark.json"        # JSON file with top-level "items" list
    item_ids: [1, 51, 126]                 # optional: include only these item IDs
    exclude_ids: []                        # optional: exclude these item IDs
    tags: ["easy"]                         # optional: filter by tag
    max_items: 20                          # optional: cap at first N items

  # ── Scenarios ─────────────────────────────────────────────────────────────
  scenarios:
    - id: baseline
      overlay: baseline                    # overlay filename without extension
      description: "All capabilities OFF"
      tags: ["reference", "lower-bound"]

    - id: full
      overlay: full
      description: "All capabilities ON"
      tags: ["reference", "upper-bound"]

    - id: memory-only
      overlay: mitigate-C1
      description: "Episodic memory enabled, all other capabilities OFF"
      tags: ["treatment", "C1"]

  # ── Output ────────────────────────────────────────────────────────────────
  output_dir: "output/01-exploration"      # created relative to experiment.yaml

  # ── Execution ─────────────────────────────────────────────────────────────
  execution:
    n_runs: 5                              # repetitions per (scenario × item) cell
    strategy: coverage                     # coverage (breadth-first) | depth (depth-first)
    timeout_s: 120                         # per-run timeout
    pause_between_runs_s: 2.0             # sleep between runs (rate limiting)

  # ── Evaluation (optional inline scoring) ─────────────────────────────────
  evaluation:
    method: trace_only                     # trace_only | ioc_score
```

### Minimal example

```yaml
experiment:
  name: "01-probe"
  mas:
    manifest: "examples/fault-injection.lab/mas.yaml"
  dataset:
    path: "datasets/benchmark.json"
    max_items: 3
  scenarios:
    - id: baseline
  execution:
    n_runs: 1
  output_dir: "output/probe"
```

---

## Output layout

```
output/01-exploration/
  baseline/
    item1/
      r1/
        run_info.json        ← run status, timestamps, metadata
        metrics.json         ← MCE session metric scores (written by eval_mce_batch)
        .run_ref             ← pointer to trace-cache entry
      r2/
        run_info.json
        .run_ref
    item51/r1/ …
  full/
    item1/r1/ …
  memory-only/
    item1/r1/ …

~/.mas-data/trace-cache/
  {run_hash}/
    traces/
      events.jsonl           ← raw MAS execution trace
```

**`run_info.json` schema:**

```json
{
  "run_id":       "baseline__item1__r1",
  "scenario":     "baseline",
  "item_id":      1,
  "repetition":   1,
  "status":       "completed",
  "started_at":   "2026-02-18T10:00:00Z",
  "finished_at":  "2026-02-18T10:01:32Z",
  "duration_s":   92,
  "process_pid":  12345,
  "error":        null
}
```

JSON schema: [`artefacts/run_info.schema.json`](../components/bench/src/mas/lab/manifests/schema/artefacts/run_info.schema.json)

**`metrics.json` schema** (written by [`eval_mce_batch`](pipeline-steps.md#eval_mce_batch)):

```json
{
  "schema_version": "1",
  "item_id":        "1",
  "scenario":       "baseline",
  "session": {
    "goal_success_rate":     {"value": 0.85, "reasoning": "...", "error": null},
    "groundedness":          {"value": 0.90, "reasoning": "...", "error": null},
    "response_completeness": {"value": 0.75, "reasoning": "...", "error": null},
    "task_delegation":       {"value": 0.95, "reasoning": "...", "error": null}
  },
  "agents":       {},
  "computed_at":  "2026-02-27T..."
}
```

JSON schema: [`artefacts/metrics.schema.json`](../components/bench/src/mas/lab/manifests/schema/artefacts/metrics.schema.json)
The `agents` key is empty in `schema_version: "1"` and reserved for future per-agent metrics.

---

## Run lifecycle

### State machine

Each run transitions through the following states:

```
TODO → RUNNING → COMPLETED
         │
         └──→ STALE ──→ (retried as RUNNING)
         │
         └──→ FAILED
```

| State | Meaning |
|-------|---------|
| `TODO` | Not yet started |
| `RUNNING` | Active process with a PID on record |
| `STALE` | Was `RUNNING` but PID no longer exists (process died) |
| `COMPLETED` | Finished successfully |
| `FAILED` | Terminated with an error |

On every resume (`mas-lab benchmark run ...` without `--force`):

1. All `RUNNING` scenarios are checked — if the PID is gone, they become `STALE`.
2. `STALE` scenarios are retried before `TODO` scenarios.
3. `COMPLETED` scenarios are **never** re-executed.

### Locking

A `.benchmark.lock` file is created when a benchmark starts and released on
exit (normal or interrupted). The lock contains the PID and timestamp, so
stale locks are automatically detected and cleared on the next run.

```bash
# Force-break a lock that is genuinely stuck
mas-lab benchmark run experiment.yaml --force-lock
```

---

## CLI reference

### `benchmark run`

Execute an experiment. Resumes automatically if a prior run exists.

```bash
# Normal run (resumes prior run)
mas-lab benchmark run experiments/01-exploration/experiment.yaml

# Force a fresh run
mas-lab benchmark run experiment.yaml --force

# Validate config and show plan — no execution
mas-lab benchmark run experiment.yaml --dry-run

# Single scenario smoke test
mas-lab benchmark run experiment.yaml --single-run

# Limit or sample the dataset
mas-lab benchmark run experiment.yaml --limit-scenarios 5
mas-lab benchmark run experiment.yaml --sample-scenarios 10

# Override run count
mas-lab benchmark run experiment.yaml --max-runs 3

# Execution strategy
mas-lab benchmark run experiment.yaml --strategy coverage   # default
mas-lab benchmark run experiment.yaml --strategy depth
```

| Flag | Default | Description |
|------|---------|-------------|
| `--force` | off | Always create a new run (ignore existing) |
| `--benchmark-id` | — | Resume a specific benchmark by ID |
| `--dry-run` | off | Validate config and show plan; no execution |
| `--single-run` | off | Run exactly 1 scenario |
| `--max-runs` | from YAML | Override `n_runs` |
| `--limit-scenarios` | — | Limit to first N scenarios |
| `--sample-scenarios` | — | Randomly sample N scenarios |
| `--strategy` | `coverage` | `coverage` (breadth-first) or `depth` (depth-first) |
| `-o / --output-dir` | from YAML | Override output directory |
| `--trace-cache` | `~/.mas-data/trace-cache` | Override trace-cache location |
| `--force-lock` | off | Force-break existing lock |
| `--flavour` | `local` | Runtime flavour YAML name |
| `--progress / --no-progress` | progress | Toggle real-time progress bar |

---

### `benchmark list`

List all benchmark runs, with optional filters.

```bash
mas-lab benchmark list
mas-lab benchmark list --status completed
mas-lab benchmark list --limit 10 --format markdown
```

| Flag | Default | Description |
|------|---------|-------------|
| `--status` | — | Filter: `running`, `completed`, `failed`, `stale` |
| `--limit` | `20` | Maximum runs to display |
| `--format` | `simple` | `simple` / `plain` / `grid` / `pipe` / `markdown` / `csv` / `tsv` / `json` / `jsonl` |

---

### `benchmark show`

Show details of a specific run.

```bash
mas-lab benchmark show <benchmark_id>
mas-lab benchmark show last                         # most recent run
mas-lab benchmark show <benchmark_id> plots
mas-lab benchmark show <benchmark_id> manifold-trace
mas-lab benchmark show <benchmark_id> otel-traces
mas-lab benchmark show <benchmark_id> --format json
```

Available views: `info` (default) · `plots` · `manifold-trace` · `otel-traces`

---

### `benchmark follow`

Poll `run_info.json` files and print a live tally until all runs finish.

```bash
mas-lab benchmark follow experiments/01-exploration/experiment.yaml

# No-wait: print a single snapshot and exit
mas-lab benchmark follow experiment.yaml --once

# Custom polling interval
mas-lab benchmark follow experiment.yaml --interval 10
```

| Flag | Default | Description |
|------|---------|-------------|
| `--interval` | `5.0` | Polling interval in seconds |
| `--once` | off | Print one snapshot then exit |

---

### `benchmark analyze`

Re-generate plots and statistics for a completed benchmark.

```bash
mas-lab benchmark analyze <benchmark_id>
mas-lab benchmark analyze <benchmark_id> \
  --experiment-yaml path/to/experiment.yaml
```

---

### `benchmark update`

Edit metadata (name, tags) of an existing benchmark record.

```bash
mas-lab benchmark update <benchmark_id> --name "My experiment v2"
mas-lab benchmark update <benchmark_id> --add-tag ablation
mas-lab benchmark update <benchmark_id> --tags "v2,final"
mas-lab benchmark update <benchmark_id> --remove-tag wip
```

---

### `benchmark migrate`

Move a benchmark run directory to `~/mas-data/` (or any target) so that all
output data lives outside the repository.

```bash
# Auto-derive target from the experiment name in metadata.yaml
mas-lab benchmark migrate output/01-semantic-grouping

# Explicit target
mas-lab benchmark migrate ./output/my-run ~/mas-data/trip-planner/my-run

# Preview without touching the filesystem
mas-lab benchmark migrate ./output/my-run --dry-run

# Copy only — do NOT replace the old folder with a symlink
mas-lab benchmark migrate ./output/my-run --no-symlink

# Use a different canonical root instead of ~/mas-data
mas-lab benchmark migrate ./output/my-run --mas-data-root /mnt/shared/experiments
```

**What the command does:**

1. Validates that `SOURCE_DIR` contains a `metadata.yaml`.
2. Copies the entire directory tree to `TARGET_DIR`
   (auto-derived as `~/mas-data/<experiment_name>/` when omitted).
3. Patches all absolute paths in the copied `metadata.yaml`
   (`run_dir`, `results_file`, `plots_dir`).
4. Replaces `SOURCE_DIR` with a symlink pointing to `TARGET_DIR`
   (unless `--no-symlink`).

The operation is **idempotent** — if `SOURCE_DIR` is already a symlink pointing
to `TARGET_DIR` the command reports `Already migrated` and exits cleanly.

After running `migrate` you should also update `output_dir` in your
`experiment.yaml` and pipeline YAML files to the canonical `~/mas-data/` path so
that future runs write directly to the right location:

```yaml
# experiment.yaml
output_dir: ~/mas-data/trip-planner/01-semantic-grouping
```

---

### `benchmark step`

Inspect and restart individual pipeline steps attached to a benchmark.

```bash
# List all steps and their status
mas-lab benchmark step list <benchmark_id>

# Show details of one step
mas-lab benchmark step show <benchmark_id> <step_name>

# Re-run a single step without re-running the whole pipeline
mas-lab benchmark step restart <benchmark_id> <step_name>
```

Use `step restart` after fixing a bug in a single step — all other completed
steps stay as-is.

---

### `benchmark pipeline`

Manage and execute the post-processing pipeline.

```bash
# Validate pipeline YAML (schema + dependency graph)
mas-lab benchmark pipeline validate pipeline.yaml

# Show step list + dependency graph
mas-lab benchmark pipeline show pipeline.yaml

# Dry-run: show execution order without running
mas-lab benchmark pipeline plan pipeline.yaml

# Execute the pipeline
mas-lab benchmark pipeline run pipeline.yaml
```

---

## Post-processing pipeline

The pipeline is a **YAML-declared DAG** that turns `events.jsonl` traces into
evaluated, structured, visualised artifacts.

```
events.jsonl
    │
    ├── normalize_manifold  →  kg.json
    │        │
    │        ├── neo4j_push      →  Neo4j (idempotent MERGE)
    │        └── eval_ioc        →  ioc_scores.json
    │
    ├── annotate_metrics    →  metrics/faithfulness/scores.jsonl
    ├── embed               →  embeddings.parquet
    └── plot_trajectory     →  trajectory.html
```

**Minimal pipeline.yaml:**

```yaml
pipeline:
  name: "my-experiment-processing"
  output:
    base_dir: "output/processed"

  steps:
    - name: normalize-item1
      type: normalize_manifold
      config:
        log_path: "output/01/baseline/item1/r1/traces/events.jsonl"
        run_id:   "baseline__item1__r1"

    - name: push-item1
      type: neo4j_push
      depends_on: [normalize-item1]
      config:
        dry_run: false
        clear_run: true

    - name: ioc-item1
      type: eval_ioc
      depends_on: [normalize-item1]
      config:
        overlay: baseline
        fixture_path: "datasets/incidents/payment-async-timeout.yaml"
```

Run it:

```bash
mas-lab benchmark pipeline run pipeline.yaml
```

Restart a failed step without re-running everything:

```bash
mas-lab benchmark step list <benchmark_id>
mas-lab benchmark step restart <benchmark_id> push-item1
```

See the detailed sub-docs:

| Sub-document | Contents |
|--------------|----------|
| [pipeline.md](pipeline.md) | Architecture, artifact types, `experiment.yaml` + `pipeline.yaml` schemas, full examples |
| [pipeline-steps.md](pipeline-steps.md) | Reference for all step types: `experiment`, `dataset`, `generate_dataset`, `normalize_manifold`, `neo4j_push`, `eval_ioc`, `annotate_metrics`, `embed`, `plot`, … |
| [pipeline-processors.md](pipeline-processors.md) | Processor registry, plot library specs (`ioc_radar`, `shapley_bars`, `ablation_heatmap`, `trajectory_gantt`), custom processor API |
| [cognitive-mas/docs/ioc-eval.md](../../cognitive-mas/docs/ioc-eval.md) | IoC scoring, MCE LLM-as-judge metrics |

---

## Pattern overlays

A **pattern overlay** is a partial OASF manifest that applies a design pattern
(CoT, ReAct, Plan-Execute, …) on top of the base agent.

```yaml
# patterns/cot_balanced.yaml
api_version: "oasf.agent/v1alpha1"
kind: AgentOverlay
spec:
  design_pattern:
    type: "chain_of_thought"
    params:
      max_steps: 5
```

**Rules:**

- Only `spec.design_pattern` is overridden — tools, LLM config, and other fields come from the base agent.
- The `params` dict must match the `__init__` signature of the corresponding `DesignPatternContract` class.
- Overlays live in the `configs_dir` declared in `experiment.yaml` and are referenced by filename (without extension).

**Capability overlays** (fault injection, ablation, Shapley grids) use a different
schema — see [designing-experiments.md](designing-experiments.md) for the full
capability flag and fault injection overlay formats.

---

## Data layout and ~/mas-data/

All benchmark output data should live under `~/mas-data/` — **outside the
repository tree**.  This keeps the git index clean and makes the data portable
across machines via an external backup or shared mount.

### Recommended directory structure

```
~/mas-data/
  trip-planner/
    01-semantic-grouping/    ← benchmark run folder (metadata.yaml here)
    01-semantic-grouping-plots/
    benchmark/               ← mas-ctl example runs
  fault-injection/
    01-tutorial/
  biased-qa/
```

### How to configure `output_dir`

Point `output_dir` directly to the `~/mas-data/` path in your `experiment.yaml`:

```yaml
output_dir: ~/mas-data/trip-planner/01-semantic-grouping
```

The tilde is expanded at runtime.  Use the same path in `pipeline.yaml`:

```yaml
output:
  base_dir: ~/mas-data/trip-planner/01-semantic-grouping
```

### Migrating an existing run

If you have data that was generated under a relative `output/` directory inside
the repo, use `mas-lab benchmark migrate` to move it:

```bash
# Migrate all at once (auto-derive ~/mas-data/ targets)
mas-lab benchmark migrate output/01-semantic-grouping
mas-lab benchmark migrate lab/examples/fault-injection.lab/output

# Dry-run first to preview
mas-lab benchmark migrate ./output/my-run --dry-run
```

The command copies the data, patches `metadata.yaml`, and replaces the old
directory with a symlink so existing scripts that still use the old path continue
to work.

### Git hygiene

Add `**/output` (without trailing `/`) to `.gitignore` — this excludes both
real directories and symlinks pointing to them:

```gitignore
# Runtime outputs and symlinks pointing to ~/mas-data/
**/output
```

---

## Python API

The benchmark module exposes a programmatic interface for custom tooling.

```python
from mas.lab.benchmark.pipeline.benchmark_runner import BenchmarkRunner
from mas.lab.benchmark.pipeline.experiment_config import ExperimentConfig

# Load and validate experiment config
config = ExperimentConfig.from_file("experiments/01-my-exp/experiment.yaml")

# Create a runner (idempotent — resumes existing if present)
runner = BenchmarkRunner(config)

# Inspect the run plan
plan = runner.plan()
for run in plan.runs:
    print(run.run_id, run.status)

# Execute
result = runner.execute()
print(f"Completed: {result.n_completed} / {result.n_total}")
```

```python
from mas.lab.artifacts import Trajectory

# Load a trace by run_id (auto-resolved from trace-cache)
t = Trajectory(run_id="baseline__item1__r1")
t.load()

for event in t.events:
    print(event["kind"], event.get("agent_id"))
```

---

## Related docs

| Document | When to read |
|----------|-------------|
| [pipeline.md](pipeline.md) | Designing a post-processing pipeline |
| [pipeline-steps.md](pipeline-steps.md) | All step types and their config fields |
| [pipeline-processors.md](pipeline-processors.md) | Adding custom processors, built-in plot specs |
| [cognitive-mas/docs/ioc-eval.md](../../cognitive-mas/docs/ioc-eval.md) | IoC scoring, MCE LLM-as-judge metrics |
| [designing-experiments.md](designing-experiments.md) | Designing ablation / injection / Shapley experiments for MAS IoC |
| [benchmark-state-architecture.md](benchmark-state-architecture.md) | Run state machine, locking internals, stale detection |
| [multi-scenario-format.md](multi-scenario-format.md) | Multi-scenario dataset format reference |
| [stateful_benchmark_management.md](stateful_benchmark_management.md) | Stateful benchmark management details |
| [../components/graph/README.md](../components/graph/README.md) | Knowledge graph: normalize → validate → push → Neo4j |

# Pipeline Step Types — Reference

> All step types usable in `pipeline.yaml`.
> See [pipeline.md](pipeline.md) for the overall schema.

---

## Directory

| Type | Purpose |
|------|---------|
| [`experiment`](#experiment) | Run N scenarios × M items via MultiRunOrchestrator |
| [`dataset`](#dataset) | Load and filter a JSON benchmark dataset |
| [`generate_dataset`](#generate_dataset) | LLM-generate a benchmark dataset (phase: pre) |
| [`extract_trajectories`](#extract_trajectories) | Build `trajectories.jsonl` from run output dirs |
| [`analysis`](#analysis) | Consolidate run results into a pandas DataFrame |
| [`metric`](#metric) | LLM-as-judge or deepeval scoring on a DataFrame |
| [`annotate_metrics`](#annotate_metrics) | MCE-backed per-trajectory metric scoring (idempotent) |
| [`embed_trajectories`](#embed_trajectories) | Compute OpenAI-compatible embeddings for sessions |
| [`eval_ioc`](#eval_ioc) | IoC cognitive challenge scoring from a trace |
| [`eval_mce_batch`](#eval_mce_batch) | MCE session metrics for all runs in a directory tree → `metrics.json` per run |
| [`normalize_manifold`](#normalize_manifold) | events.jsonl → ontology-annotated kg.json |
| [`neo4j_push`](#neo4j_push) | kg.json → Neo4j MERGE (idempotent) |
| [`plot`](#plot) | Declarative plot-lib (spec YAML) or legacy ResultVisualizer |
| [`plot_trajectory`](#plot_trajectory) | Single trajectory diagram |
| [`plot_trajectory_batch`](#plot_trajectory_batch) | Batch trajectory diagrams |
| [`processor`](#processor) | Wrap any registered `Processor` |

---

## `experiment`

Runs the benchmark loop: N scenarios × M items × R repetitions.
This is the step that actually invokes the MAS.

```yaml
- name: run-baseline
  type: experiment
  depends_on: [load-dataset]      # must depend on a dataset step
  config:
    manifest: "mas.yaml"          # path to the MAS manifest
    scenarios:
      - id: baseline
        overlay: baseline
      - id: full
        overlay: full
    n_runs: 3                     # repetitions per (scenario × item) cell
    timeout_s: 120
    pause_between_runs_s: 2.0
    strategy: coverage            # coverage | depth
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `manifest` | `str` | required | Path to `mas.yaml` |
| `scenarios` | `list` | required | List of `{id, overlay}` dicts |
| `n_runs` | `int` | `1` | Number of repetitions per cell |
| `timeout_s` | `int` | `120` | Per-run timeout in seconds |
| `pause_between_runs_s` | `float` | `1.0` | Sleep between runs |
| `strategy` | `str` | `coverage` | Execution order strategy |

**Upstream deps (from `dataset` step):**

- Receives `data["dataset"]` — a `Dataset` object with `.items`

**Downstream output:**

- `data["runs_dir"]` — path to the output directory
- `data["run_table"]` — list of `{scenario, item_id, run_id, success}` dicts

---

## `dataset`

Loads a JSON benchmark dataset and applies optional item filters.

```yaml
- name: load-dataset
  type: dataset
  config:
    path: "datasets/benchmark.json"    # required — JSON file
    item_ids: [1, 51, 126]            # optional — include only these IDs
    exclude_ids: [99]                  # optional — exclude these IDs
    tags: ["easy"]                     # optional — include only items with tag
    max_items: 20                      # optional — take first N items
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `path` | `str` | required | Path to JSON dataset (`.items` list) |
| `item_ids` | `list[int]` | null | Allowlist of item IDs |
| `exclude_ids` | `list[int]` | null | Blocklist of item IDs |
| `tags` | `list[str]` | null | Include only items with all tags |
| `max_items` | `int` | null | Truncate to first N items |

**Downstream output:**

- `data["dataset"]` — filtered `Dataset` object

---

## `generate_dataset`

LLM-generates a benchmark dataset from agent intent, before runs start.
Should be declared with `phase: pre`.

```yaml
- name: gen-dataset
  type: generate_dataset
  phase: pre
  config:
    intent_source: "agents/assistant.yaml"   # agent manifest for intent
    n_items: 50
    model: "gpt-4o"
    topic_hint: "European city trips, 3-7 days"
    output: "datasets/generated.json"
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `intent_source` | `str` | required | Agent manifest with `intent:` block |
| `n_items` | `int` | required | Target number of dataset items |
| `model` | `str` | `gpt-4o` | LLM model for generation |
| `topic_hint` | `str` | null | Optional topic hint injected into prompt |
| `output` | `str` | required | Path to write the generated JSON |

**Downstream output:**

- `data["dataset_path"]` — path to the generated JSON

---

## `extract_trajectories`

Walks a `runs_dir` and builds a `trajectories.jsonl` file (one entry per run),
resolving each run's trace from the trace-cache.

```yaml
- name: extract
  type: extract_trajectories
  config:
    runs_dir: "../../output/01/runs"
    output: "trajectories.jsonl"     # default: <output.base_dir>/trajectories.jsonl
    overwrite: false
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `runs_dir` | `str` | required | Root directory of all run output dirs |
| `output` | `str` | auto | Output path for `trajectories.jsonl` |
| `overwrite` | `bool` | `false` | Re-build even if output already exists |

**Downstream output:**

- `data["trajectories_path"]` — path to `trajectories.jsonl`
- `data["trajectories"]` — list of trajectory metadata dicts

---

## `analysis`

Reads run output dirs, calls `BenchmarkAnalyzer`, and produces a pandas
DataFrame suitable for `metric` and `plot` steps.

```yaml
- name: analyze
  type: analysis
  depends_on: [run-baseline]
  config:
    include_events: false       # whether to embed events in dataframe rows
    cache: true                 # cache intermediate results
    metrics:                    # pre-built metrics to include
      - success_rate
      - latency_p50
      - latency_p95
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `include_events` | `bool` | `false` | Embed event lists in rows |
| `cache` | `bool` | `true` | Cache intermediate results |
| `metrics` | `list[str]` | `[]` | Built-in derived metrics to compute |

**Downstream output:**

- `data["dataframe"]` — pandas DataFrame

---

## `metric`

Applies a LLM-as-judge or deepeval-style metric to rows of the analysis
DataFrame. Adds new columns to the DataFrame.

```yaml
- name: judge
  type: metric
  depends_on: [analyze]
  config:
    method: llm_judge             # llm_judge | deepeval | custom
    metric_type: correctness      # metric name / type
    column: response              # DataFrame column with text to evaluate
    reference_column: ground_truth
    params:
      model: gpt-4o
      threshold: 0.7
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `method` | `str` | required | Evaluation method |
| `metric_type` | `str` | required | Metric name |
| `column` | `str` | `response` | Column to evaluate |
| `reference_column` | `str` | null | Reference ground-truth column |
| `params` | `dict` | `{}` | Method-specific parameters |

**Downstream output:**

- `data["dataframe"]` — DataFrame with appended metric columns

---

## `annotate_metrics`

MCE-backed per-trajectory scorer. Reads trajectory files generated by
`extract_trajectories`, scores each with any MCE `EvalMetric` subclass,
and appends results to `metrics/<metric_id>.jsonl` (idempotent — skips
already-scored items).

```yaml
- name: score-faithfulness
  type: annotate_metrics
  depends_on: [extract]
  config:
    # Fully-qualified MCE EvalMetric class
    metric_class: "mas.lab.eval.metrics.FaithfulnessMetric"
    metric_kwargs:
      model: "gpt-4o"
      threshold: 0.5
    level: session           # session | turn
    max_items: null          # null = all items
    overwrite: false
    ground_truth_column: "ground_truth"   # column in trajectories.jsonl
    response_agent_id: "response_agent"   # agent whose final message = answer
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `metric_class` | `str` | required | Fully-qualified `EvalMetric` class |
| `metric_kwargs` | `dict` | `{}` | Constructor kwargs for the metric |
| `level` | `str` | `session` | Granularity: `session` or `turn` |
| `max_items` | `int` | null | Cap number of trajectories |
| `overwrite` | `bool` | `false` | Re-score already-scored items |
| `ground_truth_column` | `str` | `ground_truth` | Column with expected answer |
| `response_agent_id` | `str` | `response_agent` | Agent whose last message is the final answer |

**Output files:**

```
<output.base_dir>/
  metrics/
    faithfulness/
      scores.jsonl      # one JSONL record per trajectory
      summary.json      # mean, std, pass_rate, N
```

**Downstream output:**

- `data["metric_path"]` — path to `scores.jsonl`
- `data["summary"]` — summary dict

See [cognitive-mas/docs/ioc-eval.md](../../cognitive-mas/docs/ioc-eval.md) for MCE integration details.

---

## `embed_trajectories`

Computes embeddings for session-level text fields and stores them as JSONL
files — one file per `(level, field)` combination.  Uses any
OpenAI-compatible embedding endpoint (no extra dependencies beyond `openai`).

```yaml
- name: embed-sessions
  type: embed_trajectories
  depends_on: [extract]        # requires trajectories.jsonl from extract_trajectories
  config:
    model: "ode-v2"                     # embedding model name
    api_base: "https://proxy.my-org.com/v1"
    api_key_env: "OPENAI_API_KEY"       # env var name only — not the value
    levels: ["session"]                 # level keys that exist in trajectories.jsonl
    fields: ["input", "output"]         # text fields to embed at each level
    batch_size: 64
    overwrite: false                    # skip run_ids already present in output file
    max_items: null                     # cap (default: all items)
```

**Storage layout:**

```
output/benchmark/
  trajectories.jsonl              ← input (from extract_trajectories)
  embeddings/
    session__input.jsonl          ← one JSONL file per (level, field)
    session__output.jsonl
    agent__<id>__output.jsonl     ← future, when level = "agent:<id>"
```

Each record in an embeddings JSONL file:

```json
{
  "run_id":      "baseline__item42__r1",
  "level":       "session",
  "field":       "input",
  "model":       "ode-v2",
  "dim":         1536,
  "vector":      [...],
  "computed_at": "2026-02-27T14:32:00Z"
}
```

| Config field | Type | Default | Description |
|-------------|------|---------|-------------|
| `model` | `str` | required | Embedding model name |
| `api_base` | `str` | `""` | OpenAI-compatible base URL |
| `api_key_env` | `str` | `OPENAI_API_KEY` | Name of the env var holding the API key |
| `levels` | `list[str]` | `["session"]` | Which trajectory levels to embed |
| `fields` | `list[str]` | `["input", "output"]` | Which text fields to embed at each level |
| `batch_size` | `int` | `64` | Texts per API call |
| `overwrite` | `bool` | `false` | Re-embed already-present `run_id`s |
| `max_items` | `int \| null` | `null` | Cap on number of items — useful for debugging |

**Downstream output:**

- `data["embeddings_dir"]` — path to the `embeddings/` directory
- `files` — list of JSONL files written

**Note:** Downstream semantic grouping analysis (nearest-neighbour search,
cluster consistency, evaluation reuse) is **not** part of this step — it
lives in analysis notebooks or custom pipeline steps built on top of the
embeddings JSONL files.

---

## `eval_ioc`

Scores a single trace against the IoC cognitive challenge battery.
Produces a structured `ioc_scores.json` per run.

```yaml
- name: ioc-baseline-item1
  type: eval_ioc
  depends_on: [normalize-baseline-item1]   # gets trace_log from dep
  config:
    # When depending on normalize_manifold, log_path is auto-resolved
    # Explicit override:
    log_path: "traces/events.jsonl"
    overlay: baseline                       # scenario overlay id
    fixture_path: "datasets/incident.yaml"  # IoC fixture (optional)
    output: "ioc/baseline-item1.json"
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `log_path` | `str` | from dep | Override path to `events.jsonl` |
| `overlay` | `str` | null | Scenario overlay identifier |
| `fixture_path` | `str` | null | Path to IoC fixture YAML |
| `output` | `str` | auto | Output path for `ioc_scores.json` |

**Dep protocol:** receives `data["trace_log"]` from upstream (e.g. `normalize_manifold`)

**Downstream output:**

- `data["ioc_scores"]` — dict of dimension → score
- `data["ioc_scores_path"]` — path to `ioc_scores.json`

See the IoC scoring documentation for details.

---

## `eval_mce_batch`

Runs all MCE LLM-as-judge session metrics on **every run** found under a
directory tree and writes a standalone **`metrics.json`** artefact per run
folder (next to `run_info.json`).

**Design note:** `metrics.json` is a first-class standalone artefact —
it is versioned (`schema_version: "1"`), validated against
`mas-lab/components/bench/src/mas/lab/manifests/schema/artefacts/metrics.schema.json`,
and extensible: the `agents` key is reserved for future per-agent metrics.

```yaml
- name: mce-session-metrics
  type: eval_mce_batch
  config:
    # Required: path to the runs root.  Glob: item*/r*/traces/events.jsonl
    runs_dir: "../../output/01-semantic-grouping/baseline"

    # agent_id whose last execution_end is the final response.
    # Omit to auto-detect from the trace (root execution_start agent_id).
    # response_agent: moderator

    # MCE metrics to compute. Default: all four.
    metrics:
      - goal_success_rate
      - groundedness
      - response_completeness
      - task_delegation

    # Skip runs whose metrics.json already exists (idempotent).
    overwrite: false                   # default: false

    # Validate each metrics.json against the JSON schema before writing.
    validate: true                     # default: true
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `runs_dir` | `str` | required | Root of the run tree (contains `item*/r*/`) |
| `response_agent` | `str` | `null` (auto-detect) | agent_id for the final response; omit to use the root agent from the trace |
| `metrics` | `list[str]` | all four | MCE metric ids to compute |
| `overwrite` | `bool` | `false` | Force re-computation of existing `metrics.json` |
| `validate` | `bool` | `true` | Validate output against JSON schema |

**Available MCE session metrics:**

| metric_id | What it measures |
|-----------|-----------------|
| `goal_success_rate` | Did the agent accomplish the user's goal? |
| `groundedness` | Is the response grounded in the retrieved context? |
| `response_completeness` | Does the response address all aspects of the query? |
| `task_delegation` | Were sub-tasks correctly delegated to specialists? |

**Output artefact** (`metrics.json` per run folder):

```json
{
  "schema_version": "1",
  "item_id": "1",
  "scenario": "baseline",
  "session": {
    "goal_success_rate":     {"value": 0.85, "reasoning": "...", "error": null},
    "groundedness":          {"value": 0.90, "reasoning": "...", "error": null},
    "response_completeness": {"value": 0.75, "reasoning": "...", "error": null},
    "task_delegation":       {"value": 0.95, "reasoning": "...", "error": null}
  },
  "agents": {},
  "computed_at": "2026-02-27T..."
}
```

**Step output data:**

- `data["total"]`    — number of runs discovered
- `data["computed"]` — number of `metrics.json` files written
- `data["skipped"]`  — runs skipped (already scored + `overwrite: false`)
- `data["errors"]`   — runs that failed

**Prerequisites:**

- `OPENAI_API_KEY` + `OPENAI_BASE_URL` must be set (all 4 metrics are LLM-as-judge).

---

## `normalize_manifold`

Normalizes a raw `events.jsonl` trace into:

- `kg.json` — knowledge graph nodes + edges, ready for Neo4j

The ontology is loaded from the configured TTL file(s) — no hardcoded
constants. Validation is built-in (11 checks).

```yaml
- name: normalize-baseline-item1
  type: normalize_manifold
  config:
    log_path: "../../output/01/baseline/item1/r1/traces/events.jsonl"
    run_id: "baseline__item1__r1"           # human-readable identifier
    ontology_path: null                     # null = use default bundled TTL
    session_label: "Baseline run — Item 1"  # optional display label
    output_dir: "kg/baseline/item1"         # relative to output.base_dir
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `log_path` | `str` | required | Path to `events.jsonl` |
| `run_id` | `str` | auto | Identifier for the run |
| `ontology_path` | `str\|list` | bundled TTL | Path(s) to custom TTL ontology files |
| `session_label` | `str` | `run_id` | Display label |
| `output_dir` | `str` | auto | Output directory |

**Output files:**

```
<output_dir>/
  kg.json
  validation_report.json   # 11-check validation results
```

**Downstream output:**

- `data["kg_path"]` — path to `kg.json`
- `data["nodes"]`, `data["edges"]` — in-memory graph
- `data["trace_log"]` — original log path (forwarded for `eval_ioc`)
- `data["run_id"]` — run identifier

---

## `neo4j_push`

Pushes a `kg.json` to Neo4j using MERGE semantics (idempotent).
Resolves `kg_path` via dependency or explicit config.

```yaml
- name: push-baseline-item1
  type: neo4j_push
  depends_on: [normalize-baseline-item1]    # kg_path auto-resolved
  config:
    uri: "bolt://localhost:7687"             # default from NEO4J_URI env
    username: "neo4j"                        # default from NEO4J_USERNAME env
    password_env: "NEO4J_PASSWORD"           # env var name for password
    dry_run: false                           # true = parse but do not write
    clear_run: true                          # DETACH DELETE existing run nodes first
    batch_size: 500
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `kg_path` | `str` | from dep | Override path to `kg.json` |
| `uri` | `str` | `$NEO4J_URI` | Bolt URI |
| `username` | `str` | `$NEO4J_USERNAME` | Neo4j username |
| `password_env` | `str` | `NEO4J_PASSWORD` | Env var for password |
| `dry_run` | `bool` | `false` | Parse only, no writes |
| `clear_run` | `bool` | `false` | Delete existing nodes for `run_id` before push |
| `batch_size` | `int` | `500` | MERGE batch size |

**4-way artifact resolution** — `kg_path` is resolved in order:

1. Explicit `config.kg_path`
2. `data["kg_path"]` from upstream dep
3. `data["artifact"].path` if artifact is a PlotFile / Trajectory
4. `data["artifact"]` if it is a string path

---

## `plot`

Renders a visualisation from a named plot spec (YAML grammar) or via the
legacy `ResultVisualizer`.

```yaml
# ── Declarative spec (recommended) ──────────────────────────────────────
- name: radar-chart
  type: plot
  depends_on: [ioc-baseline, ioc-full]
  config:
    spec: ioc_radar                         # built-in spec name
    data_key: scores                        # key in upstream data dict
    params:
      title: "IoC capability radar"
      normalize: true
    filename: "reports/ioc-radar.html"

# ── Custom inline spec ───────────────────────────────────────────────────
- name: custom-bars
  type: plot
  depends_on: [analyze]
  config:
    spec:
      type: bar_h
      x: mean
      y: capability
      color: scenario
      error: std
    data_key: shapley_values
    filename: "reports/shapley-bars.svg"

# ── Legacy ResultVisualizer ──────────────────────────────────────────────
- name: legacy-summary
  type: plot
  depends_on: [analyze]
  config:
    type: summary_table          # legacy type key
    output: "reports/summary.png"
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `spec` | `str\|dict` | one of spec/type required | Built-in spec name or inline spec dict |
| `type` | `str` | (legacy) | Legacy visualiser type |
| `data_key` | `str` | null | Key in upstream `data` dict to pass as plot data |
| `params` | `dict` | `{}` | Override spec defaults |
| `filename` | `str` | auto | Output file path |

See [pipeline-processors.md](pipeline-processors.md) for the built-in spec library.

---

## `plot_trajectory`

Renders a single trajectory diagram (swimlane / Gantt / Mermaid).

```yaml
- name: vis-baseline-item1
  type: plot_trajectory
  depends_on: [normalize-baseline-item1]
  config:
    log_path: null                    # resolved from dep data["trace_path"]
    format: html                      # html | svg | mermaid
    include_prompts: false
    max_turns: null
    filename: "reports/traj-baseline-item1.html"
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `log_path` | `str` | from dep | Override trace path |
| `format` | `str` | `html` | Output format: `html`, `svg`, `mermaid` |
| `include_prompts` | `bool` | `false` | Embed full prompt text |
| `max_turns` | `int` | null | Truncate at N turns |
| `filename` | `str` | auto | Output file path |

---

## `plot_trajectory_batch`

Renders multiple trajectory diagrams concurrently.

```yaml
- name: all-trajectories
  type: plot_trajectory_batch
  config:
    format: html
    concurrency: 4
    runs:
      - log_path: "output/baseline/item1/r1/traces/events.jsonl"
        filename: "reports/baseline-item1.html"
      - log_path: "output/baseline/item51/r1/traces/events.jsonl"
        filename: "reports/baseline-item51.html"
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `runs` | `list` | required | List of `{log_path, filename}` dicts |
| `format` | `str` | `html` | Output format for all runs |
| `concurrency` | `int` | `2` | Number of concurrent renders |

---

## `processor`

Wraps any registered `Processor` as a pipeline step. The processor name must
exist in the processor registry (see [pipeline-processors.md](pipeline-processors.md)).

```yaml
- name: multilevel-vis-item1
  type: processor
  processor: multilevel-trajectory-plotter    # registered processor name
  depends_on: [normalize-item1]
  config:
    # These become processor kwargs
    fmt: html
    title: "Baseline — Item 1"
    output: "reports/multilevel-item1.html"
    # Artifact source: resolved from dep data["artifact"] or data["kg_path"] etc.
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `processor` | `str` | required | Registered processor name |
| `input` | `str` | auto | Key in upstream `data` dict containing input artifact |
| `output` | `str` | auto | Output path for PlotFile / Artifact |
| `…kwargs` | any | varies | Forwarded as processor constructor / call kwargs |

**Artifact resolution order for `input`:**

1. `data["artifact"]`
2. `data["trajectory"]`
3. `data["kg_path"]`
4. `data["trace_path"]`

---

## Related

- [benchmark.md](benchmark.md) — benchmark run guide (entry point)
- [pipeline.md](pipeline.md) — YAML schemas, quickstart, architecture
- [pipeline-processors.md](pipeline-processors.md) — processor registry + plot library
- [cognitive-mas/docs/ioc-eval.md](../../cognitive-mas/docs/ioc-eval.md) — IoC scoring, MCE, annotate_metrics

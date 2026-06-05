# MAS Lab — Experiment & Pipeline System

**Load this skill when:** designing a new experiment, writing post-processing
steps, building evaluation figures, debugging pipeline failures, allocating
shared resources (KG, embeddings, vector indexes), or connecting multi-level
pipelines.

---

## 1. Experiment structure

An experiment is a YAML file (typically `labs/<lab>.lab/<exp>/experiment.yaml`).
It has three sections that drive the whole system:

```yaml
experiment:
  name: my-experiment          # unique ID used for output_dir, caching keys
  output_dir: ~/.mas-lab/my-experiment

  mas:
    manifest: ../../library-samples/apps/trip-planner/mas.yaml
    configs_dir: overlays/

  benchmark:
    scenarios: [vector-baseline, vector-multistep, vector-bigk]
    dataset: ./datasets/my-dataset.yaml
    n_runs: 3
    parallel_scenarios: 3
    strategy: coverage         # coverage | grid | random
    timeout: 180
    emulation:
      infra: { llm: live, tools: live }
      runtime: { cache: content-addressed }

  pipeline_bind: experiment/post   # which hook to attach the pipeline to
  pipeline:
    - name: extract-trace-stats
      type: extract_trace_stats
      config:
        output: "{output_dir}/results/trace_stats.csv"
    - ...
```

---

## 2. The four execution levels

The system has **four nested levels** — each level runs its own optional
pipeline before/after its own loop body:

```
experiment
  └─ scenario  (e.g. vector-baseline)
       └─ test  (e.g. item k2_q01)
            └─ run  (e.g. r1, r2, r3)
```

A pipeline step is **bound to a level + phase** via `pipeline_bind`:

| Bind string        | When it runs                              |
|--------------------|-------------------------------------------|
| `experiment/pre`   | Once, before any scenario starts          |
| `experiment/post`  | Once, after ALL scenarios/runs complete   |
| `scenario/pre`     | Before each scenario's items start        |
| `scenario/post`    | After all runs for a scenario complete    |
| `test/pre`         | Before the n_runs loop for one item       |
| `test/post`        | After all runs for one item complete      |
| `run/post`         | After every single agent execution        |

**Almost all post-processing lives at `experiment/post`** (the default).
Use `scenario/post` to build per-scenario aggregates that feed later
`experiment/post` steps.  `run/post` is for real-time streaming steps (e.g.
live export to ClickHouse).

---

## 3. The pipeline DAG

Steps are a DAG; declare dependencies with `depends_on`.  The executor
topologically sorts them into **layers** and runs each layer in parallel:

```yaml
pipeline:
  - name: normalize
    type: extract_trace_stats

  - name: eval
    type: lib.steps.eval_fact_recall:EvalFactRecallStep
    depends_on: [normalize]

  - name: fig-evidence
    type: lib.steps.figure_smoke_evidence:FigureSmokeEvidenceStep
    depends_on: [eval]

  - name: fig-summary
    type: plotnine
    depends_on: [eval]
    # runs in parallel with fig-evidence
```

---

## 4. Step types — built-in vs custom

### Built-in steps
Reference by short name:
```yaml
type: extract_trace_stats
type: plotnine
type: compute_ci
type: eval_trip_planner_gt
type: collect_metrics
```
Run `mas-lab benchmark step-info <type>` to list parameters.

### Lab-local custom steps
Two patterns — both resolve relative to the **experiment YAML's parent dir**:

**A) dotted module path** (preferred — needs `lab.yaml` `libraries:` entry):
```yaml
type: lib.steps.my_step:MyStepClass
```
The lab's `lib/` must be on `sys.path` via `lab.yaml`:
```yaml
lab:
  libraries: [lib/]
  plugins: [steps]     # imports lib/steps/__init__.py on startup
```
`lib/steps/__init__.py` must import each module:
```python
from . import my_step  # noqa: F401
```

**B) file path** (quick one-off, no `__init__` wiring needed):
```yaml
type: ./steps/my_step.py:MyStepClass
```

### Writing a step
```python
from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput, register_step_type
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from mas.lab.benchmark.pipeline.executor import ExecutionContext

class MyStep(PipelineStep):
    type = "my_step"

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        cfg = self.config
        output_dir = ctx.output_dir
        # read a dependency's in-memory output:
        dep_data = ctx.get_dependency_output("upstream-step-name")
        df = dep_data["df"]   # whatever the upstream put in StepOutput.data

        # resolve {output_dir} placeholders in config strings:
        out_path = ctx.output_dir / "results" / "my_output.csv"

        # ... do work ...

        return StepOutput(
            data={"df": result_df},           # in-memory, passed to dependents
            files=[out_path],                  # on-disk, listed in pipeline report
            metadata={"rows": len(result_df)}, # surfaced in pipeline summary
        )

register_step_type("my_step", MyStep)
```

Key rules:
- `execute` is **async** — use `await` for IO-bound work, but sync pandas/matplotlib is fine
- `StepOutput.data` is the **stream** between steps (in-memory, not persisted by default)
- `StepOutput.files` is the **artifact list** (on-disk, shown in pipeline output)
- raise any Python exception to **fail** the step and skip dependents
- add `warnings` list to surface non-fatal issues without failing
- set `persistent = True` on the class to cache `data` to disk between runs

---

## 5. Resource allocation and sharing — Scope + Artifact

Use `Artifact` + `Scope` to declare file outputs without hardcoding paths.
The system resolves the actual path from the current execution context:

```python
from mas.lab.benchmark.pipeline.resources import Artifact, Scope

class MyStep(PipelineStep):
    @property
    def output_artifacts(self):
        return [("csv_path", Artifact(name="fact_recall_runs", format="csv"))]
        # resolves to ctx.output_dir/fact_recall_runs.csv at EXPERIMENT scope
```

| `Scope`    | Resolved base path                                   |
|------------|------------------------------------------------------|
| `SHARED`   | `$MAS_DATA/<lab>/shared/`  (cross-experiment cache)  |
| `EXPERIMENT` | `<output_dir>/`                                    |
| `SCENARIO` | `<output_dir>/<scenario>/`                           |
| `TEST`     | `<output_dir>/<scenario>/<item>/`                    |
| `RUN`      | `<output_dir>/<scenario>/<item>/<run>/`              |

Use `Scope.SHARED` for:
- Pre-built vector indexes (ingested once, used by all scenario runs)
- Embedded corpora, KG snapshots
- Any resource whose build time would be unacceptable per-run

Declare shared resources in `experiment.yaml` (under `resources:`) and
reference them in step config with `@resource:<name>`.

---

## 6. Caching

The benchmark has **two independent caches**:

### Agent-run cache (`cache: content-addressed`)
Cache key = SHA256 of (manifest + overlay + item prompt + n_seeded_facts + …).
A cached run is replayed as `⏩  (cached:abc123, skipping)` in the CLI output.
The trace file (events.jsonl) is preserved and reused by pipeline steps.
Use `--force` to bypass and re-run everything.

### Pipeline step cache
Each step is re-run if and only if:
1. Its config changed, OR
2. Any of its dependencies was re-run, OR
3. `--force` was passed.

Steps that declare `output_artifacts` can be **restored from disk** without
re-executing when their outputs already exist.

---

## 7. Reading trace events in a step

The native trace file at `{trace_cache}/<hash>/traces/events.jsonl` contains
one JSON object per line.  Key event kinds and their attributes:

| `kind`              | Attributes                                      | What it signals                    |
|---------------------|-------------------------------------------------|------------------------------------|
| `execution_start`   | `agent_id`, `session_id`                        | Agent turn begins                  |
| `llm_call_start`    | `agent_id`, `model`                             | LLM about to be called             |
| `llm_call_end`      | `agent_id`, `content`, `tool_calls`, `usage`    | LLM response received              |
| `tool_call_start`   | `agent_id`, `tool_name`, `arguments`            | Tool being invoked                 |
| `tool_call_end`     | `agent_id`, `tool_name`, `result`               | Tool result returned               |
| `context_part_contributed` | `plugin`, `segment_id`, `scope`          | A plugin injected context          |
| `context_assembled` | `agent_id`, `n_parts`, `total_tokens`           | Final prompt assembled             |
| `governance_checked`| `policy`, `action`, `reason`                    | Policy engine decision             |
| `sys_stats`         | `cpu_pct`, `rss_mb`, `elapsed_s`                | Resource snapshot                  |
| `user_output`       | `agent_id`, `content`                           | Final answer to user               |
| `execution_end`     | `agent_id`, `status`                            | Agent turn complete                |

Accessing `memory_search` results (vector memory tool):
```python
for line in open(trace_path):
    ev = json.loads(line)
    if ev.get("kind") == "tool_call_end" and ev.get("tool_name") == "memory_search":
        result = ev["result"]["result"]["result"]  # {'results': [{'key': 'f004', ...}]}
        keys = [r["key"] for r in result.get("results", [])]
```

---

## 8. `{output_dir}` template variable

All string values in `config:` blocks support `{output_dir}` substitution.
It resolves to the experiment's output directory (set by `output_dir` in the
experiment YAML or defaulting to `~/.mas-lab/<name>`).

**Correct pattern:**
```yaml
config:
  runs_csv:  "{output_dir}/results/fact_recall_runs.csv"
  output:    "{output_dir}/results/fig_evidence.png"
```
Never hardcode absolute paths — they break when the experiment is moved or
run with a different `--output-dir`.

---

## 9. End-to-end checklist for a new experiment

```
labs/<lab>.lab/
  lab.yaml                ← declares name, libraries: [lib/], plugins: [steps]
  <exp>/
    experiment.yaml       ← benchmark + pipeline definition
    overlays/             ← one YAML per scenario
    datasets/             ← YAML dataset files
    lib/
      steps/
        __init__.py       ← imports each custom step module
        eval_xxx.py       ← PipelineStep subclass + register_step_type(...)
        figure_xxx.py     ← plotting step
```

1. Design overlays first (`mas-lab overlay validate` to catch CardinalityViolation)
2. Write dataset YAML with `expected_facts` for ground-truth eval
3. Smoke test: `n_runs=1`, 4–6 items, `--force`
4. Check `results.csv` — all `status=ok`?  If not, inspect `error` column
5. Add post-processing pipeline steps (`depends_on` to chain them)
6. Iterate on figures; pipeline steps re-run in < 1 s from cache
7. Scale up: increase `n_runs`, full dataset, bump `parallel_scenarios`

---

## 10. Common errors and fixes

| Error | Cause | Fix |
|-------|-------|-----|
| `Unknown step type: 'my_step'` | Module not imported at startup | Add `from . import my_step` to `lib/steps/__init__.py` |
| `CardinalityViolation: contract 'dp'` | Overlay re-declares `design_pattern` already in `mas.yaml` | Remove `design_pattern:` block from overlay |
| `'MasRuntime' object has no attribute 'run_once'` | API renamed | Change all `rt.run_once(...)` → `rt.run(...)` in `cli_benchmark.py` |
| `cannot access local variable 'hook_data'` | Plugin class attribute lost in malformed docstring | Move `_mapping_lock = threading.Lock()` outside the `"""..."""` string |
| `name '_compute_metrics' is not defined` | Missing `def` line in step module | Add the function definition before the class |
| `{output_dir}` not substituted | Config key not a string | Wrap the value in quotes in YAML |

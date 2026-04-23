# Processors & Plot Library — Reference

> Processors: stateless artifact transformers.
> Plot library: declarative visualisation specs.
> See [pipeline.md](pipeline.md) for the overall pipeline schema.

---

## Processors

A `Processor` takes one artifact in and produces another. They are
registered by name and usable:

- **In a pipeline** via `type: processor` steps (see [pipeline-steps.md](pipeline-steps.md))
- **From the CLI** via `mas-lab run processor <name>`
- **In Python** by importing directly

### Built-in processor directory

| Name | Input → Output | Notes |
|------|---------------|-------|
| [`trajectory_loader`](#trajectory_loader) | `path`/`run_id` → `trajectory` | Load raw JSONL trace |
| [`trajectory_annotator`](#trajectory_annotator) | `trajectory` → `annotated_trajectory` | Attach highlights and notes |
| [`trajectory_plotter`](#trajectory_plotter) | `trajectory` → `plot_file` | HTML/SVG/Mermaid via Playwright |
| [`trajectory_plotter_native`](#trajectory_plotter_native) | `trajectory` → `plot_file` | Pure Python SVG, no Playwright |
| [`multilevel-trajectory-plotter`](#multilevel-trajectory-plotter) | `trajectory` → `plot_file` | 4-lane swimlane (Session/MAS/Agent/Call) |
| [`communication-flow-plotter`](#communication-flow-plotter) | `trajectory` → `plot_file` | Agent-to-agent routing graph |

Built-in **plot specs** (`type: plot` step): [pipeline-steps.md § plot](#plot).
IoC-specific specs (`ioc_radar`, `shapley_bars`, `ablation_heatmap`, `trajectory_gantt`):
[cognitive-mas/docs/ioc-plots.md](../../cognitive-mas/docs/ioc-plots.md).

---

### How registration works

```python
from mas.lab.processor import register, Processor
from mas.lab.artifacts import Trajectory, PlotFile

@register("my-custom-plotter")
class MyCustomPlotter(Processor):
    input_kind = "trajectory"
    output_kind = "plot_file"

    def __init__(self, fmt: str = "html", title: str = ""):
        self.fmt = fmt
        self.title = title

    def process(self, artifact: Trajectory) -> PlotFile:
        ...
        return PlotFile(path=output_path, format=self.fmt)
```

Place custom processors in any package importable at runtime. The registry is
populated at import time via the `@register` decorator.

---

### Processor registry

#### `trajectory_loader`

Loads a raw MAS execution trace into a `Trajectory` artifact.

| kind | value |
|------|-------|
| input | `path` (string) |
| output | `trajectory` |

```yaml
- name: load
  type: processor
  processor: trajectory_loader
  config:
    path: "traces/events.jsonl"     # explicit path
    # OR:
    run_id: "baseline__item1__r1"   # resolved from trace-cache
```

| Param | Type | Description |
|-------|------|-------------|
| `path` | `str` | Direct path to `events.jsonl` |
| `run_id` | `str` | Run identifier — resolved from `~/.mas-data/trace-cache/` |

---

#### `trajectory_annotator`

Attaches analyst highlights and notes to a `Trajectory`.

| kind | value |
|------|-------|
| input | `trajectory` |
| output | `annotated_trajectory` |

```yaml
- name: annotate
  type: processor
  processor: trajectory_annotator
  depends_on: [load]
  config:
    annotations:
      - event_id: "evt_007"
        highlight: warning
        note: "Agent skipped tool verification step"
      - event_id: "evt_023"
        highlight: success
        note: "Correct delegation to search agent"
```

| Param | Type | Description |
|-------|------|-------------|
| `annotations` | `list` | List of `{event_id, highlight, note}` dicts |

Highlight values: `info`, `warning`, `error`, `success`

---

#### `trajectory_plotter`

Renders an HTML / SVG / Mermaid trajectory diagram using **Playwright**.
Requires chromium to be installed (`playwright install chromium`).

| kind | value |
|------|-------|
| input | `trajectory` or `annotated_trajectory` |
| output | `plot_file` |

```yaml
- name: render
  type: processor
  processor: trajectory_plotter
  depends_on: [load]
  config:
    fmt: html               # html | svg | mermaid
    include_prompts: false
    max_turns: null
    output: "reports/traj.html"
```

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `fmt` | `str` | `html` | Output format |
| `include_prompts` | `bool` | `false` | Embed full prompt text |
| `max_turns` | `int` | null | Truncate at N turns |
| `output` | `str` | auto | Output file path |

---

#### `trajectory_plotter_native`

Pure Python SVG renderer — no Playwright dependency.
Produces simpler diagrams but works in environments without a browser.

| kind | value |
|------|-------|
| input | `trajectory` or `annotated_trajectory` |
| output | `plot_file` |

```yaml
- name: render-native
  type: processor
  processor: trajectory_plotter_native
  depends_on: [load]
  config:
    output: "reports/traj.svg"
    title: "Agent execution trace"
```

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `output` | `str` | auto | Output file path |
| `title` | `str` | `""` | Diagram title |

---

#### `multilevel-trajectory-plotter`

Renders a **4-lane swimlane diagram** showing the full MAS execution:

```
Session  │ ──────────── session span ────────────────
MAS      │    ── mas span ──    ── mas span ──
Agent    │ orchestrator │ search │ response
Call     │         [llm] [tool]        [llm]
```

| kind | value |
|------|-------|
| input | `trajectory` or `annotated_trajectory` (or `kg.json` path) |
| output | `plot_file` (HTML) |

```yaml
- name: multilevel-item1
  type: processor
  processor: multilevel-trajectory-plotter
  depends_on: [normalize-item1]
  config:
    fmt: html
    title: "Trip Planner — Baseline item 1"
    output: "reports/multilevel-item1.html"
    show_prompts: false
    color_by: role             # role | agent | status
    lane_spacing_px: 80
```

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `fmt` | `str` | `html` | Output format (currently only `html`) |
| `title` | `str` | `""` | Diagram title |
| `output` | `str` | auto | Output file path |
| `show_prompts` | `bool` | `false` | Hover tooltips with full prompts |
| `color_by` | `str` | `role` | Colour scheme: `role`, `agent`, `status` |
| `lane_spacing_px` | `int` | `80` | Vertical spacing between agent lanes |

When used after a `normalize_manifold` step, it auto-resolves the trace
from `data["kg_path"]`.

---

#### `communication-flow-plotter`

Renders an **agent-to-agent routing graph**: nodes are agents,
edges are message delegations labelled with intent.

| kind | value |
|------|-------|
| input | `trajectory` (or `kg.json` path) |
| output | `plot_file` (HTML / SVG) |

```yaml
- name: flow-item1
  type: processor
  processor: communication-flow-plotter
  depends_on: [normalize-item1]
  config:
    fmt: html
    output: "reports/flow-item1.html"
    layout: force              # force | hierarchical | circular
    edge_labels: true
    include_self_loops: false
```

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `fmt` | `str` | `html` | Output format |
| `output` | `str` | auto | Output file path |
| `layout` | `str` | `force` | Graph layout algorithm |
| `edge_labels` | `bool` | `true` | Show intent labels on edges |
| `include_self_loops` | `bool` | `false` | Show agent-to-self messages |

---

### Python API

```python
from mas.lab.processor import get_processor
from mas.lab.artifacts import Trajectory

# Instantiate by name
proc = get_processor("multilevel-trajectory-plotter", fmt="html", title="My trace")

t = Trajectory(path=Path("events.jsonl"))
t.load()

plot = proc.process(t)       # returns PlotFile
print(plot.path)
```

---

## Plot Library

The plot library provides declarative, grammar-of-graphics specs for benchmark
visualisations. Specs are YAML files in
`mas-lab/bench/src/mas/lab/benchmark/pipelines/steps/plot_library/`.

A spec defines:

- `type` — chart type (`radar`, `bar_h`, `heatmap`, `gantt`)
- `data` — expected data structure (validated at runtime)
- `defaults` — default visual parameters (overridable via `params:`)

### Using a built-in spec

```yaml
- name: ioc-radar
  type: plot
  depends_on: [ioc-baseline, ioc-full]
  config:
    spec: ioc_radar          # built-in spec name
    data_key: scores
    params:
      title: "My experiment — capability spider"
      normalize: true
```

### Inline custom spec

```yaml
- name: custom-plot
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
    params:
      title: "Marginal capability contribution"
    filename: "reports/custom.svg"
```

---

> Built-in specs for IoC / cognitive experiments — `ioc_radar`, `shapley_bars`,
> `ablation_heatmap`, `trajectory_gantt` — are documented in
> [`cognitive-mas/docs/ioc-plots.md`](../../cognitive-mas/docs/ioc-plots.md).

---

### Adding a custom plot spec

1. Create a YAML file in `plot_library/` (or any directory on the spec path):

```yaml
# plot_library/my_custom_chart.yaml
name: my_custom_chart
type: scatter
x: latency_ms
y: score
color: scenario
size: n_turns
defaults:
  title: "Score vs latency"
  format: html
  width: 800
  height: 500
```

1. Reference it by name in the pipeline:

```yaml
config:
  spec: my_custom_chart
  data_key: results
```

The plot-lib resolves spec names from:

1. Built-in `plot_library/` directory
2. `spec_path` config option (list of additional directories)
3. Inline dict in the step config

---

## Related

- [benchmark.md](benchmark.md) — benchmark run guide (entry point)
- [pipeline.md](pipeline.md) — pipeline YAML schemas, quickstart
- [pipeline-steps.md](pipeline-steps.md) — step type reference
- [cognitive-mas/docs/ioc-eval.md](../../cognitive-mas/docs/ioc-eval.md) — IoC scoring, MCE, eval-output

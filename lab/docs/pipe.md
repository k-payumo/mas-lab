# `mas-lab pipe` — GStreamer-style processor pipeline

> **Related docs**: [pipeline.md](pipeline.md) (benchmark DAG pipeline) ·
> [pipeline-processors.md](pipeline-processors.md) (processor reference) ·
> [tutorials/03-pipe-plots.md](tutorials/03-pipe-plots.md) (hands-on tutorial)

---

## What it is

`mas-lab pipe` is a lightweight **command-line data pipeline** inspired by
GStreamer's element-chain syntax.  It chains registered
[`Processor`](pipeline-processors.md) instances in a single command, connecting
each element's output artifact directly to the next element's input.

```
trajectory-loader path=events.jsonl  !  multilevel-trajectory-plotter fmt=html output=out.html
        ↓                                          ↓
   Trajectory artifact            ──────▶   PlotFile artifact
```

It is **different from** the [benchmark pipeline](pipeline.md) (a large YAML DAG
that orchestrates multi-step post-processing after a full benchmark run).  Use
`mas-lab pipe` for:

- Quick one-shot visualisation from the CLI
- Exploration and debugging of individual processor parameters
- Composing processors into small reusable `.pipeline.yaml` files
- Programmatic use in Python scripts

---

## Quick start

```bash
# List available pipeline elements
mas-lab pipe list

# Inspect a single element's parameters in detail
mas-lab pipe schema --element multilevel-trajectory-plotter

# Dry-run: see the execution plan without doing anything
mas-lab pipe run trajectory-loader path=runs/.../events.jsonl \
    ! multilevel-trajectory-plotter fmt=html --dry-run

# Actually run
mas-lab pipe run trajectory-loader path=runs/.../events.jsonl \
    ! multilevel-trajectory-plotter fmt=html output=out.html -v
```

---

## GStreamer syntax

The inline syntax separates elements with `!` (a bare shell token on its own):

```
element1 key=val key2=val2 ! element2 key=val ! element3
```

Rules:

| Rule | Example |
|------|---------|
| Element name first | `trajectory-loader` |
| Parameters as `key=value` | `path=/tmp/events.jsonl` |
| `!` must be a separate token | `element1 ! element2` — not `element1!element2` |
| No leading or trailing `!` | ✗ `! element` or `element !` |
| Integers coerced automatically | `width=80` → `int(80)` |
| Floats coerced | `threshold=0.85` → `float(0.85)` |
| Booleans coerced | `verbose=true` / `verbose=false` |
| Strings kept as-is | `fmt=html` → `"html"` |

> **zsh interactive shell note**: `!` triggers history expansion in interactive
> zsh.  Quote it with `'!'` or add `setopt NO_BANG_HIST` to your `.zshrc`.
> In scripts (non-interactive shells) it works as-is.

---

## YAML pipeline files

Save a pipeline to a `.pipeline.yaml` file for reproducibility and sharing:

```yaml
# my-trajectory-plot.pipeline.yaml
version: "1"
name: trajectory-visualisation
description: Load a trace and render a multilevel plot

steps:
  - element: trajectory-loader
    params:
      path: runs/baseline/20260224-140201/events.jsonl

  - element: multilevel-trajectory-plotter
    params:
      fmt: html
      title: "Baseline — run 1"
      width_mode: log
      output: reports/multilevel.html
```

Run it:

```bash
mas-lab pipe run --file my-trajectory-plot.pipeline.yaml
mas-lab pipe run --file my-trajectory-plot.pipeline.yaml --dry-run
```

Validate without running:

```bash
mas-lab pipe validate --file my-trajectory-plot.pipeline.yaml --strict
```

---

## CLI reference

### `mas-lab pipe run`

Execute a pipeline inline or from a file.

```
mas-lab pipe run [OPTIONS] [PIPELINE_TOKENS]...
```

| Option | Default | Description |
|--------|---------|-------------|
| `--file FILE` | — | Load pipeline from a YAML file |
| `--dry-run` | off | Print execution plan without running |
| `--strict` | off | Abort on artifact type mismatches |
| `--verbose, -v` | off | Print per-step progress to stderr |
| `--import MODULE` | — | Import a module to register additional processors |

### `mas-lab pipe list`

Show all registered elements with their input/output kinds and parameters.

```bash
mas-lab pipe list
mas-lab pipe list --import my_project.processors   # load extra processors
```

Output columns: `ELEMENT`, `PRI` (sort priority), `INPUT`, `OUTPUT`,
`DESCRIPTION`.  Parameters appear on the next line; `*` marks required ones.

### `mas-lab pipe schema`

Export the element registry as a JSON/YAML schema suitable for GUI node editors.

```bash
mas-lab pipe schema                              # all elements → stdout
mas-lab pipe schema --element trajectory-loader # one element
mas-lab pipe schema --output registry.json       # write to file
mas-lab pipe schema --format yaml                # YAML output
```

Schema structure:

```json
{
  "version": "1",
  "elements": [
    {
      "id": "trajectory-loader",
      "description": "Load a trajectory from an events.jsonl path or run-id",
      "priority": 0,
      "inputs":  [],
      "outputs": [{ "name": "output", "type": "trajectory" }],
      "params":  [
        { "name": "path",   "type": "str", "required": false, "description": "..." },
        { "name": "run_id", "type": "str", "required": false, "description": "..." }
      ]
    }
  ]
}
```

### `mas-lab pipe validate`

Validate a pipeline (syntax + element existence + optional type-check) without
running it.  Exit code 0 = valid, 1 = issues found.

```bash
mas-lab pipe validate trajectory-loader path=x ! multilevel-trajectory-plotter
mas-lab pipe validate --file pipeline.yaml --strict
```

---

## Built-in elements

Three processors ship with `mas-lab`:

### `trajectory-loader` (source)

| | |
|-|-|
| Input | *(none — source element)* |
| Output | `trajectory` |
| Priority | 0 |

Loads a MAS execution trace (raw `events.jsonl`) into a
[`Trajectory`](../src/mas/lab/artifacts.py) artifact.  Use as the first element
in any pipeline that feeds into a plot processor.

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `path` | str | no* | — | Path to `events.jsonl` file |
| `run_id` | str | no* | — | Benchmark run-id string |

\* At least one of `path` or `run_id` must be supplied.

```bash
mas-lab pipe run trajectory-loader path=runs/.../events.jsonl ! …
mas-lab pipe run trajectory-loader run_id=20260224-140201-baseline-e60feafd ! …
```

---

### `multilevel-trajectory-plotter`

| | |
|-|-|
| Input | `trajectory` |
| Output | `plot_file` |
| Priority | 1 |

Renders a **4-lane swimlane diagram** (Session → MAS → Agent → LLM Call) as an
interactive HTML page (D3.js) or a static SVG.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `fmt` | str | `"html"` | `"html"` or `"svg"` |
| `title` | str | `"MAS Multilevel Trajectory"` | Diagram title |
| `width_mode` | str | `"log"` | Column widths: `"fixed"` / `"proportional"` / `"log"` |
| `show_user_actors` | bool | `true` | Show person-icon user nodes |
| `output` | str | — | Write rendered content to this file path |

```bash
mas-lab pipe run trajectory-loader path=events.jsonl \
    ! multilevel-trajectory-plotter fmt=html output=out.html

mas-lab pipe run trajectory-loader path=events.jsonl \
    ! multilevel-trajectory-plotter fmt=svg title="Run 3 - Baseline" output=out.svg
```

---

### `communication-flow-plotter`

| | |
|-|-|
| Input | `trajectory` |
| Output | `plot_file` |
| Priority | 2 |

Renders an **agent-to-agent communication graph** (force-directed D3 HTML or
Mermaid flowchart) showing delegation counts and average latencies per edge.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `fmt` | str | `"html"` | `"html"` or `"mermaid"` |
| `title` | str | `"MAS Agent Communication Flow"` | Diagram title |
| `output` | str | — | Write rendered content to this file path |

```bash
mas-lab pipe run trajectory-loader path=events.jsonl \
    ! communication-flow-plotter fmt=html output=flow.html

# Mermaid text output to stdout
mas-lab pipe run trajectory-loader path=events.jsonl \
    ! communication-flow-plotter fmt=mermaid
```

---

## Writing a custom processor

Any Python class that:
1. Inherits from `mas.lab.processor.Processor`
2. Is decorated with `@register`
3. Is imported before the pipe runs

…will appear in `mas-lab pipe list` and be usable in pipelines.

```python
# my_project/processors.py
from mas.lab.processor import Processor, ParamDef, register
from mas.lab.artifacts import Trajectory, PlotFile
from pathlib import Path

@register
class SessionSummaryPrinter(Processor):
    """Print a one-line summary of a trajectory to stdout."""

    name        = "session-summary"
    input_kind  = "trajectory"
    output_kind = "trajectory"          # pass-through: returns same artifact
    description = "Print session stats to stdout"
    priority    = 5

    params = [
        ParamDef("show_agents", "bool", default=True,
                 description="List agent names in the summary"),
    ]

    def process(self, artifact: Trajectory, **kwargs) -> Trajectory:
        show_agents = kwargs.get("show_agents", True)
        events      = artifact.events
        agents      = {e["agent_id"] for e in events if "agent_id" in e}
        print(f"[summary] {len(events)} events  | agents: {sorted(agents) if show_agents else len(agents)}")
        return artifact   # pass through for the next step
```

Load with `--import`:

```bash
mas-lab pipe run trajectory-loader path=events.jsonl \
    ! session-summary show_agents=true \
    ! multilevel-trajectory-plotter fmt=html output=out.html \
    --import my_project.processors
```

Or register automatically by adding the import to your project's `__init__.py`.

---

## Python API

The pipeline engine is fully accessible from Python:

```python
from mas.lab.pipe import Pipeline

# Build from GStreamer string
pipeline = Pipeline.from_gst_str(
    "trajectory-loader path=events.jsonl"
    " ! multilevel-trajectory-plotter fmt=html output=out.html"
)

# Validate before running
issues = pipeline.validate(strict=True)
if issues:
    for issue in issues:
        print(f"  ✗ {issue}")
else:
    pipeline.run(verbose=True)

# Save as YAML
pipeline.to_yaml("/tmp/my-pipeline.yaml")

# Load from YAML
pipeline2 = Pipeline.from_yaml("/tmp/my-pipeline.yaml")

# Export as node-graph (for GUI consumers)
graph = pipeline.to_graph_dict()
# → {"version": "1", "nodes": [...], "edges": [...]}
```

### `build_schema()` — GUI registry

```python
from mas.lab.pipe import build_schema

schema = build_schema()                        # full registry
schema = build_schema("multilevel-trajectory-plotter")  # one element
```

The returned dict is ready for consumption by any node-graph editor that can
parse a JSON element palette + parameter definitions.  The `nodes` / `edges`
structure of `to_graph_dict()` maps directly to the `ReactFlowJsonObject`
convention (individual node `position` fields are UI-specific and not stored;
a visual editor would compute them on load).

---

## See also

- [tutorials/03-pipe-plots.md](tutorials/03-pipe-plots.md) — step-by-step: plot your first trajectory
- [pipeline.md](pipeline.md) — full benchmark post-processing pipeline (YAML DAG)
- [pipeline-processors.md](pipeline-processors.md) — processor contract reference

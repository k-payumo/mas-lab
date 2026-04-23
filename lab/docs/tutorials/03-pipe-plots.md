# 03 — Visualising Traces with `mas-lab pipe`

Plot a MAS execution trace as an interactive HTML diagram in one command,
then learn how to chain processors into reusable YAML pipelines.

> **Prerequisites:**
>
> - `mas-lab` installed (editable): `uv pip install -e mas-lab` from the workspace root
> - At least one `events.jsonl` trace from a benchmark or `mas-lab check-run`
>   (if you don't have one yet, see [01 — First benchmark run](01-first-benchmark.md))

---

## What you will learn

- The `mas-lab pipe run` GStreamer-like syntax
- The three built-in plot elements: `trajectory-loader`, `multilevel-trajectory-plotter`, `communication-flow-plotter`
- How to chain elements with `!`
- How to save and reuse a pipeline as a YAML file
- How to write a custom pass-through processor

---

## 1. Find your trace

After any benchmark run (or a `mas-lab check-run`), there is an
`events.jsonl` file under the run directory.  The exact path depends on the
experiment:

```
~/mas-data/<experiment>/runs/<scenario>__<item>__<r>/traces/events.jsonl
```

For the commands below, substitute your actual path.  For example:

```bash
TRACE=~/mas-data/trip-planner/runs/baseline__item001__r1/traces/events.jsonl
```

Check it is not empty:

```bash
wc -l "$TRACE"          # should be > 0
head -n 1 "$TRACE"      # should print a JSON event line
```

---

## 2. List available elements

```bash
mas-lab pipe list
```

Output:

```
ELEMENT                        PRI  INPUT         OUTPUT        DESCRIPTION
─────────────────────────────────────────────────────────────────────────────────────
trajectory-loader                0  —             trajectory    Load a trajectory from an events.jsonl path or run-id
  params: path=?, run_id=?
multilevel-trajectory-plotter    1  trajectory    plot_file     Renders a multilevel MAS trajectory diagram (HTML or SVG)
communication-flow-plotter       2  trajectory    plot_file     Renders an agent-to-agent communication flow diagram

3 element(s).  Params marked * are required.
```

Three elements, read top-to-bottom: **source → transform → sink**.

---

## 3. First plot: multilevel swimlane

The multilevel trajectory plot shows four lanes — Session, MAS, Agent, LLM
Call — as an interactive time-resolved swimlane.

```bash
mas-lab pipe run \
    trajectory-loader path="$TRACE" \
    '!' multilevel-trajectory-plotter fmt=html output=/tmp/multilevel.html

open /tmp/multilevel.html      # macOS
xdg-open /tmp/multilevel.html  # Linux
```

> **zsh note:** Quote `'!'` in interactive shells to suppress history expansion,
> or set `setopt NO_BANG_HIST` once.  In scripts (non-interactive), use `!` bare.

What you get:

```
[0] trajectory-loader    — → trajectory
     Load a trajectory from an events.jsonl path or run-id
     params: path='/path/to/events.jsonl'

[1] multilevel-trajectory-plotter    trajectory → plot_file
     Renders a multilevel MAS trajectory diagram (HTML or SVG)
     params: fmt='html', output='/tmp/multilevel.html'
```

Open `multilevel.html` in a browser.  Each swimlane row is a scope level;
event blocks are coloured by call type; hover for details.

### Parameters to tune

| Parameter | Values | Effect |
|-----------|--------|--------|
| `fmt` | `html` / `svg` | Interactive D3 page vs static SVG |
| `width_mode` | `log` / `proportional` / `fixed` | Column-width strategy |
| `title` | any string | Diagram title |
| `show_user_actors` | `true` / `false` | Show person-icon user nodes |

```bash
# SVG output with custom title and proportional columns
mas-lab pipe run \
    trajectory-loader path="$TRACE" \
    '!' multilevel-trajectory-plotter fmt=svg width_mode=proportional \
        title="Baseline run 1" output=/tmp/run1.svg
```

---

## 4. Second plot: agent communication flow

The communication flow diagram shows the agents as nodes in a force-directed
graph and draws weighted edges for each delegation, annotated with average
latency.

```bash
mas-lab pipe run \
    trajectory-loader path="$TRACE" \
    '!' communication-flow-plotter fmt=html output=/tmp/flow.html

open /tmp/flow.html
```

For a quick text preview (no file needed):

```bash
mas-lab pipe run \
    trajectory-loader path="$TRACE" \
    '!' communication-flow-plotter fmt=mermaid
```

This prints a Mermaid `flowchart LR` block to stdout — paste it into the
[Mermaid live editor](https://mermaid.live) or a notebook Markdown cell.

---

## 5. Dry-run: inspect without executing

Before running a long pipeline, confirm the plan:

```bash
mas-lab pipe run \
    trajectory-loader path="$TRACE" \
    '!' multilevel-trajectory-plotter fmt=html output=/tmp/out.html \
    --dry-run
```

Output:

```
Pipeline (dry-run):
  trajectory-loader path=/tmp/events.jsonl ! multilevel-trajectory-plotter fmt=html output=/tmp/out.html
  2 step(s)

  [0] trajectory-loader               — → trajectory
       Load a trajectory from an events.jsonl path or run-id
       params: path='/path/to/events.jsonl'
  [1] multilevel-trajectory-plotter   trajectory → plot_file
       Renders a multilevel MAS trajectory diagram (HTML or SVG)
       params: fmt='html', output='/tmp/out.html'
```

---

## 6. Save as a YAML pipeline

Inline commands are convenient for exploration.  For reproducible work,
save the pipeline to a `.pipeline.yaml` file:

```yaml
# trajectory-plot.pipeline.yaml
version: "1"
name: trajectory-visualisation
description: Load a trace and render both diagrams

steps:
  - element: trajectory-loader
    params:
      path: /path/to/events.jsonl       # replace with your trace path

  - element: multilevel-trajectory-plotter
    params:
      fmt: html
      title: "Session overview"
      width_mode: log
      output: /tmp/multilevel.html
```

Run it:

```bash
mas-lab pipe run --file trajectory-plot.pipeline.yaml
mas-lab pipe run --file trajectory-plot.pipeline.yaml --dry-run
```

Validate (checks element names and required params):

```bash
mas-lab pipe validate --file trajectory-plot.pipeline.yaml --strict
```

> `--strict` also verifies that connected `output_kind` → `input_kind` types
> match.  Exit code 0 = valid, 1 = issues found.

---

## 7. Chaining both plots from a single load

The two plot processors both consume a `trajectory` artifact.  To generate
both plots from one load, you currently need two separate pipe invocations
(one loader per chain), or a custom forking processor.  The simplest approach
is two commands:

```bash
# Multilevel swimlane
mas-lab pipe run trajectory-loader path="$TRACE" \
    '!' multilevel-trajectory-plotter fmt=html output=/tmp/multilevel.html

# Communication flow (second load — independent)
mas-lab pipe run trajectory-loader path="$TRACE" \
    '!' communication-flow-plotter fmt=html output=/tmp/flow.html
```

---

## 8. Adding a custom pass-through processor

A pass-through processor does work (e.g. printing stats) and returns the
same artifact so the chain continues:

```python
# my_processors.py
from mas.lab.processor import Processor, register
from mas.lab.artifacts import Trajectory

@register
class TrajectoryStats(Processor):
    """Print event count and agent list to stdout."""

    name        = "trajectory-stats"
    input_kind  = "trajectory"
    output_kind = "trajectory"
    description = "Print event count and agent list"
    priority    = 3

    def process(self, artifact: Trajectory, **kwargs) -> Trajectory:
        artifact.load()
        agents = sorted({e["agent_id"] for e in artifact.events if "agent_id" in e})
        print(f"events: {len(artifact.events)}  agents: {agents}")
        return artifact     # pass through
```

Use with `--import`:

```bash
mas-lab pipe run trajectory-loader path="$TRACE" \
    '!' trajectory-stats \
    '!' multilevel-trajectory-plotter fmt=html output=/tmp/out.html \
    --import my_processors
```

---

## 9. Inspect the element schema

`pipe schema` exports a JSON description of every element and its parameters —
useful for building GUIs or inspecting what options exist:

```bash
# Full registry
mas-lab pipe schema | python3 -m json.tool | head -60

# One element
mas-lab pipe schema --element multilevel-trajectory-plotter

# Write to file for offline use
mas-lab pipe schema --output registry.json
```

---

## Summary

| Task | Command |
|------|---------|
| List elements | `mas-lab pipe list` |
| Multilevel swimlane | `mas-lab pipe run trajectory-loader path=… ! multilevel-trajectory-plotter fmt=html output=out.html` |
| Communication flow | `mas-lab pipe run trajectory-loader path=… ! communication-flow-plotter fmt=html output=out.html` |
| Mermaid preview | `mas-lab pipe run trajectory-loader path=… ! communication-flow-plotter fmt=mermaid` |
| Dry-run | add `--dry-run` |
| From YAML | `mas-lab pipe run --file pipeline.yaml` |
| Validate | `mas-lab pipe validate --file pipeline.yaml --strict` |
| Element schema | `mas-lab pipe schema --element <name>` |

---

## Next steps

- [pipe.md](../pipe.md) — full CLI and Python API reference

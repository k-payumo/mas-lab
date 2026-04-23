# 05 — Agent Communication Flow Diagrams

Visualise which agents communicated with which, labelled with delegation tasks
and weighted by message count, using the `communication-flow-plotter` processor.

> **Prerequisites:**
> - `mas-lab` installed: `uv pip install -e mas-lab` from the workspace root
> - At least one `events.jsonl` trace (see
>   [01 — First benchmark run](01-first-benchmark.md))

---

## What the output looks like

<details>
<summary>Example — concierge delegating to two specialists</summary>

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 320" font-family="monospace" font-size="12">
  <rect width="480" height="320" fill="#12181f"/>
  <!-- concierge node -->
  <circle cx="240" cy="80"  r="32" fill="#1c2733" stroke="#4fc3f7" stroke-width="2"/>
  <text x="240" y="85"  fill="#4fc3f7" text-anchor="middle">concierge</text>
  <!-- specialist A -->
  <circle cx="120" cy="230" r="28" fill="#1c2733" stroke="#81c784" stroke-width="2"/>
  <text x="120" y="235" fill="#81c784" text-anchor="middle">specialist-A</text>
  <!-- specialist B -->
  <circle cx="360" cy="230" r="28" fill="#1c2733" stroke="#ffb74d" stroke-width="2"/>
  <text x="360" y="235" fill="#ffb74d" text-anchor="middle">specialist-B</text>
  <!-- edges -->
  <line x1="220" y1="108" x2="140" y2="202" stroke="#4fc3f7" stroke-width="2.5" marker-end="url(#arr)"/>
  <line x1="260" y1="108" x2="340" y2="202" stroke="#4fc3f7" stroke-width="2.5" marker-end="url(#arr)"/>
  <!-- edge labels -->
  <text x="155" y="165" fill="#a0b0c0" font-size="10" text-anchor="middle">plan trip</text>
  <text x="325" y="165" fill="#a0b0c0" font-size="10" text-anchor="middle">local info</text>
  <!-- latency labels -->
  <text x="155" y="178" fill="#6a7a8a" font-size="9" text-anchor="middle">1 msg · 320 ms</text>
  <text x="325" y="178" fill="#6a7a8a" font-size="9" text-anchor="middle">1 msg · 280 ms</text>
  <defs>
    <marker id="arr" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto">
      <path d="M0,0 L8,3 L0,6 Z" fill="#4fc3f7"/>
    </marker>
  </defs>
</svg>
```

</details>

The rendered HTML page is interactive: nodes are **draggable**, hover shows
per-agent stats (LLM calls, tool calls, delegation counts), edges show the
delegated task and round-trip latency.

---

## 1. Quick one-liner

```bash
TRACE=~/mas-data/<experiment>/runs/<scenario>__<item>__r1/traces/events.jsonl

mas-lab plot communication-flow "$TRACE" -o /tmp/flow.html
open /tmp/flow.html
```

For a Mermaid flowchart string (copy-paste into any Mermaid renderer):

```bash
mas-lab plot communication-flow "$TRACE" --format mermaid
```

---

## 2. Via `mas-lab pipe`

```bash
mas-lab pipe run \
  trajectory-loader path="$TRACE" \
  ! communication-flow-plotter fmt=html output=/tmp/flow.html
```

Both plotters in sequence (trajectory + communication):

```bash
mas-lab pipe run \
  trajectory-loader path="$TRACE" \
  ! multilevel-trajectory-plotter fmt=svg output=/tmp/traj.svg \
  ! communication-flow-plotter   fmt=html output=/tmp/flow.html
```

---

## 3. YAML pipeline file

Save the pipeline to a `.pipeline.yaml` file and run it with `mas-lab pipe run --file`:

```yaml
# communication-flow.pipeline.yaml
version: "1"
name: communication-flow
description: Load a trace and render an agent communication flow diagram

steps:
  - element: trajectory-loader
    params:
      path: /path/to/events.jsonl        # replace with your trace path

  - element: communication-flow-plotter
    params:
      fmt: html
      title: "Agent Communication Flow"
      output: /tmp/flow.html
```

Run with:

```bash
mas-lab pipe run --file communication-flow.pipeline.yaml
```

---

## 4. Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `fmt` | `html` \| `mermaid` | `html` | Output format |
| `title` | str | `"MAS Agent Communication Flow"` | Diagram title (HTML only) |
| `output` | path | *(stdout)* | Write content to this path |

### Format comparison

| Format | Best for |
|--------|----------|
| `html` | Exploration — draggable D3 force graph, hover tooltips, dark theme |
| `mermaid` | Documentation — paste into GitHub/GitLab Markdown or Notion |

---

## 5. Reading the graph

| Element | Meaning |
|---------|---------|
| **Node** | An agent observed in the trace (`agent_id`) |
| **Edge** | A delegation from one agent to another |
| **Edge label** | The task text forwarded by the calling agent |
| **Edge weight** | Number of messages on that route (thicker = more messages) |
| **Node color** | Consistent per-agent color assigned at render time |

A single isolated node means the agent handled the query entirely without
delegating — useful to verify that an expected solo-mode run produced no
spurious routing events.

---

## 6. Comparing single- vs multi-agent runs

Generate two plots from different traces and open side-by-side:

```bash
mas-lab plot communication-flow "$TRACE_SOLO"  -o /tmp/flow-solo.html
mas-lab plot communication-flow "$TRACE_MULTI" -o /tmp/flow-multi.html

open /tmp/flow-solo.html /tmp/flow-multi.html
```

The visual difference (isolated node vs. fan-out graph) directly reflects
the `c5_delegation_coverage_gap` IoC metric — see
[06 — IoC evaluation](06-eval-ioc.md) for how to score this numerically.

---

## 7. SVG output for documentation

`mermaid` output can be converted to SVG with the Mermaid CLI (`mmdc`):

```bash
mas-lab plot communication-flow "$TRACE" --format mermaid > /tmp/flow.mmd
mmdc -i /tmp/flow.mmd -o docs/figures/flow.svg
```

Or use the inline SVG approach in tutorial 04.

---

## Reference

- Processor full spec: [pipeline-processors.md § communication-flow-plotter](../pipeline-processors.md#communication-flow-plotter)
- Pipe syntax: [03 — Plots with `mas-lab pipe`](03-pipe-plots.md)
- Swimlane companion: [04 — Multilevel trajectory diagrams](04-plot-multilevel-trajectory.md)
- IoC delegation metric: [06 — IoC evaluation](06-eval-ioc.md)

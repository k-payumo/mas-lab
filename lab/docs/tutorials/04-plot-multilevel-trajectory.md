# 04 — Multilevel Trajectory Diagrams

Visualise a full MAS execution as a **4-lane swimlane** — one lane per
architectural tier — so you can see exactly when and where thinking,
delegation, tool calls, and user interaction happen across time.

> **Prerequisites:**
> - `mas-lab` installed: `uv pip install -e mas-lab` from the workspace root
> - At least one `events.jsonl` trace (see
>   [01 — First benchmark run](01-first-benchmark.md))

---

## What the output looks like

<details>
<summary>Example — trilateral MAS (concierge + 2 specialists)</summary>

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 340" font-family="monospace" font-size="11">
  <!-- lane backgrounds -->
  <rect x="0"   y="0"   width="720" height="80"  fill="#1e1e2e"/>
  <rect x="0"   y="80"  width="720" height="80"  fill="#181825"/>
  <rect x="0"   y="160" width="720" height="80"  fill="#1e1e2e"/>
  <rect x="0"   y="240" width="720" height="100" fill="#181825"/>
  <!-- lane labels -->
  <text x="8" y="46"  fill="#cdd6f4" font-weight="bold">User</text>
  <text x="8" y="126" fill="#cdd6f4" font-weight="bold">Session</text>
  <text x="8" y="206" fill="#cdd6f4" font-weight="bold">Orchestrator</text>
  <text x="8" y="286" fill="#cdd6f4" font-weight="bold">Specialists</text>
  <!-- User event: query -->
  <rect x="80"  y="20"  width="120" height="36" rx="4" fill="#89b4fa"/>
  <text x="140" y="43"  fill="#1e1e2e" text-anchor="middle">query</text>
  <!-- User event: answer -->
  <rect x="600" y="20"  width="100" height="36" rx="4" fill="#a6e3a1"/>
  <text x="650" y="43"  fill="#1e1e2e" text-anchor="middle">answer ✓</text>
  <!-- Session boxes -->
  <rect x="80"  y="96"  width="600" height="48" rx="4" fill="#313244" stroke="#45475a"/>
  <text x="380" y="125" fill="#cdd6f4" text-anchor="middle">session · turn 1–6</text>
  <!-- Orchestrator LLM calls -->
  <rect x="120" y="176" width="80"  height="44" rx="4" fill="#cba6f7"/>
  <text x="160" y="202" fill="#1e1e2e" text-anchor="middle">LLM</text>
  <rect x="360" y="176" width="80"  height="44" rx="4" fill="#cba6f7"/>
  <text x="400" y="202" fill="#1e1e2e" text-anchor="middle">LLM</text>
  <rect x="540" y="176" width="80"  height="44" rx="4" fill="#cba6f7"/>
  <text x="580" y="202" fill="#1e1e2e" text-anchor="middle">LLM</text>
  <!-- Specialist boxes -->
  <rect x="240" y="256" width="90"  height="44" rx="4" fill="#f38ba8"/>
  <text x="285" y="282" fill="#1e1e2e" text-anchor="middle">specialist A</text>
  <rect x="440" y="256" width="90"  height="44" rx="4" fill="#fab387"/>
  <text x="485" y="282" fill="#1e1e2e" text-anchor="middle">specialist B</text>
  <!-- delegation arrows -->
  <line x1="200" y1="198" x2="240" y2="256" stroke="#45475a" stroke-width="1.5" marker-end="url(#arr)"/>
  <line x1="400" y1="220" x2="440" y2="256" stroke="#45475a" stroke-width="1.5" marker-end="url(#arr)"/>
  <defs>
    <marker id="arr" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto">
      <path d="M0,0 L6,3 L0,6 Z" fill="#45475a"/>
    </marker>
  </defs>
</svg>
```

</details>

The rendered HTML version is **interactive**: hover to inspect event payloads,
click to expand LLM prompts, use the mouse-wheel to zoom.

---

## 1. Quick one-liner

```bash
TRACE=~/mas-data/<experiment>/runs/<scenario>__<item>__r1/traces/events.jsonl

mas-lab plot multilevel-trajectory "$TRACE" -o /tmp/trajectory.html
open /tmp/trajectory.html
```

For an SVG (static, embeddable):

```bash
mas-lab plot multilevel-trajectory "$TRACE" --format svg -o /tmp/trajectory.svg
```

---

## 2. Via `mas-lab pipe`

The pipe syntax lets you chain processors directly on the command line:

```bash
mas-lab pipe run \
  trajectory-loader path="$TRACE" \
  ! multilevel-trajectory-plotter fmt=html output=/tmp/trajectory.html
```

To use SVG and set a custom title:

```bash
mas-lab pipe run \
  trajectory-loader path="$TRACE" \
  ! multilevel-trajectory-plotter fmt=svg title="My MAS run" output=/tmp/trajectory.svg
```

---

## 3. YAML pipeline file

For reproducible batch runs, save the pipeline to a `.pipeline.yaml` file
and run it with `mas-lab pipe run --file`:

```yaml
# multilevel-trajectory.pipeline.yaml
version: "1"
name: multilevel-trajectory
description: Load a trace and render a multilevel trajectory diagram

steps:
  - element: trajectory-loader
    params:
      path: /path/to/events.jsonl        # replace with your trace path

  - element: multilevel-trajectory-plotter
    params:
      fmt: html
      title: "MAS Multilevel Trajectory"
      width_mode: log
      output: /tmp/trajectory.html
```

Run with:

```bash
mas-lab pipe run --file multilevel-trajectory.pipeline.yaml
```

Validate before running:

```bash
mas-lab pipe validate --file multilevel-trajectory.pipeline.yaml --strict
```

---

## 4. Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `fmt` | `html` \| `svg` | `html` | Output format.  `html` = interactive D3; `svg` = static |
| `title` | str | `"MAS Multilevel Trajectory"` | Diagram title |
| `width_mode` | `fixed` \| `proportional` \| `log` | `log` | Column-width strategy |
| `show_user_actors` | bool | `true` | Render person-icon user nodes |
| `output` | path | *(stdout)* | Write content to this path |

### `width_mode` in detail

| Value | Effect |
|-------|--------|
| `fixed` | Every event column has the same width — cleaner but loses temporal sense |
| `proportional` | Column width ∝ real elapsed time — accurate but may be very wide |
| `log` | Log-compressed time scale — **recommended**: shows long and short events |

---

## 5. Reading the diagram

The swimlane has **four horizontal lanes**:

| Lane | What it shows |
|------|--------------|
| **User** | Queries in, answers out |
| **Session** | Session lifecycle boundaries |
| **Orchestrator** | LLM calls, tool calls issued by the coordinating agent |
| **Specialists** | Activity of each delegated sub-agent |

Arrows between lanes indicate **delegation** (orchestrator → specialist) and
**response return** (specialist → orchestrator).  Thicker arrows carry more
tokens.

---

## 6. SVG output for documentation

SVG output is ideal for embedding in Markdown docs or academic papers:

```bash
mas-lab plot multilevel-trajectory "$TRACE" --format svg -o docs/figures/trajectory.svg
```

Then in any Markdown file:

```markdown
![Multilevel trajectory](docs/figures/trajectory.svg)
```

---

## Reference

- Processor parameters in full: [pipeline-processors.md § multilevel-trajectory-plotter](../pipeline-processors.md#multilevel-trajectory-plotter)
- Chaining with other processors: [03 — Plots with `mas-lab pipe`](03-pipe-plots.md)
- Communication flow companion: [05 — Communication flow diagrams](05-plot-communication-flow.md)

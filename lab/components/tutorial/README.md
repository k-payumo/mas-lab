# mas-lab tutorial

Interactive tutorial runner for MAS Lab — runs the same scenario YAML
in CLI, TUI, or web mode.

## Documentation

| Audience | Document |
|---|---|
| **User** (running tutorials) | This README |
| **Content contributor** (writing scenarios) | [docs/contributing-scenarios.md](docs/contributing-scenarios.md) |
| **Developer** (engine, renderers, step types) | [docs/developer-guide.md](../../docs/developer-guide.md) |

The scenario YAML format is fully specified in the JSON Schema at
[`scenarios/scenario.schema.json`](scenarios/scenario.schema.json).

---

## Quick Start

```bash
# Install (with web extras)
uv pip install -e "lab/components/tutorial[all]"

# Run in CLI mode (terminal, step-by-step)
mas-tutorial run scenarios/normalization-verification.yaml

# Run in web mode (browser, rich UI)
mas-tutorial run scenarios/normalization-verification.yaml --mode web --port 8090

# Run in TUI mode (textual split-pane)
mas-tutorial run scenarios/normalization-verification.yaml --mode tui

# Just show the outline
mas-tutorial outline scenarios/normalization-verification.yaml

# Validate a scenario file
mas-tutorial validate scenarios/normalization-verification.yaml
```

## Architecture

```
scenario.yaml  →  Schema (parse)  →  Engine (execute + cache)  →  Renderer
                                                                    ├── CLI (click + rich)
                                                                    ├── TUI (textual)
                                                                    └── Web (FastAPI + HTMX)
```

All three renderers share the same `TutorialEngine`. The engine is
renderer-agnostic — it provides event hooks (`on_step_start`,
`on_step_complete`, etc.) that each frontend subscribes to.

## Scenario YAML Format

```yaml
name: my-tutorial
title: "Tutorial Title"
description: "..."
estimated_duration_min: 20
sections:
  - id: "01"
    title: "Section Title"
    steps:
      - type: narrative     # Markdown text
      - type: slide         # Marp-style slide
      - type: command       # Shell command (live or cached)
      - type: artifact      # Display file (JSON, table, image)
      - type: code          # Code block with syntax highlighting
      - type: quiz          # Multiple choice question
      - type: checkpoint    # Pause point
```

## Step Types

| Type | CLI | TUI | Web |
|------|-----|-----|-----|
| narrative | indented text | markdown widget | marked.js rendering |
| slide | box frame | markdown | styled card with gradient |
| command | live exec + output | exec + output pane | WebSocket stream |
| artifact | truncated display | scrollable | interactive viewer |
| code | syntax block | code widget | highlighted pre |
| quiz | text prompt | interactive | radio buttons |
| checkpoint | pause + enter | pause + key | modal overlay |

## Keyboard Shortcuts

### CLI

- `Enter` / `n` — next step
- `p` — previous
- `s` — skip
- `o` — show outline
- `q` — quit

### Web

- `→` / `Space` — next
- `←` — previous
- `p` — play/pause
- `s` — skip

## Caching

Commands with `cache_key` store their output in `.tutorial-cache/`.
On replay, cached output is used instead of live execution — ideal for
demos and video recording.

## Recording Videos

The web mode is designed for screen recording:

- Clean dark UI with consistent styling
- Keyboard-driven navigation (no mouse needed)
- Auto-advance mode (`play` button) with configurable step delay
- Progress bar shows position in tutorial

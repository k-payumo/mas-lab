# Authoring Tutorial Scenarios — Content Contributor Guide

> **Graph / KG scenarios** (`mas-lab graph *`) are not part of this
> open-source repository. OSS scenarios should use telemetry, plot, and
> benchmark commands on `events.jsonl` only.

This guide is for **content contributors**: anyone adding, updating, or
reviewing tutorial scenario YAML files for the MAS Lab interactive tutorial
runner.

**Related docs:**

- [User guide](../README.md) — running existing tutorials
- [Developer guide](../../../docs/developer-guide.md) — extending the engine, adding step types, building renderers

---

## What a scenario is

A scenario is a single YAML file that drives the tutorial runner in CLI, TUI,
and web modes.  It declares:

1. **What to show** — slides, narrative text, code blocks
2. **What to execute** — shell commands run live or from cache
3. **What to display** — artifact files with type-specific renderers
4. **What to assert** — expected exit codes and output substrings that the
   CI test suite validates automatically

The same YAML backs the interactive UI _and_ the test suite: every `command`
step with `expected_exit_code` / `expected_output` is picked up by
[`tests/tutorials/test_scenario_commands.py`](../../../tests/tutorials/test_scenario_commands.py)
and run as a pytest parametric test case.

---

## Quick start

```bash
# Validate a scenario (structure + YAML parse)
mas-tutorial validate lab/components/tutorial/scenarios/my-scenario.yaml

# Show outline without running anything
mas-tutorial outline lab/components/tutorial/scenarios/my-scenario.yaml

# Dry-run in CLI mode (no live execution; uses cache only)
mas-tutorial run lab/components/tutorial/scenarios/my-scenario.yaml --no-exec

# Full interactive web demo
mas-tutorial run lab/components/tutorial/scenarios/my-scenario.yaml --mode web --port 8090
```

To get YAML editor autocomplete and inline validation, add this comment to the
top of every scenario file:

```yaml
# yaml-language-server: $schema=./scenario.schema.json
```

---

## Scenario skeleton

```yaml
name: my-feature-demo          # kebab-case, unique across registry
title: "Feature X Demo"
description: >
  One or two sentences for the welcome screen.
version: "1.0"
authors: ["Your Name"]
tags: [feature-x, tutorial]
prerequisites:
  - "Python 3.11+"
  - "mas-lab on PATH"
estimated_duration_min: 15
working_dir: lab/components/tutorial/scenarios  # relative to repo root
cache_dir: .tutorial-cache
env:
  MAS_LAB_QUIET: "1"

sections:
  - id: intro
    title: "Introduction"
    steps:
      - type: slide
        title: "What we'll build"
        content: |
          # Feature X Demo
          ...

  - id: walkthrough
    title: "Walkthrough"
    steps:
      - type: narrative
        title: "Background"
        content: "..."
      - type: command
        title: "Run the thing"
        command: "mas-lab ..."
        cache_key: run-the-thing
        expected_exit_code: 0
        expected_output: "success"
```

---

## Field reference

### Scenario root

| Field | Type | Required | Description |
|---|---|---|---|
| `name` | string | ✓ | Kebab-case identifier, unique in registry |
| `title` | string | ✓ | Displayed in UI header and sidebar |
| `description` | string | | Welcome screen paragraph |
| `version` | string | | Increment when commands/outputs change |
| `authors` | string[] | | Author names for attribution |
| `tags` | string[] | | Discovery tags |
| `prerequisites` | string[] | | Shown on welcome screen |
| `estimated_duration_min` | int | | Shown on welcome screen |
| `working_dir` | string | | Relative to the directory where `mas-tutorial run` is invoked |
| `cache_dir` | string | | Relative to working_dir; defaults to `.tutorial-cache` |
| `env` | object | | Extra env vars injected into every command |
| `sections` | Section[] | ✓ | Ordered list of sections |

### Section

| Field | Type | Required | Description |
|---|---|---|---|
| `id` | string | ✓ | Unique within scenario; used for `goto_section` deep-link |
| `title` | string | ✓ | Sidebar label |
| `description` | string | | Sub-label in sidebar |
| `visibility` | enum | | `both` \| `slide-only` \| `article-only` |
| `steps` | Step[] | ✓ | Ordered list of steps |

---

## Step types

### `narrative` — Markdown explanation

Use for conceptual context, "why this matters", or transition text between commands.

```yaml
- type: narrative
  title: "What does normalization produce?"
  content: |
    `mas-lab telemetry show` summarizes each event kind in the trace:
    - `execution_start` / `execution_end` — per-agent lifecycle
    - `llm_call_start` / `llm_call_end` — every LLM round-trip
```

**Rules:**

- Content is rendered as Markdown (HTML, inline code, lists, headers all work)
- Keep it short — 3–8 sentences per narrative step
- Avoid repeating what the preceding command already printed

---

### `slide` — Framed highlight card

Use at the start of a major section to frame the concept before diving into commands. Visually distinct (gradient border) in web mode.

```yaml
- type: slide
  title: "Two verification modes"
  content: |
    # Verification

    **Schema validation** — `--validate` checks required node properties.

    **OTel export** — `events-to-otel` maps MAS events to OpenTelemetry spans.
  duration_s: 12
  notes: "Pause here to let attendees absorb the diagram before proceeding."
```

**Rules:**

- Use at most one slide per section (more becomes noisy)
- `duration_s` sets the auto-advance delay in video mode
- `notes` is shown only to the presenter; never rendered to viewers

---

### `command` — Live shell command

The most important step type. A command step is **both a demo step and a test case**.

```yaml
- type: command
  title: "Normalize → /tmp/demo/kg.json"
  command: "mas-lab graph normalize fixtures/events.jsonl -o /tmp/demo/kg.json"
  cache_key: normalize-write
  expected_exit_code: 0
  expected_output: "events   : 14"
```

**Rules:**

- **`command` is the most critical field** — run it locally before committing
- **`cache_key`** must be set for every command used in demos or video recording.
  Use a short, descriptive, unique string within the scenario.
- **`expected_exit_code`** defaults to `0`. Set to `1` only for commands that are
  explicitly expected to fail (e.g., demonstrating an error).
- **`expected_output`** must be a **substring of real CLI output** — verify it
  yourself before committing.  Do not use version strings, timestamps, or
  counts that may change between runs.
- Use YAML folded scalar (`>-`) for long commands:

  ```yaml
  command: >-
    mas-lab plot trajectory fixtures/events.jsonl
    --format svg -o /tmp/demo/trajectory.svg
  ```

- Long-running commands (>30 s) should use `cache_key` so CI doesn't time out.

**Anti-patterns:**

```yaml
# ❌ No cache_key — re-runs every time in demo mode
command: "mas-lab benchmark run experiment.yaml"

# ❌ expected_output contains version string — will break on upgrade
expected_output: "mas-lab 0.12.0"

# ❌ expected_output contains a count that may change
expected_output: "42 spans"
```

---

### `artifact` — Artifact file display

Follows a `command` step to display the file produced.  The `artifact_type` selects
the renderer plugin.

```yaml
- type: artifact
  title: "Knowledge Graph — node/edge summary"
  artifact_path: /tmp/demo/kg.json
  artifact_type: kg
```

| `artifact_type` | Renderer | Best for |
|---|---|---|
| `kg` | JSON + node/edge type badges | `mas-lab graph normalize` output |
| `json` | Syntax-highlighted JSON | Generic JSON files |
| `otel` | Per-span cards (name, duration, attrs) | `mas-lab graph events-to-otel` output |
| `jsonl` | Collapsible JSONL lines | Generic JSONL |
| `svg` | Inline SVG with responsive sizing | `mas-lab plot trajectory --format svg` |
| `html-embed` | Sandboxed iframe | `mas-lab plot multilevel-trajectory --format html` |
| `pipeline` | Mermaid LR flowchart from YAML | `pipelines/analysis.yaml` |
| `table` / `csv` | HTML `<table>` with striped rows | CSV or JSON-array files |
| `text` | Pre-formatted text | Anything else |

**Rules:**

- Every `artifact` step must be preceded by a `command` step that writes the file,
  OR reference a file that is checked in (e.g., `pipelines/analysis.yaml`)
- `artifact_path` is resolved relative to `working_dir`
- Use `/tmp/<scenario-name>/` for files produced at demo time to avoid polluting
  the repo

---

### `code` — Static code block

Use for showing code snippets that are _not_ executed — API usage examples,
config references, etc.

```yaml
- type: code
  title: "BenchmarkStore API"
  language: python
  content: |
    from mas.lab.benchmark import BenchmarkStore
    store = BenchmarkStore.from_experiment("my-experiment")
    df = store.to_dataframe()
```

**Rules:**

- For code that _should_ be executed, use `command` instead
- `language` drives syntax highlighting; omit for plain text

---

### `checkpoint` — Explicit pause

Pauses auto-advance until the user acknowledges. Use sparingly — one per major transition is enough.

```yaml
- type: checkpoint
  title: "Ready for Part B?"
  content: "Part A is complete. Press → to continue to the pipeline section."
```

---

### `quiz` — Multiple-choice question

Not yet implemented in web mode. Reserve for future use or CLI-only content.

```yaml
- type: quiz
  title: "Knowledge check"
  content: "What does `mas-lab graph normalize` produce?"
  options:
    - "A JSONL file of raw spans"
    - "A typed knowledge graph (kg.json)"
    - "An OpenTelemetry trace"
  answer: "A typed knowledge graph (kg.json)"
```

---

## Working directory and fixture design

### `working_dir` convention

Set `working_dir` to the directory that contains `fixtures/` and `output/`,
expressed as a path **relative to the repo root** (the directory from which
`mas-tutorial run` is invoked):

```yaml
# Scenario at: lab/components/tutorial/scenarios/my-scenario.yaml
# Fixtures at: lab/components/tutorial/scenarios/fixtures/events.jsonl
working_dir: lab/components/tutorial/scenarios

# Scenario at: docs/tutorials/03-experiments-and-analysis/demo/scenario.yaml
# Fixtures at: docs/tutorials/03-experiments-and-analysis/fixtures/events.jsonl
working_dir: docs/tutorials/03-experiments-and-analysis
```

### Fixture file — `fixtures/events.jsonl`

Every scenario that runs `mas-lab graph*` or `mas-lab plot*` commands needs a
fixture trace.  Use the shared **14-event ReAct fixture** unless your scenario
requires a topology-specific trace:

```bash
cp lab/components/tutorial/scenarios/fixtures/events.jsonl \
   docs/tutorials/MY-TUTORIAL/fixtures/events.jsonl
```

The fixture is a self-contained ReAct trace (Q&A agent, `17 × 23`, no LLM call
required).  It produces predictable, verifiable outputs from all `mas-lab`
commands.

### Output files

Commands that write files should use `/tmp/<scenario-name>/` as the output
directory to avoid committing generated artifacts:

```yaml
command: "mas-lab graph normalize fixtures/events.jsonl -o /tmp/my-scenario/kg.json"
```

The subsequent `artifact` step references the same path:

```yaml
- type: artifact
  artifact_path: /tmp/my-scenario/kg.json
  artifact_type: kg
```

---

## Registering your scenario in the test suite

Add an entry to `_SCENARIOS` in
[`tests/tutorials/test_scenario_commands.py`](../../../tests/tutorials/test_scenario_commands.py):

```python
_SCENARIOS = [
    ...,
    (
        REPO_ROOT / "lab/components/tutorial/scenarios/my-scenario.yaml",
        REPO_ROOT,
        "my-scenario",
    ),
]
```

Then run:

```bash
pytest tests/tutorials/test_scenario_commands.py -v -k my-scenario
```

All `command` steps in the YAML are automatically picked up, executed, and
checked against `expected_exit_code` / `expected_output`.

---

## Caching strategy

| Situation | Use cache? |
|---|---|
| Demo or video recording | ✓ Always — set `cache_key` on every command |
| CI smoke test | Optional — CI re-runs live but cache speeds it up |
| Long-running command (>10 s) | ✓ Required — prevents CI timeout |
| Fast command (<2 s) | Optional |

Cache files live in `<working_dir>/<cache_dir>/<cache_key>` as plain text.
They are **not** committed to git (add `cache_dir` patterns to `.gitignore`).

To regenerate the cache, delete `.tutorial-cache/` and re-run the scenario.

---

## Editor setup

### VS Code YAML autocomplete

Add this comment to the top of every scenario YAML to get autocomplete and
inline validation:

```yaml
# yaml-language-server: $schema=./scenario.schema.json
```

The schema file lives at:
[`lab/components/tutorial/scenarios/scenario.schema.json`](../scenarios/scenario.schema.json)

### Project-wide association

Add to `.vscode/settings.json` in the repo root:

```json
{
  "yaml.schemas": {
    "lab/components/tutorial/scenarios/scenario.schema.json": [
      "lab/components/tutorial/scenarios/*.yaml",
      "docs/tutorials/*/demo/scenario.yaml"
    ]
  }
}
```

---

## Checklist before opening a PR

- [ ] `mas-tutorial validate` passes with no errors
- [ ] All `command` steps were run locally and produce the stated `expected_output`
- [ ] Every command that writes a file is followed by an `artifact` step
- [ ] `cache_key` is set on every `command` step
- [ ] Fixture `fixtures/events.jsonl` is present in the scenario's `working_dir`
- [ ] Scenario is registered in `tests/tutorials/test_scenario_commands.py`
- [ ] `pytest tests/tutorials/test_scenario_commands.py -k <scenario-name>` passes
- [ ] No secrets or API keys in `env:` or `command:` fields
- [ ] `version` bumped if any commands or `expected_output` strings changed

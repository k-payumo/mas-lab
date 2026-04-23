# 01 — First Benchmark Run

Run a multi-question benchmark against a MAS and verify the trace artefacts
that the rest of the `mas-lab` pipeline consumes.

> **Prerequisites:**
>
> - Complete [mas-ctl / 01 — First MAS](../../mas-ctl/docs/tutorials/01-first-mas.md)
> - `uv pip install -e agent-runtime -e mas-ctl -e mas-lab`
> - A running MAS (e.g., the trip-planner from `mas-ctl/examples/trip-planner/`)

---

## What you will learn

- `mas-lab benchmark run` — batch execution
- The output directory layout (`runs/<scenario>__<item>__<rep>/`)
- The `events.jsonl` trace format
- How to list, inspect, and manage benchmark runs

---

## 1. Run the benchmark

```bash
# Dry-run: single item, mock flavour (no LLM cost)
mas-lab benchmark run \
  mas-ctl/examples/trip-planner/mas-experiment.yaml \
  --flavour mas-ctl/examples/trip-planner/flavours/mock.yaml \
  --single-run

# Full run: all 250 items
mas-lab benchmark run \
  mas-ctl/examples/trip-planner/mas-experiment.yaml \
  --flavour mas-ctl/examples/trip-planner/flavours/local-benchmark.yaml \
  --progress
```

`mas-lab benchmark run` is resumable — re-run the same command after an
interruption and only missing runs are executed.

---

## 2. Output layout

```
~/mas-data/trip-planner-benchmark/
  runs/
    baseline__item001__r1/
      traces/
        events.jsonl       ← one structured event per line
    baseline__item002__r1/
      traces/
        events.jsonl
    ...
  benchmark.json           ← run index (status, timestamps, counts)
```

The path is controlled by the `output_dir` field in `mas-experiment.yaml`
(default: `~/mas-data/<experiment-name>/`).

---

## 3. The events.jsonl format

```jsonc
// One line per event
{"schema_version": "v2", "session_id": "...", "event_type": "llm_call_start",
 "agent_name": "moderator", "ts": "2026-02-27T10:01:00Z", "prompt": "..."}
{"schema_version": "v2", "session_id": "...", "event_type": "delegation",
 "from_agent": "moderator", "to_agent": "schedule_agent", ...}
{"schema_version": "v2", "session_id": "...", "event_type": "llm_call_end",
 "agent_name": "schedule_agent", "response": "...", "latency_ms": 834}
```

Each event carries a `session_id` that groups all events from one MAS run, and
a `correlation_id` for paired request/response events.

---

## 4. Manage runs

```bash
# List all benchmark runs for an experiment
mas-lab benchmark list

# Show status of a specific run
mas-lab benchmark show <benchmark_id>

# Show a specific step in a run
mas-lab benchmark step list <benchmark_id>

# Restart a failed step
mas-lab benchmark step restart <benchmark_id> <step_id>
```

---

## Summary

| Concept | Detail |
|---------|--------|
| Experiment config | `mas-experiment.yaml` |
| Default output | `~/mas-data/<experiment-name>/runs/` |
| Trace file | `traces/events.jsonl` per run |
| Resume | Safe to re-run — completed runs are skipped |

---

## Next steps

→ **[02 — Pipeline basics: normalize](02-pipeline-normalize.md)** — turn raw events into analysable trajectories

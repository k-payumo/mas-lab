# 02 — Pipeline Basics: Normalize Traces

Turn raw `events.jsonl` traces into ontology-annotated, analysis-ready
artefacts using the `normalize_manifold` pipeline step.

> **Prerequisites:**
>
> - Complete [01 — First benchmark run](01-first-benchmark.md)
> - At least one `events.jsonl` trace in `~/mas-data/<experiment>/runs/*/traces/`

---

## What you will learn

- The `pipeline.yaml` DAG format
- `normalize_manifold` step: inputs, outputs, validation
- Running a pipeline with `mas-lab benchmark pipeline run`
- What `kg.json` contains
- Chaining downstream steps

---

## 1. What the pipeline does

```
events.jsonl          (raw output from benchmark run)
      │
      ▼
normalize_manifold    (ontology annotation + validation)
      │
      ├── kg.json                  (knowledge-graph nodes + edges)
      └── validation_report.json   (11-check validation results)
```

The pipeline is declared in a `pipeline.yaml` file and executed by
`mas-lab`.  Steps can depend on each other (DAG) — `mas-lab` resolves
the order and passes outputs between steps automatically.

---

## 2. Create a minimal pipeline.yaml

```yaml
# pipeline.yaml
pipeline:
  name: my-first-pipeline
  version: "1.0"

spec:
  output:
    base_dir: "~/mas-data/my-experiment"

  steps:
    - name: normalize-run001
      type: normalize_manifold
      config:
        log_path: "~/mas-data/my-experiment/runs/baseline__item001__r1/traces/events.jsonl"
        run_id: "baseline__item001__r1"
        session_label: "Baseline run — Item 1"
        output_dir: "kg/baseline/item001"
```

---

## 3. Run it

```bash
# Validate first (dry run)
mas-lab benchmark pipeline validate pipeline.yaml

# Show execution plan
mas-lab benchmark pipeline plan pipeline.yaml

# Run
mas-lab benchmark pipeline run pipeline.yaml
```

---

## 4. Check the outputs

```
~/mas-data/my-experiment/kg/baseline/item001/
  kg.json
  validation_report.json
```

A passing `validation_report.json` looks like:

```json
{
  "run_id": "baseline__item001__r1",
  "checks_passed": 11,
  "checks_total": 11,
  "errors": []
}
```

If checks fail, the validation report lists the individual error messages.

---

## 5. Add a downstream step

Once `normalize_manifold` has run, you can chain analysis steps.  They
receive the outputs via the `depends_on` mechanism:

```yaml
steps:
  - name: normalize-run001
    type: normalize_manifold
    config:
      log_path: "..."
      run_id: "baseline__item001__r1"

  - name: eval-ioc-run001
    type: eval_ioc
    depends_on: [normalize-run001]      # trace_log auto-resolved
    config: {}
```

For a complete pipeline with evaluation and plots, see the experiment
examples in `lab/examples/`.

---

## Summary

| Command | What it does |
|---------|-------------|
| `mas-lab benchmark pipeline validate` | Check YAML syntax + step config |
| `mas-lab benchmark pipeline plan` | Print execution order (dry) |
| `mas-lab benchmark pipeline run` | Execute the DAG |
| `mas-lab benchmark pipeline show` | Inspect step status after running |

---

## Reference

- [pipeline-steps.md § normalize_manifold](../pipeline-steps.md#normalize_manifold)
- [pipeline.md](../pipeline.md) — full pipeline overview

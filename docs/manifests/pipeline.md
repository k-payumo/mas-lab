# Pipeline manifests

**Package:** `mas-lab-bench` · Two formats — do not mix them in one file.

---

## Post-processing pipeline (`pipeline:` root)

**Schema:** `pipeline.schema.yaml` · **API id:** `pipeline-post`

Used by the **benchmark executor** for analysis DAGs embedded in experiments or standalone files.

```yaml
pipeline:
  name: t3-analysis
  output:
    base_dir: ./output
  steps:
    - name: extract
      type: extract_trajectories
      depends_on: []
    - name: plot
      type: plot_trajectory
      depends_on: [extract]
```

Steps reference upstream outputs via template paths (`{{run.output_dir}}/...`) in experiment
context.

---

## Pipeline library (`kind: Pipeline`)

**Schema:** `pipeline-manifest.schema.json` · **API id:** `pipeline`

Stored under `lab/pipelines/*.yaml`; edited in **mas-lab-ui** PipelineBuilder; validated by
`POST .../pipelines/validate`.

```yaml
apiVersion: mas/v1
kind: Pipeline
metadata:
  name: analysis
spec:
  steps:
    - name: normalize
      type: graph_normalize
      depends_on: []
```

UI may emit `x-canvas-positions` (stripped before execution).

---

## Steps, types, and artifacts

- **DAG:** `depends_on` with cycle detection (controller + executor).
- **Step types:** registered processors (`extract_trajectories`, `score_ioc`, `plot_*`, …).
  Catalog: `GET /api/pipeline-step-types`.
- **Artifacts:** typed values passed between steps — in-process during execution; serializable
  to files or infra sinks when a step writes `outputs` paths.

Design notes: [PIPELINE_DESIGN.md](../../lab/components/bench/src/mas/lab/benchmark/PIPELINE_DESIGN.md).

---

## See also

- [experiment.md](experiment.md)
- [lab.md](lab.md)

# mas-lab — Tutorials

Step-by-step guides for benchmarking, evaluating, and visualising multi-agent
systems with `mas-lab`.

> **Setup once** — all tutorials assume:
>
> ```bash
> uv pip install -e agent-runtime -e mas-ctl -e mas-lab   # workspace root
> # You need benchmark traces before running the pipeline; see
> # mas-ctl tutorials → 04-benchmark.md to generate them.
> ```

---

## Getting started

| # | Tutorial | Key concept |
|---|---------|-------------|
| 01 | [First benchmark run](01-first-benchmark.md) | `mas-lab benchmark run` · trace format |
| 02 | [Pipeline basics: normalize](02-pipeline-normalize.md) | `normalize_events` · `pipeline.yaml` |

---

## Visualisation

| # | Tutorial | Key concept |
|---|---------|-------------|
| 03 | [Plots with `mas-lab pipe`](03-pipe-plots.md) | GStreamer `!` syntax · chaining processors · YAML pipelines |
| 04 | [Multilevel trajectory diagrams](04-plot-multilevel-trajectory.md) | `multilevel-trajectory-plotter` · 4-lane swimlane · `width_mode` |
| 05 | [Agent communication flow diagrams](05-plot-communication-flow.md) | `communication-flow-plotter` · agent routing graph · Mermaid export |

---

## Evaluation

| # | Tutorial | Key concept |
|---|---------|-------------|
| 06 | [IoC evaluation](06-eval-ioc.md) | `eval_ioc` step · 8 cognitive-challenge metrics · `--compare` |

---

## Advanced topics

| Topic | Reference |
|-------|-----------|
| Pushing traces to Neo4j (`neo4j_push` step) | [pipeline-steps.md](../pipeline-steps.md) |
| Embedding trajectories for clustering (`embed_trajectories`) | [pipeline-steps.md](../pipeline-steps.md) |
| Multi-scenario pipeline runs | [multi-scenario-format.md](../multi-scenario-format.md) |
| Building the knowledge graph from scratch | [graph-dev.md](../graph-dev.md) |
| Writing a custom pipeline processor | [pipeline-processors.md § Python API](../pipeline-processors.md) |
| IoC metric correlation analysis | [ioc-eval.md](../../../cognitive-mas/docs/ioc-eval.md) |
| Demo UI (`mas-lab demo`) | [mas-lab README](../../mas-lab/README.md) |

---

## Component reference quick-links

| Component | Reference doc |
|-----------|--------------|
| **`mas-lab pipe` (GStreamer-style pipeline)** | [pipe.md](../pipe.md) |
| Pipeline steps (normalize, eval_ioc, …) | [pipeline-steps.md](../pipeline-steps.md) |
| Pipeline processors (plotters, …) | [pipeline-processors.md](../pipeline-processors.md) |
| Pipeline overview | [pipeline.md](../pipeline.md) |
| Benchmark management | [benchmark.md](../benchmark.md) |
| Designing custom experiments | [designing-experiments.md](../designing-experiments.md) |

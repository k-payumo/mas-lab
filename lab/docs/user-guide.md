# mas-lab User Guide

`mas-lab` is the experimentation and evaluation toolkit for MAS applications.

## Who this guide is for

- Teams running reproducible benchmark campaigns
- Developers evaluating agent quality and behavior
- Analysts generating pipeline metrics and plots

## Install

```bash
uv pip install -e "lab[all]"
```

## Quickstart

1. Create experiment YAML (`kind: Experiment`).
2. Run benchmark:

```bash
mas-lab benchmark run experiment.yaml
```

1. Inspect results:

```bash
mas-lab benchmark show <benchmark_id>
```

## Core concepts

- Lab: root accessor for experiments and benchmark history
- Experiment: scenarios + benchmark config + pipeline
- Scenario: one test context (agent config + test set)
- Pipeline: post-run steps (normalize, metrics, aggregate, custom)
- Artifacts: dataframe, knowledge graph, plots

## Common tasks

### Run and compare flavours

- Define multiple flavours in benchmark config.
- Run same scenarios across flavours for controlled comparison.

### Add custom metrics

- Add a custom processor step in pipeline.
- Keep metric names stable for historical comparability.

### Analyze in Python

- Load artifacts through Lab/Experiment API.
- Use dataframe artifacts for statistical summaries and CI visuals.

## Recommended docs

- [index.md](index.md)
- [experiment-schema.md](experiment-schema.md)
- [pipeline-schema.md](pipeline-schema.md)
- [benchmark.md](benchmark.md)
- [api-reference.md](api-reference.md)

## Troubleshooting

- Empty results: check scenario paths and run filters.
- Missing metrics: verify pipeline step order and metric definitions.
- Plot failures: validate artifact availability and expected columns.

## Reproducibility checklist

- Fixed flavour/model references
- Scenario dataset revision pinned
- Pipeline version tracked in repo
- Seed and timeout policy documented

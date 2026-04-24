# Mas-Lab — Documentation Hub

Comprehensive documentation for designing, running, and analyzing experiments with mas-lab.

## Quick Start

| I want to… | Start here |
| --- | --- |
| Run any lab with a common workflow | [labs-quickstart.md](labs-quickstart.md) |
| Run my first experiment | [Getting started](#getting-started) → [tutorials/](tutorials/) |
| Understand experiment structure | [experiment-schema.md](experiment-schema.md) |
| Write a pipeline for post-processing | [developer-guide.md](developer-guide.md#pipeline-design) |
| Use the Python API | [api-reference.md](api-reference.md) |
| Design an advanced experiment | [designing-experiments.md](designing-experiments.md) |

---

## Getting Started

### Installation

```bash
pip install mas-lab
# or
uv pip install mas-lab
```

### Your First Experiment

1. **Create experiment definition** — see [experiment-schema.md](experiment-schema.md) (minimal example)
2. **Run it** — `mas-lab benchmark run experiment.yaml`
3. **Analyze results** — load with Python API (see [api-reference.md](api-reference.md))

---

## Core Documentation

### Lab Onboarding

| Document | For |
| --- | --- |
| [labs-quickstart.md](labs-quickstart.md) | Common workflow: run, inspect outputs, SDK/notebook follow-up |
| [labs-going-further.md](labs-going-further.md) | Extension workflow: custom scenarios, processors, and plots |

### Experiment Design

| Document | For |
| --- | --- |
| [experiment-schema.md](experiment-schema.md) | Complete experiment YAML/JSON schema specification |
| [designing-experiments.md](designing-experiments.md) | Advanced experiment patterns and best practices |
| [developer-guide.md](developer-guide.md) | How to write experiments, pipelines, and custom steps |
| [pipeline-schema.md](pipeline-schema.md) | Complete pipeline YAML schema — step types, metrics, configurations |

### Execution & Benchmarking

| Document | For |
| --- | --- |
| [benchmark.md](benchmark.md) | Running benchmarks, managing runs, resume/replay |
| [pipeline.md](pipeline.md) | Post-processing pipeline architecture and concepts |
| [pipeline-processors.md](pipeline-processors.md) | Built-in pipeline steps (normalize, compute, aggregate) |
| [pipeline-steps.md](pipeline-steps.md) | Deep dive: step interface and custom implementations |

### API Reference & Contracts

| Document | For |
| --- | --- |
| [api-reference.md](api-reference.md) | Python library API — `Lab`, `Experiment`, `Run`, artifacts |
| [lab-contracts.md](lab-contracts.md) | Extensibility contracts — blockers, processors, comparators |
| [contracts.md](contracts.md) | Lab contract types and use cases |

### Advanced Topics

| Document | For |
| --- | --- |
| [stateful_benchmark_management.md](stateful_benchmark_management.md) | State management and persistence for long-running benchmarks |
| [replay-equivalence-checklist.md](replay-equivalence-checklist.md) | Ensuring reproducible runs and replay validation |
| [multi-scenario-format.md](multi-scenario-format.md) | Advanced scenario definition formats |
| [graph-dev.md](graph-dev.md) | Knowledge graph structures for tracing agent execution |
| [pipe.md](pipe.md) | Pipeline implementation details and internals |
| [benchmark-state-architecture.md](benchmark-state-architecture.md) | Benchmark state machine and lifecycle |

### CLI Reference

See [../runtime/docs/dev/cli/cli-reference.md](../runtime/docs/dev/cli/cli-reference.md) for complete command-line documentation:

- `mas-lab benchmark run` — Execute experiments
- `mas-lab check` — Validate experiments
- `mas-lab demo` — Interactive UI
- `mas-lab benchmark show` — Inspect results

---

## Tutorials

Step-by-step guides for common tasks:

| # | Tutorial | Key Concept |
| --- | --- | --- |
| 01 | [First benchmark](tutorials/01-first-benchmark.md) | Create and run minimal experiment |
| 02 | [Multiple scenarios](tutorials/02-multiple-scenarios.md) | Design test scenarios |
| 03 | [Custom metrics](tutorials/03-custom-metrics.md) | Add custom metrics via pipeline |
| 04 | [Analysis in Python](tutorials/04-analysis-in-python.md) | Load results and analyze |
| 05 | [Pipeline steps](tutorials/05-pipeline-steps.md) | Write custom processors |
| 06 | [Advanced patterns](tutorials/06-advanced-patterns.md) | Ablation, comparison, nested experiments |

---

## Core Concepts

### Experiment

A complete test configuration specifying:

- Scenarios (test cases)
- Agent configs
- Benchmark parameters (models, runs)
- Metrics to collect
- Post-processing pipeline

See: [experiment-schema.md](experiment-schema.md)

### Scenario

A test configuration within an experiment:

- Agent to use
- Tests (input/expected pairs)
- Optional pre-setup

Multiple scenarios allow comparing different agent configurations or test suites on the same experiment.

### Benchmark

Execution of all scenario×flavour combinations:

- Runs specified number of times per scenario
- Collects metrics and traces
- Generates artifacts (DataFrames, plots, graphs)

### Pipeline

Post-run processing:

1. **Normalize** — Convert data to standard format
2. **Compute metrics** — Calculate per-run scores
3. **Aggregate** — Summarize across runs

### Artifact

Result output from an experiment:

- `DataFrameArtifact` — Parquet-backed tabular results
- `KnowledgeGraph` — Execution trace (one per run)
- `PlotFile` — Generated visualization

---

## Configuration Examples

### Minimal Experiment

```yaml
apiVersion: "mas.framework/v1"
kind: "Experiment"
metadata:
  name: "simple"
spec:
  type: "benchmark"
  vars:
    metrics: ["correctness"]
  scenarios:
    - name: "test1"
      agent_config: "agent.yaml"
      tests:
        - input: "What is 2+2?"
          expected: "4"
  benchmark:
    runs_per_scenario: 1
```

See [experiment-schema.md](experiment-schema.md#complete-example) for full example.

---

## Extensibility

### Custom Pipeline Steps

Implement `PipelineStep` to add metrics or processing:

```python
from mas.lab.pipeline import PipelineStep

class MyMetric(PipelineStep):
    name = "my_metric"
    def process(self, df):
        df["my_score"] = ...
        return df
```

See: [developer-guide.md](developer-guide.md#custom-pipeline-steps)

### Custom Comparators

Implement `ComparatorContract` for domain-specific metrics:

```python
class DomainComparator(ComparatorContract):
    name = "domain"
    def compare(self, output, expected, config):
        # custom scoring
        return score
```

See: [lab-contracts.md](lab-contracts.md#comparatorcontract)

---

## FAQ

**How do I compare models?**
Use the `benchmark.flavours` field in experiment.yaml. Each flavour is a model/configuration variant that runs on all scenarios.

**How do I skip certain scenario combinations?**
Use `blockers` in experiment or `skip_scenarios` in benchmark configuration.

**Can I resume an interrupted benchmark?**
Yes — `mas-lab benchmark run experiment.yaml --resume <benchmark_id>`

**How do I load and analyze results?**
Use Python API: `Lab()`, `Experiment`, `artifact()` — see [api-reference.md](api-reference.md)

**How do I write custom metrics?**
Implement a `PipelineStep` — see [developer-guide.md](developer-guide.md#custom-pipeline-steps)

---

## Architecture

For deep dives into the lab architecture and internals:

| Document | For |
| --- | --- |
| [benchmark-state-architecture.md](benchmark-state-architecture.md) | State machine and lifecycle |
| [stateful_benchmark_management.md](stateful_benchmark_management.md) | Persistence and resume logic |
| [graph-dev.md](graph-dev.md) | Knowledge graph structure and usage |
| [pipe.md](pipe.md) | Pipeline internals and data flow |

---

## Next Steps

1. ✅ **Read**: [experiment-schema.md](experiment-schema.md)
2. ✅ **Run**: First tutorial in [tutorials/](tutorials/)
3. ✅ **Build**: Custom pipeline step using [developer-guide.md](developer-guide.md)
4. ✅ **Analyze**: Results with [api-reference.md](api-reference.md)
5. ✅ **Extend**: Custom metrics or comparators with [lab-contracts.md](lab-contracts.md)

For command-line usage, see [../runtime/docs/dev/cli/cli-reference.md](../runtime/docs/dev/cli/cli-reference.md).

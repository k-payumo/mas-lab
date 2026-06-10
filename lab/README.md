# mas-lab

> Evaluation, experimentation, and knowledge-graph tooling for multi-agent systems.

`mas-lab` is the evaluation and experimentation layer of the MAS Framework.
It exercises MAS applications via `mas-ctl`, measures quality with IoC
(Inversion of Control) metrics, manages reproducible benchmark experiments,
builds and queries the agent knowledge graph in Neo4j, and provides an
interactive demo UI.

It is the third CLI entry point in the MAS Framework stack:

```text
agent-runtime  →  single-agent execution
mas-ctl        →  multi-agent system orchestration
mas-lab        →  evaluation / experimentation / knowledge graph
```

Dependencies: [`agent-runtime`](../runtime/)
and [`mas-ctl`](../ctl/).

---

## Components

| Component | Package | What it provides |
| --------- | ------- | ---------------- |
| [core](components/core/README.md) | `mas-lab-core` | Structural validation, config hygiene, contract verification, export, telemetry |
| [bench](components/bench/README.md) | `mas-lab-bench` | Reproducible benchmark experiments, post-processing pipelines, visualisations |
| [controller](components/controller/README.md) | `mas-lab-controller` | Daemon, HTTP API, background workers for CLI and mas-lab-ui |

Additional components (eval, demo, graph, xai, services) are available from
extension packages in this ecosystem.

---

## CLI commands

| Command | Component | Intent |
| ------- | --------- | ------ |
| [`check`](components/core/README.md#check) | core | Validate a MAS specification |
| [`check-config`](components/core/README.md#check-config) | core | Enforce declarative-config separation across manifests |
| [`check-run`](components/core/README.md#check-run) | core | Run MAS end-to-end with test scenarios |
| [`benchmark`](components/bench/README.md#benchmark-run) | bench | Run, manage, and analyze benchmark experiments |
| [`plot`](components/bench/README.md#plot--trace-visualisations) | bench | Generate trajectory and communication-flow visualisations |
| [`export`](components/core/README.md#export) | core | Convert MAS manifests to OASF / AgentCard / AgentSpec |
| [`run`](components/bench/README.md#run--standalone-processor-execution) | bench | Run a pipeline processor standalone |
| [`telemetry`](components/core/README.md#telemetry) | core | Push traces to an OTel collector |
| [`config`](components/core/README.md#config) | core | Show effective mas-lab configuration |

Additional CLI commands (`demo`, `graph`, `eval-ioc`, `eval-output`, `services`)
are provided by extension packages.

---

## Installation

```bash
# Core + bench
uv pip install -e "mas-lab[all]"

# Core only (validate + check-run + export + telemetry)
uv pip install -e mas-lab
```

For local development, install all sub-packages in editable mode from the
workspace root:

```bash
uv pip install -e ./runtime \
               -e ./lab/components/core \
               -e ./lab/components/bench \
               -e ./lab
```

---

## Tutorials

See **[docs/tutorials/README.md](docs/tutorials/README.md)** for the full learning path (first benchmark run → pipeline → evaluation → visualisation).

| # | Tutorial | Key concept |
| - | -------- | ----------- |
| 01 | [First benchmark run](docs/tutorials/01-first-benchmark.md) | `mas-lab benchmark run` · trace format |
| 02 | [Pipeline basics](docs/tutorials/02-pipeline-normalize.md) | `pipeline.yaml` · step DAG |

---

## Documentation

### User documentation

| Document | Description |
| -------- | ----------- |
| [docs/user-guide.md](docs/user-guide.md) | End-to-end user guide for running experiments and analyzing outputs |
| [docs/labs-quickstart.md](docs/labs-quickstart.md) | Common quickstart for any lab: run, inspect outputs, follow up with SDK/notebooks |
| [docs/labs-going-further.md](docs/labs-going-further.md) | Extension guide: custom scenarios, steps, processors, and plots |

### Benchmark

> Quick-reference: all usable step types → [docs/pipeline-steps.md § Directory](docs/pipeline-steps.md#directory) · all built-in processors → [docs/pipeline-processors.md § Built-in processor directory](docs/pipeline-processors.md#built-in-processor-directory)

| Document | Description |
| -------- | ----------- |
| [docs/benchmark.md](docs/benchmark.md) | Benchmark guide: quickstart, concepts, lifecycle |
| [docs/pipeline.md](docs/pipeline.md) | Post-processing pipeline architecture and YAML schema |
| [docs/pipeline-steps.md](docs/pipeline-steps.md) | All 15 step types with config reference (`experiment`, `dataset`, `plot`, `processor`, …) |
| [docs/pipeline-processors.md](docs/pipeline-processors.md) | All 6 built-in processors + plot-lib custom spec authoring |
| [cognitive-mas/docs/ioc-eval.md](../cognitive-mas/docs/ioc-eval.md) | Evaluation functions (IoC scoring, MCE metrics) |
| [docs/designing-experiments.md](docs/designing-experiments.md) | Designing ablations, fault-injection, Shapley experiments |
| [docs/benchmark-state-architecture.md](docs/benchmark-state-architecture.md) | Run state machine, locking, stale detection |
| [docs/multi-scenario-format.md](docs/multi-scenario-format.md) | Multi-scenario dataset format |

### Knowledge graph

| Document | Description |
| -------- | ----------- |
| [components/graph/README.md](components/graph/README.md) | Graph guide: quickstart, node types, full CLI |
| [docs/graph-dev.md](docs/graph-dev.md) | Graph developer internals: index design, batch UNWIND |

### Other

| Document | Description |
| -------- | ----------- |
| [docs/contracts.md](docs/contracts.md) | Contract verification guide |
| [docs/replay-equivalence-checklist.md](docs/replay-equivalence-checklist.md) | Checklist for replayable behavioral-equivalence evaluation |

---

## Examples

Examples that are part of this repo:

| Path | Description |
| ---- | ----------- |
| [examples/biased-qa.lab/](examples/biased-qa.lab/) | Biased QA — perturbation testing |
| [examples/design-patterns.lab/](examples/design-patterns.lab/) | Design patterns — ReAct / CoT / Reflection / Planner |
| [examples/fault-injection.lab/](examples/fault-injection.lab/) | Fault injection — C1-C8 cognitive faults |

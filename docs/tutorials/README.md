# MAS Framework — Hands-On Tutorials

A progressive series of tutorials for the MAS Framework,
from single-agent basics to full lab experiments.
**Every tutorial is a runnable experiment** — not just documentation.

| # | Tutorial | What you learn | Experiment |
|---|----------|----------------|------------|
| 1 | [Building an Agent](01-building-an-agent/) | Agent manifest, tools, skills, memory, CLI | ReAct vs CoT on 3 Q&A items |
| 2 | [Creating a Multi-Agent System](02-creating-a-mas/) | MAS manifest, tool/skill catalogs, routing, topology overlays | 4-agent Trip Planner (interactive) |
| 3 | [Analysis, Pipelines & Evaluation](03-plugins-and-observability/) | Experiments, benchmarks, pipelines, MCEv2 evaluation | ReAct vs CoT vs Reflection + topology comparison |
| 4 | [MITM Fault Injection](04-lab-and-mitm/) | Declarative fault injection, `llm_rewrite`, forensic traces | Baseline vs MITM confirmation bias |
| 5 | [Real-World MAS: Trip Planner](05-trip-planner/) | Reusing existing agents, graduated complexity, capability toggle | 4-agent Trip Planner: baseline vs full capabilities |

## Prerequisites

```bash
# Install all packages in editable mode (from workspace root)
uv pip install -e runtime -e lab -e ctl -e library-standard -e library-lab

# Set your API key (the only env var — everything else is declarative YAML)
export OPENAI_API_KEY=sk-...
```

## Quick start — run all tutorials

```bash
# From repository root

# Tutorial 1: Single agent — ReAct vs CoT on Q&A items
mas-lab benchmark run docs/tutorials/01-building-an-agent/experiment.yaml --flavour local --progress

# Tutorial 2: Trip Planner MAS (interactive — see README for mas-ctl run-mas commands)
mas-lab benchmark run docs/tutorials/02-creating-a-mas/experiment.yaml --flavour local --progress

# Tutorial 3: Analysis, pipelines & MCEv2 evaluation (3 design patterns + topology comparison)
mas-lab benchmark run docs/tutorials/03-plugins-and-observability/experiment.yaml --flavour local --progress

# Tutorial 4: MITM fault injection lab
mas-lab benchmark run docs/tutorials/04-lab-and-mitm/experiment.yaml --flavour local --progress

# Tutorial 5: Trip Planner end-to-end (baseline vs full capabilities)
mas-lab benchmark run docs/tutorials/05-trip-planner/experiment.yaml --flavour local --progress
```

## What's next

These tutorials pave the way for:

- **IoC Experiments** — the full C1–C7 cognitive fault battery on an SRE-triage MAS
- **Custom evaluation** — building domain-specific metrics and LLM-as-judge scorers

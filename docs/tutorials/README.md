# MAS Framework — Hands-On Tutorials

A progressive series of tutorials for the MAS Framework,
from single-agent basics to full lab experiments.

**Start with Tutorial 0** — it sets up your environment, model endpoint, and
API key. Tutorials 1–3 build on each other in order.

| # | Tutorial | What you learn |
| --- | --- | --- |
| 0 | [Environment Setup](00-environment-setup/) | Install, PATH, model endpoint, API key wiring |
| 1 | [Building an Agent](01-building-an-agent/) | Agent manifest, tools, skills, memory, CLI, traces |
| 2 | [Creating a Multi-Agent System](02-creating-a-mas/) | MAS manifest, delegation, topology overlays |
| 3 | [Experiments, Analysis & Evaluation](03-experiments-and-analysis/) | Experiments, benchmarks, pipelines, MCEv1 evaluation |

## Quick start

**Docker (users)** — no local Python install:

```bash
cd docker && cp .env.example .env   # OPENAI_API_KEY
docker compose up --build
# UI http://localhost:8080 — see Tutorial 0 § Docker
```

**From source (developers)**:

```bash
# From repository root (see Tutorial 0 for full setup)
uv venv .venv && direnv allow    # if using direnv
task install                      # or: task install-all

# Wire LLM + data paths (once per machine)
mkdir -p ~/.mas
# Edit ~/.mas/config.yaml — see Tutorial 0 §2a

# Verify CLIs and offline tutorial steps
pytest tests/tutorials/test_scenario_commands.py -v

# Then follow Tutorial 0 for API keys before live LLM runs (Tutorial 1+).
```

Each tutorial ships `demo/scenario.yaml` — structured steps with commands and
expected output used by `tests/tutorials/test_scenario_commands.py`.

**Knowledge-graph normalization** (`mas-lab graph`) is not part of this
open-source repository. OSS tutorials use telemetry, trajectory plots, and
benchmark pipelines on `events.jsonl` directly.

## What's next

After Tutorial 3:

- **Labs** — runnable experiment artifacts live in [`labs/`](../../labs/) — design-patterns, topology-comparison, and more
- **Custom evaluation** — extend the Tutorial 3 pipeline with your own metrics and reports
- **New benchmark scenarios** — add datasets and overlays to compare routing and topology choices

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

```bash
# From repository root
uv sync --all-packages
export PATH="$PWD/.venv/bin:$PATH"

# Then follow Tutorial 0 to wire your model endpoint and API key
# before running Tutorial 1.
```

## What's next

After Tutorial 3:

- **Labs** — runnable experiment artifacts live in [`labs/`](../../labs/) — design-patterns, topology-comparison, and more
- **Custom evaluation** — extend the Tutorial 3 pipeline with your own metrics and reports
- **New benchmark scenarios** — add datasets and overlays to compare routing and topology choices

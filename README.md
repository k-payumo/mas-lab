# MAS Lab

**Multi-Agent System experimentation, benchmarking, and analysis toolkit.**

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org)

> **Development Note:** When working in a multi-repo workspace, use a unified venv at workspace root with all packages in editable mode. See your workspace documentation for details.

MAS Lab provides a modular set of packages for building, orchestrating, and
evaluating multi-agent systems powered by LLMs.

## Start Here

- Run a lab or first experiment: [lab/docs/labs-quickstart.md](lab/docs/labs-quickstart.md)
- Tutorials (agent → MAS → pipelines): [docs/tutorials/README.md](docs/tutorials/README.md)
- Workspace consumption and distribution: [docs/user-guide.md](docs/user-guide.md)
- Framework internals and development: [docs/developer-guide.md](docs/developer-guide.md)
- Library matrix: [docs/libraries.md](docs/libraries.md)

## Quick Start

```bash
# Internal package index (configure these in your shell/CI)
export PIP_INDEX_URL="${INTERNAL_PYPI_URL}"
export PIP_EXTRA_INDEX_URL="${INTERNAL_PYPI_FALLBACK_URL}"

# Install the full toolkit (runtime + orchestrator + benchmark lab)
uv pip install mas-lab

# Or install individual packages
uv pip install mas-runtime         # Agent runtime only
uv pip install mas-ctl             # MAS orchestrator
uv pip install mas-lab-bench       # Benchmark & pipeline engine
```

> **Development installs** use [uv](https://docs.astral.sh/uv/) — see
> [Development](#development) below.

### Source Checkout (packages not published yet)

If you are running directly from a repository checkout (for example before
packages are available on your index), use:

```bash
uv sync --all-packages

# One-time per shell to run CLIs directly (no `uv run` prefix each time)
export PATH="$PWD/.venv/bin:$PATH"

# Sanity checks
mas-runtime --help >/dev/null
mas-ctl --help >/dev/null
mas-lab --help >/dev/null
```

## Packages

| Package | Distribution | Description |
| --------- | -------------- | ------------- |
| `mas-lab` | Internal index | Meta-package — installs everything |
| `mas-runtime` | Internal index | Agent runtime: contracts, plugins, design patterns, hook plane |
| `mas-ctl` | Internal index | MAS orchestration: workflow controller, topology, policies |
| `mas-library-standard` | Internal index | Reusable artifacts: tools, skills, prompts, flavours |
| `mas-lab-core` | Internal index | Core contracts, telemetry, schemas |
| `mas-lab-bench` | Internal index | Benchmark engine, pipelines, plots |

## Package Naming

- Reusable shared libraries live under the `mas.*` namespace.
- Reusable library assets live under `mas.library.*`.
- Sample apps are packaged as top-level Python packages outside the `mas` namespace.

Examples:

- shared library: `mas.library.standard`
- sample app: `trip_planner`
- sample app: `user_emulation_mas_statemachine`

This keeps sample apps shaped like user-owned applications while preserving a
clean namespace for reusable framework libraries.

## Architecture

```text
┌─────────────────────────────────────────────┐
│                  mas-lab                     │  Meta-package
├─────────────┬────────────┬──────────────────┤
│ mas-runtime │  mas-ctl   │   mas-lab-bench  │  Packages
│             │            │   mas-lab-core   │
├─────────────┴────────────┴──────────────────┤
│              mas-library-standard                     │  Shared artifacts
└─────────────────────────────────────────────┘
```

### Python Namespace

All packages share the `mas.*` implicit namespace:

```python
from mas.runtime.builder import AgentBuilder     # mas-runtime
from mas.runtime.contracts import ToolContract   # mas-runtime
from mas.ctl.cli import app                      # mas-ctl
from mas.lab.cli import app                      # mas-lab
from mas.lab.benchmark.pipeline.executor import PipelineExecutor  # mas-lab-bench
```

## CLI Tools

```bash
# Single-agent execution
mas-runtime run-agent agent.yaml --interactive
mas-runtime compile agent.yaml --overlay tools.yaml --overlay memory.yaml -o merged.yaml
mas-runtime validate agent.yaml

# Multi-agent orchestration
mas-ctl run-mas mas.yaml --flavour local

# Benchmarking & evaluation
mas-lab benchmark run experiment.yaml --progress
mas-lab check mas.yaml -v
```

## Tutorials

See [docs/tutorials/README.md](docs/tutorials/README.md) for the full tutorial list.

## Documentation Hub

- Workspace user guide: [docs/user-guide.md](docs/user-guide.md)
- Workspace developer guide: [docs/developer-guide.md](docs/developer-guide.md)
- Library matrix (user/dev docs per library): [docs/libraries.md](docs/libraries.md)
- Lab quickstart: [lab/docs/labs-quickstart.md](lab/docs/labs-quickstart.md)
- Lab docs hub: [lab/docs/index.md](lab/docs/index.md)

## Extensions

Additional capabilities (evaluation, graph export, demo UI, etc.) are available as separate extension packages in this ecosystem:

```bash
uv pip install mas-lab-full    # All extensions
uv pip install mas-lab-eval    # Evaluation & metrics
uv pip install mas-lab-demo    # Interactive demo UI
uv pip install mas-lab-graph   # Ontology normalization & Neo4j export
```

## Development

```bash
git clone https://github.com/<org>/mas-lab.git
cd mas-lab

# Install all packages in editable mode
uv sync --all-packages

# Run tests
uv run pytest runtime/tests/ -v
uv run pytest lab/tests/ -v
uv run pytest tests/tutorials/ -v   # Tutorial integration tests (93 tests)
```

### Project structure

```text
mas-lab/
├── runtime/              # mas-runtime — agent contracts, plugins, hooks
├── ctl/                  # mas-ctl — MAS orchestration, workflows
├── library-standard/     # mas-library-standard — plugins, tools, skills, flavours
├── lab/                  # mas-lab — meta-package + CLI
│   └── components/
│       ├── core/         # mas-lab-core — validation, telemetry, export
│       └── bench/        # mas-lab-bench — benchmarks, pipelines, plots
├── docs/                 # Architecture docs + tutorials
└── tests/                # Cross-package integration tests
```

## Contributing

Contributions are welcome. Please open an issue first to discuss what you
would like to change.

## License

Apache License 2.0 — see [LICENSE](LICENSE).

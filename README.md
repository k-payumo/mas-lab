# MAS Lab

**Multi-Agent System experimentation, benchmarking, and analysis toolkit.**

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org)

MAS Lab provides a modular set of packages for building, orchestrating, and
evaluating multi-agent systems powered by LLMs.

## Start Here

- Run a lab or first experiment: [lab/docs/labs-quickstart.md](lab/docs/labs-quickstart.md)
- Tutorials (agent → MAS → pipelines): [docs/tutorials/README.md](docs/tutorials/README.md)
- Workspace consumption and distribution: [docs/user-guide.md](docs/user-guide.md)
- Framework internals and development: [docs/developer-guide.md](docs/developer-guide.md)
- Library matrix: [docs/libraries.md](docs/libraries.md)

## Quick Start

### Docker (recommended for users)

Run the UI, controller, benchmarks, and agent runtime without installing Python
locally. Mount your project as the workspace and a host folder for trace cache /
benchmark data.

```bash
git clone https://github.com/outshift-open/mas-lab.git
cd mas-lab/docker
cp .env.example .env    # add OPENAI_API_KEY
docker compose up --build
```

- UI: http://localhost:8080
- API: http://localhost:8090

See [docker/README.md](docker/README.md) for volume mounts, env vars, and
one-off commands (`mas-lab benchmark`, `mas-runtime run-agent`, …).

### From source (recommended for developers)

```bash
git clone https://github.com/outshift-open/mas-lab.git
cd mas-lab

uv sync --all-packages
export PATH="$PWD/.venv/bin:$PATH"

mas-runtime --help
mas-ctl --help
mas-lab --help
```

Set your LLM API key (OpenAI-compatible endpoint):

```bash
export OPENAI_API_KEY=your-key-here
```

### From PyPI (when published)

```bash
uv pip install mas-lab          # Meta-package — runtime + ctl + lab
uv pip install mas-runtime      # Agent runtime only
uv pip install mas-ctl          # MAS orchestrator
uv pip install mas-lab-bench    # Benchmark & pipeline engine
```

## Packages

| Package | Description |
| --- | --- |
| `mas-lab` | Meta-package — installs core toolkit |
| `mas-runtime` | Agent runtime: contracts, plugins, design patterns, hook plane |
| `mas-ctl` | MAS orchestration: workflow controller, topology, policies |
| `mas-library-standard` | Reusable artifacts: tools, skills, prompts, flavours |
| `mas-lab-core` | Core contracts, telemetry, schemas |
| `mas-lab-bench` | Benchmark engine, pipelines, plots |
| `mas-library-eval` | Evaluation providers and MCE integration |

## Architecture

```text
┌─────────────────────────────────────────────┐
│                  mas-lab                     │  Meta-package
├─────────────┬────────────┬──────────────────┤
│ mas-runtime │  mas-ctl   │   mas-lab-bench  │  Packages
│             │            │   mas-lab-core   │
├─────────────┴────────────┴──────────────────┤
│              mas-library-standard            │  Shared artifacts
└─────────────────────────────────────────────┘
```

### Python Namespace

All packages share the `mas.*` implicit namespace:

```python
from mas.runtime.builder import AgentBuilder
from mas.runtime.contracts import ToolContract
from mas.ctl.cli import app
from mas.lab.cli import app
from mas.lab.benchmark.pipeline.executor import PipelineExecutor
```

## CLI Tools

```bash
# Single-agent execution
mas-runtime run-agent agent.yaml --interactive
mas-runtime compile agent.yaml --overlay tools.yaml -o merged.yaml
mas-runtime validate agent.yaml

# Multi-agent orchestration
mas-ctl run-mas mas.yaml --flavour local

# Benchmarking & evaluation
mas-lab benchmark run experiment.yaml --progress
mas-lab check mas.yaml -v
```

## Infrastructure defaults

Open-source defaults use public endpoints:

- **`standard:openai`** — `https://api.openai.com/v1` (requires `OPENAI_API_KEY`)
- **`standard:ollama`** — local Ollama at `http://localhost:11434/v1`
- **`standard:production`** — composite bundle using `standard:openai`
- **`standard:development`** — composite bundle using `standard:ollama`

Proprietary provider bundles (for example `claris:*` integrations) and
graph/KG pipeline extensions are not part of this open-source repository.

## Tutorials

See [docs/tutorials/README.md](docs/tutorials/README.md) for the full tutorial list.

## Development

```bash
git clone https://github.com/outshift-open/mas-lab.git
cd mas-lab
uv sync --all-packages

uv run pytest runtime/tests/ -v
uv run pytest ctl/tests/ -v
uv run pytest lab/tests/ -v
uv run pytest library-standard/tests/ -v
```

### Project structure

```text
mas-lab/
├── runtime/              # mas-runtime
├── ctl/                  # mas-ctl
├── library-standard/     # mas-library-standard
├── lab/                  # mas-lab meta-package + CLI
│   └── components/
│       ├── core/         # mas-lab-core
│       └── bench/        # mas-lab-bench
├── docs/                 # Architecture docs + tutorials
└── tests/                # Cross-package integration tests
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Please review [SECURITY.md](SECURITY.md)
before reporting vulnerabilities.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

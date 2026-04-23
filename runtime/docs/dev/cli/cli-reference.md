# CLI Reference Guide

Complete reference for command-line tools: `agent-runtime`, `mas-lab`, and `mas-ctl`.

## agent-runtime CLI

Single agent execution with manifest-driven configuration.

### Installation

```bash
pip install agent-runtime
# or
uv pip install agent-runtime
```

### Main Commands

#### `run-agent` — Execute an agent

Run a single agent with a given input.

```bash
agent-runtime run-agent <manifest> [--input <text>] [--overlay <yaml>]
```

| Option | Type | Description |
| --- | --- | --- |
| `<manifest>` | file | Path to agent.yaml manifest |
| `--input` | string | Input text (if not provided, reads from stdin) |
| `--overlay` | file | Optional YAML overlay to merge into manifest |
| `--output` | file | Write output to file instead of stdout |
| `--format` | string | Output format: `text` (default), `json` |
| `--verbose` / `-v` | flag | Enable debug logging |
| `--timeout` | int | Timeout in seconds (default: 300) |

Examples:

```bash
# Simple run
agent-runtime run-agent agent.yaml --input "What is 2+2?"

# With overlay (apply design pattern)
agent-runtime run-agent agent.yaml \
  --input "Solve this step by step" \
  --overlay patterns/cot_balanced.yaml

# JSON output
agent-runtime run-agent agent.yaml --input "..." --format json

# With timeout
agent-runtime run-agent agent.yaml --input "..." --timeout 60

# Read input from file
agent-runtime run-agent agent.yaml --input "$(cat prompt.txt)"
```

#### `validate` — Check manifest validity

```bash
agent-runtime validate <manifest> [--strict]
```

Validates manifest syntax and plugin availability.

```bash
agent-runtime validate agent.yaml
agent-runtime validate agent.yaml --strict  # fail on warnings
```

#### `version` — Show version

```bash
agent-runtime version
```

---

## mas-lab CLI

Experiment benchmarking and analysis.

### Installation

```bash
pip install mas-lab
# or
uv pip install mas-lab
```

### Main Commands

#### `benchmark` — Run experiments

```bash
mas-lab benchmark run <experiment.yaml> [OPTIONS]
```

| Option | Type | Description |
| --- | --- | --- |
| `<experiment.yaml>` | file | Experiment definition |
| `--output` | dir | Output directory (default: `./.mas-lab-output`) |
| `--flavour` | string | Override benchmark flavour |
| `--runs` | int | Override runs per scenario |
| `--workers` | int | Parallel workers (default: 4) |
| `--resume` | benchmark_id | Resume interrupted benchmark |
| `--verbose` | flag | Enable debug logging |
| `--timeout` | int | Timeout per run (seconds) |

Examples:

```bash
# Run experiment
mas-lab benchmark run experiment.yaml

# With custom settings
mas-lab benchmark run experiment.yaml \
  --workers 8 \
  --runs 5 \
  --timeout 120

# Override flavour
mas-lab benchmark run experiment.yaml --flavour gpt4

# Resume
mas-lab benchmark run experiment.yaml --resume cdf7f49b
```

#### `list` — List benchmark runs

```bash
mas-lab benchmark list [--limit 20]
```

Show recent benchmarks.

```bash
mas-lab benchmark list --limit 10
```

#### `show` — Inspect benchmark details

```bash
mas-lab benchmark show <benchmark_id>
```

Display full benchmark metadata and metrics summary.

```bash
mas-lab benchmark show cdf7f49b
```

#### `step` — Manage pipeline steps

```bash
mas-lab benchmark step list <benchmark_id>
mas-lab benchmark step show <benchmark_id> <step_id>
mas-lab benchmark step restart <benchmark_id> <step_id>
```

Examples:

```bash
# List steps in a benchmark
mas-lab benchmark step list cdf7f49b

# Show details of compute_metrics step
mas-lab benchmark step show cdf7f49b compute_metrics

# Rerun a failed step
mas-lab benchmark step restart cdf7f49b compute_metrics
```

#### `check` — Validate experiment

```bash
mas-lab check <experiment.yaml> [--verbose]
```

Validates experiment definition without running.

```bash
mas-lab check experiment.yaml -v
```

#### `check-run` — Dry-run with local scenario

```bash
mas-lab check-run <experiment.yaml> [--scenario <name>] [--flavour <name>]
```

Run a single scenario locally to verify setup.

```bash
mas-lab check-run experiment.yaml --scenario baseline --flavour local
```

#### `demo` — Interactive UI demo

```bash
mas-lab demo [use_case] [--port 8080]
```

Launch interactive demo for a lab use case.

```bash
mas-lab demo trip-planner
mas-lab demo trip-planner --port 8088
mas-lab demo  # list available use cases
```

---

## mas-ctl CLI

Multi-agent orchestration and topology management.

### Installation

```bash
pip install mas-ctl
# or
uv pip install mas-ctl
```

### Main Commands

#### `create` — Deploy a MAS

```bash
mas-ctl create <topology.yaml> [--namespace <name>]
```

Deploy a multi-agent system with given topology.

| Option | Type | Description |
| --- | --- | --- |
| `<topology.yaml>` | file | MAS topology definition |
| `--namespace` | string | Deployment namespace (default: `default`) |
| `--output` | format | Output format: `yaml`, `json` |
| `--dry-run` | flag | Show what would be deployed |

Examples:

```bash
# Deploy MAS
mas-ctl create topology.yaml

# Dry-run
mas-ctl create topology.yaml --dry-run

# Custom namespace
mas-ctl create topology.yaml --namespace production
```

#### `get` — List deployed MAS instances

```bash
mas-ctl get mas [--namespace <name>]
```

List all deployed multi-agent systems.

```bash
mas-ctl get mas
mas-ctl get mas --namespace production
```

#### `describe` — Show MAS details

```bash
mas-ctl describe mas <name> [--namespace <name>]
```

Show full details of a deployed MAS.

```bash
mas-ctl describe mas my-system
```

#### `logs` — View agent logs

```bash
mas-ctl logs <agent_name> [--namespace <name>] [--tail 50]
```

Stream agent logs.

```bash
mas-ctl logs coordinator-agent --tail 100
```

#### `exec` — Run command in agent

```bash
mas-ctl exec <agent_name> <command> [--namespace <name>]
```

Execute command in agent context.

```bash
mas-ctl exec searcher-agent "search('what is AI?')"
```

#### `delete` — Remove MAS

```bash
mas-ctl delete mas <name> [--namespace <name>]
```

Delete a deployed MAS instance.

```bash
mas-ctl delete mas my-system
```

#### `policy` — Manage policies

```bash
mas-ctl policy apply <policy.yaml> [--namespace <name>]
mas-ctl policy list [--namespace <name>]
mas-ctl policy delete <policy_name> [--namespace <name>]
```

Manage governance policies across agents.

```bash
mas-ctl policy apply governance.yaml
mas-ctl policy list
mas-ctl policy delete tool-allowlist
```

---

## Environment Variables

### API Keys

All tools read secrets from environment variables:

```bash
# OpenAI
export OPENAI_API_KEY="sk-..."

# Anthropic
export ANTHROPIC_API_KEY="sk-ant-..."

# Vertex AI (uses default credentials)
export GOOGLE_APPLICATION_CREDENTIALS="/path/to/credentials.json"

# Azure OpenAI
export AZURE_OPENAI_KEY="..."
export AZURE_OPENAI_ENDPOINT="https://..."
```

### Tool Configuration

```bash
# Agent runtime debug
export MAS_DEBUG=1
export MAS_LOG_LEVEL=debug

# Lab output
export MAS_LAB_OUTPUT_DIR="/path/to/results"

# MAS controller
export MAS_NAMESPACE=production
export MAS_CONTROLLER_URL=http://localhost:8080
```

---

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success |
| `1` | General error |
| `2` | Usage error (bad arguments) |
| `3` | Timeout |
| `4` | Not found |
| `5` | Validation failed |

---

## Examples & Workflows

### Run Agent in Batch Mode

```bash
for input in "What is AI?" "How do transformers work?" "Explain GANs"; do
  agent-runtime run-agent agent.yaml --input "$input" --format json >> results.jsonl
done
```

### Compare Models

```bash
mas-lab benchmark run experiment.yaml --flavour gpt4
mas-lab benchmark run experiment.yaml --flavour claude

# Later: compare results in Python
from mas.lab.labs import Lab
lab = Lab()
```

### Deploy and Monitor MAS

```bash
# Deploy system
mas-ctl create topology.yaml --namespace production

# Check deployment
mas-ctl get mas --namespace production

# View logs
mas-ctl logs coordinator-agent --namespace production --tail 100

# Delete when done
mas-ctl delete mas search-system --namespace production
```

For more details, see:

- [agent-runtime API Reference](../api-reference/agent-runtime-api.md)
- [mas-lab API Reference](../api-reference/mas-lab-api.md)
- [mas-ctl API Reference](../api-reference/mas-ctl-api.md)

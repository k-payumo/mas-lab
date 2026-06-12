# MAS Lab Workspace User Guide

This guide explains how to use the MAS Lab workspace as a composed distribution of runtime, orchestration, benchmarking, and extension libraries.

## Included libraries

- `mas-runtime`
- `mas-lab`
- `mas-ctl`
- `mas-library-standard`
- `mas-library-lab`

See full matrix: [docs/libraries.md](libraries.md).

Manifest reference (agents, MAS, experiments, pipelines, UI reconciliation):
[docs/manifests/README.md](manifests/README.md).

## OSS User Quickstart

Use this repo when you want the base OSS feature set only: runtime, ctl,
standard library, and lab core/bench.

### Docker (recommended for users)

```bash
cd docker && cp .env.example .env
docker compose up --build
```

Mount your project at `/workspace` and persistent data at `/data` via
`MAS_WORKSPACE_MOUNT` and `MAS_DATA_MOUNT` in `docker/.env`.
See [docker/README.md](../docker/README.md).

### From source (developers)

Recommended consumption model:

1. Install versioned OSS packages normally.
2. Use packaged sample apps through their canonical `pkg://` URIs.
3. Only switch to editable multi-package development when you are modifying the OSS code itself.

Typical install from a development checkout:

```bash
uv sync --all-packages

# Optional but recommended: avoid prefixing every command with `uv run`
export PATH="$PWD/.venv/bin:$PATH"

# Verify command resolution
mas-runtime --help >/dev/null
mas-ctl --help >/dev/null
mas-lab --help >/dev/null
```

Typical install from a package index:

```bash
uv pip install mas-lab
```

## Installation strategy

Use editable installs per package when developing:

```bash
uv pip install -e runtime -e lab -e ctl -e library-standard -e library-lab
```

## Sample Apps

Canonical packaged sample app URIs:

- `app: trip-planner  # resolves mas.yaml via mas.apps`
- `pkg://user_emulation_mas_statemachine/mas.yaml`

When you work from a source checkout, you can still use the source paths under
`ctl/examples/...`. The packaged URI is the stable identifier to show in labs
and shared documentation.

## Typical user workflow

1. Build or run an agent with runtime.
2. Orchestrate multi-agent setup with ctl.
3. Run experiments with lab.
4. Add standard/library-lab extensions as needed.

## Referencing apps from labs

When a lab needs to run an app, use one of these three patterns.

### 1. Packaged app via `pkg://`

This is the recommended approach for shared OSS samples and for any app you want
to distribute cleanly without committing inter-repo filesystem paths.

```yaml
mas:
  manifest: "app: trip-planner  # resolves mas.yaml via mas.apps"
  base_scenario: "baseline"
```

Why this is the default recommendation:

- installable through normal Python packaging
- no committed relative paths across repositories
- works the same in editable installs and built wheels
- closest to how a third-party user would consume a packaged app

Current packaged OSS samples shipped with `mas-ctl`:

- `app: trip-planner  # resolves mas.yaml via mas.apps`
- `pkg://user_emulation_mas_statemachine/mas.yaml`

### 2. Absolute path inside the current workspace

Use this for local development when the app lives in the same checkout but is
not packaged yet.

```yaml
mas:
  # Example only: workspace-local absolute path, intentionally anonymized.
  manifest: "/workspace/apps/trip-planner/mas.yaml"
  configs_dir: "/workspace/apps/trip-planner/overlays"
```

This is acceptable for local experiments, but should not be the clean shared
default in a committed OSS lab.

### 3. Symlink through a local library-like folder

Use this only for local composition when you want a workspace-owned alias to an
app that physically lives elsewhere.

```yaml
mas:
  manifest: "local-apps/trip-planner/mas.yaml"
```

Where `local-apps/trip-planner` is a symlink managed in your own workspace, for
example as part of a local library or a personal integration checkout.

This can be useful for iterative development, but it remains a local workspace
convenience, not the recommended distribution shape.

### Recommendation summary

- For committed reusable OSS examples: package the app and reference it with `pkg://`.
- For private workspace experiments: an absolute workspace path is fine.
- For personal composition tricks: a symlinked local library is acceptable, but local only.

## Minimal Lab Example (3 modes)

The examples below are intentionally minimal and differ only by the app
reference strategy.

### A. Packaged app (recommended)

```yaml
lab:
  name: "trip-planner-minimal"
  mas:
    manifest: "app: trip-planner  # resolves mas.yaml via mas.apps"
    base_scenario: "baseline"
```

### B. Absolute path in current workspace

```yaml
lab:
  name: "trip-planner-minimal"
  mas:
    # Example placeholder path for docs only.
    manifest: "/workspace/apps/trip-planner/mas.yaml"
    configs_dir: "/workspace/apps/trip-planner/overlays"
    base_scenario: "baseline"
```

### C. Symlinked local library alias

```yaml
lab:
  name: "trip-planner-minimal"
  mas:
    manifest: "local-apps/trip-planner/mas.yaml"
    base_scenario: "baseline"
```

For committed OSS labs, choose A. Keep B and C for local development and
personal workspace composition.

## Running Agents with Native Observability

When you run an agent with the `mas-runtime` command-line tool, you can enable native observability to see the runtime's internal state transitions:

```bash
# Basic agent run (no verbose output)
mas-runtime run-agent my-agent.yaml -q "Your question here"

# With INFO level observability (recommended for development)
mas-runtime run-agent my-agent.yaml -q "Your question here" -v

# With DEBUG level (includes manifest/init details)
mas-runtime run-agent my-agent.yaml -q "Your question here" -vv

# With full DEBUG (includes third-party library traces)
mas-runtime run-agent my-agent.yaml -q "Your question here" -vvv
```

### Example: Q&A Agent

```bash
cd mas-lab

# Run a simple Q&A agent with observability
mas-runtime run-agent agents/simple_qa_agent.yaml \
  -q "What is the capital of France?" -v
```

Expected output:

```
[simple_qa_agent] USER -> AGENT: What is the capital of France?
[simple_qa_agent] AGENT -> LLM [1/5]: What is the capital of France?

[simple_qa_agent] ⏱ pre_llm_call (3 machines):
[simple_qa_agent]   governance: → AgentState.IDLE
[simple_qa_agent]   observability: → AgentState.REASONING
[simple_qa_agent]   transformation: → TransformationState.DONE

[simple_qa_agent] LLM -> AGENT: The capital of France is Paris.

[simple_qa_agent] ⏱ post_llm_call (3 machines):
[simple_qa_agent]   governance: → AgentState.AUTHORIZATION
[simple_qa_agent]   observability: → AgentState.REASONING
[simple_qa_agent]   transformation: → TransformationState.DONE

[simple_qa_agent] AGENT -> USER: The capital of France is Paris.
The capital of France is Paris.
```

The state transitions show the runtime's internal governance, observability, and transformation machine states at key execution checkpoints.

For more details on the runtime's internal architecture, see [runtime-architecture.md](runtime-architecture.md).

- Per-library user guides listed in [docs/libraries.md](libraries.md)
- Runtime docs hub: [runtime/docs/index.md](../runtime/docs/index.md)
- Lab docs hub: [lab/docs/index.md](../lab/docs/index.md)
- Lab quickstart: [lab/docs/labs-quickstart.md](../lab/docs/labs-quickstart.md)

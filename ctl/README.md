# mas-ctl

> Multi-agent system orchestration with a library core and a thin CLI wrapper.

---

## Objective

`mas-ctl` manages the lifecycle of multi-agent systems described by declarative
**MAS manifests** (`mas.yaml`). It resolves agent topologies, applies deployment
flavours, runs workflows, and enforces system-wide policies.

It is the orchestration layer in the MAS Framework stack:

```
agent-runtime  ←  single agent : contracts + plugins + hooks
mas-ctl        ←  multi-agent  : topology + lifecycle + policies
mas-lab        ←  evaluation   : benchmarks + demo UI
```

---

## Install

```bash
uv pip install -e mas-ctl
```

---

## Quickstart

```bash
# Run a MAS — prompts for input on stdin
# Trip-planner lives in library-samples (mas.apps registry)
mas-ctl run-mas library-samples/apps/trip-planner/mas.yaml \
  --flavour local

# Run with an explicit prompt and scenario
mas-ctl run-mas mas.yaml \
  --scenario baseline \
  --prompt "Plan a 3-day trip to Paris" \
  --flavour local
```

---

## Key concepts

### MAS manifest (`mas.yaml`)

Declares the multi-agent application: agents, workflow, and metadata.

```yaml
api_version: mas/v1
kind: MAS
metadata:
  name: trip-planner
  version: 1.0.0
spec:
  agents:
    - name: orchestrator
      manifest: agents/orchestrator.yaml
    - name: transport
      manifest: agents/transport.yaml
  workflow: workflows/default.yaml
```

### Flavour

Selects the runtime environment (model, endpoint, API key reference). Separates
**secret names** from non-secret configuration.

Flavours are bundled in `library-standard` and resolved by name:
`local` (OpenAI-compatible), `mock` (offline, no LLM calls), `grpc` (distributed).

### Scenario

A named overlay applied on top of the base manifest. Useful for testing different
configurations of the same MAS without duplicating manifests.

```bash
mas-ctl run-mas mas.yaml --scenario baseline
mas-ctl run-mas mas.yaml --scenario stress-test
```

### Workflow / topology

Specifies the agent graph topology (single agent, 2-agent pipeline, 4-agent mesh, …).
Defined in `workflows/*.yaml` and referenced from `mas.yaml`.

---

## CLI reference

| Command | What it does |
|---------|-------------|
| `mas-ctl run-mas MANIFEST` | Run a MAS from a manifest (or `mas.yaml` in cwd) |
| `mas-ctl run-mas ... --scenario NAME` | Apply a named scenario overlay |
| `mas-ctl run-mas ... --flavour NAME_OR_PATH` | Select deployment flavour |
| `mas-ctl run-mas ... --env FILE` | Load a `.env` file for secrets |
| `mas-ctl flavour list` | List available flavours |
| `mas-ctl flavour show NAME` | Show flavour contents |
| `mas-ctl contracts show [MANIFEST]` | Show the generic runtime contract catalog |
| `mas-ctl contracts effective [MANIFEST]` | Show the effective MAS view derived from workflow, flavour, and infra |
| `mas-ctl secrets list` | List referenced `*_env` secret names |
| `mas-ctl benchmark ...` | Manage benchmark runs and trace artefacts |
| `mas-ctl bench ...` | Trajectory visualization and benchmarking analysis |
| `mas-ctl infra ...` | Inspect infrastructure bundle YAML files |

---

## Design philosophy

1. **Declarative over imperative.** The MAS topology, agent assignments, and policies
   are expressed in YAML manifests — not in code.
2. **Secrets separated from config.** Only secret *names* appear in manifests
   (`api_key_env: OPENAI_API_KEY`). Values come from environment variables at runtime.
3. **Composable flavours.** Any flavour can be swapped without touching application
   code — switch from `local` to cloud by changing one flag.
4. **Thin CLI over library code.** Command modules call reusable library logic;
  orchestration does not live in click handlers.
5. **Scenarios for testing.** Overlay-based scenarios allow testing multiple
  configurations of the same application without duplication.

---

## Tutorials

See **[docs/tutorials/README.md](docs/tutorials/README.md)** for the full learning path.

| # | Tutorial | Key concept |
|---|---------|-------------|
| 01 | [Compose your first MAS](docs/tutorials/01-first-mas.md) | `kind: MAS` manifest · `mas-ctl run-mas` |
| 02 | [Trip Planner walkthrough](docs/tutorials/02-trip-planner.md) | 6-agent pipeline · scenarios |
| 03 | [Flavours & overlays](docs/tutorials/03-flavours-and-overlays.md) | Swap environments without editing manifests |
| 04 | [Run a benchmark](docs/tutorials/04-benchmark.md) | `mas-experiment.yaml` · batch runs |

## Examples

| Example | Description |
|---------|-------------|
| [examples/trip-planner/](examples/trip-planner/) | Trip planner (6-agent pipeline) — manifests, flavours, scenarios |
| [examples/compose-a-mas/](examples/compose-a-mas/) | Minimal MAS composition walkthrough |
| [examples/user-emulation-mas-statemachine/](examples/user-emulation-mas-statemachine/) | State machine–driven user emulation |
| [flavours/local.yaml](flavours/local.yaml) | Local flavour (OpenAI-compatible) |
| [flavours/mock.yaml](flavours/mock.yaml) | Mock flavour (no LLM calls) |

For canonical running applications, see
[`cognitive-mas/examples/`](../cognitive-mas/examples/).

---

## Documentation

| Document | What it covers |
|----------|---------------|
| [docs/user-guide.md](docs/user-guide.md) | Operational guide for running and configuring MAS orchestration |
| [docs/developer-guide.md](docs/developer-guide.md) | Extension workflow for manifests, topology, and policy logic |
| [../docs/libraries.md](../docs/libraries.md) | Cross-library documentation matrix |

| Document | What it covers |
|----------|---------------|
| [docs/manifests/mas-manifest-reference.md](../docs/manifests/mas-manifest-reference.md) | Full `mas.yaml` / `agent.yaml` / `workflow.yaml` format reference |
| [src/mas/ctl/README.md](src/mas/ctl/README.md) | Package structure and library entry points |
| [library/README.md](library/) | Shared agent library fragments |
| [../docs/data-management.md](../docs/data-management.md) | Where run artifacts land, Manifold telemetry, data packaging and distribution |

---

## Related packages

| Package | Role |
|---------|------|
| [`agent-runtime/`](../agent-runtime/) | Core runtime (contracts, plugins, hooks) |
| [`mas-lab/`](../mas-lab/) | Benchmarking, evaluation, and demo UI |
| [`cognitive-mas/`](../cognitive-mas/) | Canonical MAS applications |

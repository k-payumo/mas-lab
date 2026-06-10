# MAS Lab Controller Roadmap

This document tracks the controller architecture through Phase 4.

## Platform layers

| Layer | Package | Role |
|-------|---------|------|
| Spec | `mas-runtime` | Manifests, schemas |
| Runtime | `mas-runtime` | Agent execution |
| Control | `mas-ctl` | MAS deployment orchestration |
| Lab | `mas-lab` + components | Experiments, ApplicationRunner, controller |

## Packages

| Package | Path | Ships |
|---------|------|-------|
| `mas-lab-core` | `lab/components/core` | ApplicationRunner protocol + registry |
| `mas-lab-controller` | `lab/components/controller` | Daemon, workers, HTTP, ManifestStore |
| `mas-lab-bench` | `lab/components/bench` | Benchmark engine (depends on core) |
| `mas-lab` | `lab` | CLI umbrella |
| `library-lab-*` | e.g. `library-eval` | Optional lab extensions via entry points |

## CLI

```bash
mas-lab control start|stop|status    # daemon lifecycle
mas-lab worker list|show|cancel|follow
mas-lab benchmark run EXP.yaml       # submit via daemon; poll + stream stdout/stderr until done
mas-lab benchmark run EXP.yaml -b    # submit via daemon; print worker id and exit
mas-lab serve                        # foreground controller + HTTP (UI on :9000)
```

## Backward compatibility

- **`mas-lab benchmark run`** always submits via the controller daemon. Without `-b`, the CLI REST-polls the worker and streams captured stdout/stderr (same job model as mas-lab-ui). With `-b`, returns the worker id immediately.
- All existing benchmark subcommands (`list`, `show`, `export`, `pipeline`, …) unchanged.
- `RunnerProtocol` / `RunnerRegistry` in bench re-export from core.

## Phase status

| Phase | Status | Notes |
|-------|--------|-------|
| 0 ApplicationRunner in core | Done | `mas.lab.runners`, bench entry point `mas` |
| 1 Controller daemon + CLI | Done | Unix socket, `control`, `worker` |
| 2 Manifest store + HTTP | Done | `/api/libraries/*`, jobs, CRUD |
| 3 Benchmark `-b`, serve | Done | Background workers; serve → controller |
| 4 Packaging | Done | Workspace member, CLI entry point |

## PR #5 integration (cisco-eti/mas-lab `first-run-fix`)

PR #5 added a standalone `api_server.py` (~1797 lines). This is integrated as:

| PR #5 artifact | OSS location |
|----------------|--------------|
| `api_server.py` | `lab/components/controller/src/mas/lab/controller/fastapi_app.py` |
| Root `api_server.py` shim | `api_server.py` → re-exports `fastapi_app.app` |
| `schemas/*.json` (editor subset) | `mas-lab-core` + `mas-lab-bench` packages; exposed via `GET /api/schemas` |
| `pipeline-step-types-*.json` | `lab/components/controller/.../schemas/` (controller-local) |

Route parity: 53 PR routes vs 49 OSS routes (OSS adds `/api/health`; PR used `/health` only).

**Tests:** 89 controller tests + 23 FastAPI route tests; **94%** coverage on core controller + runners (90% gate). Full suite: **858 passed**.

**UI:** mas-lab-ui has no unit/e2e test script — validated via FastAPI TestClient contract tests (`test_ui_contract_routes`) and live smoke against running daemon.

## UI

Point **mas-lab-ui** at `VITE_API_BASE_URL=http://localhost:9000` with controller running.
Manifest schemas: `GET /api/schemas` (from `mas-runtime`, `mas-lab-bench`, `mas-lab-core` — no sync script).
Job polling is REST today; WebSocket/SSE streams are planned for live pipeline/benchmark output.

## Optional extensions

Register additional ApplicationRunner backends:

```toml
[project.entry-points."mas.lab.runners"]
langgraph = "library_lab_langgraph.runners:LangGraphApplicationRunner"
```

Register lab CLI components:

```toml
[project.entry-points."mas.lab.cli.components"]
eval = "mas.library.eval.cli:EvalCliComponent"
```

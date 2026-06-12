# Manifests

MAS Lab is configured through **YAML manifests** composed at several layers: runtime
execution (agents, topology, resources), lab experimentation (benchmarks, datasets,
pipelines), and optional UI editing. This hub is the **reference index**; tutorials and
how-to guides link here instead of duplicating field lists.

---

## Conceptual model

Manifests describe **what runs**, **how it is wired**, and **what varies** across
experiments. The runtime executes a product of Mealy machines (one per agent) under a
workflow topology; manifests declare the state space inputs (design patterns, plugins,
tools, context) and the channels between machines.

```text
                    ┌─────────────────────────────────────────┐
                    │  Experiment (lab)                        │
                    │  application → scenario → test → run     │
                    │  + dataset inputs + pre/post pipelines   │
                    └──────────────────┬──────────────────────┘
                                       │ selects / patches
                    ┌──────────────────▼──────────────────────┐
                    │  MAS manifest (runtime)                  │
                    │  agency + workflow + transport           │
                    └──────────────────┬──────────────────────┘
           ┌───────────────────────────┼───────────────────────────┐
           │                           │                           │
    ┌──────▼──────┐            ┌───────▼───────┐           ┌───────▼───────┐
    │ Agent (×N)  │            │ Flavour       │           │ Infra bundle  │
    │ design loop │            │ comm protocol │           │ LLM, tools,   │
    │ tools/skills│            │ observability │           │ OTel, KG, MCP │
    │ plugins     │            │ tool policy   │           │ storage       │
    └──────┬──────┘            └───────────────┘           └───────────────┘
           │
    ┌──────▼──────┐
    │ Patch       │  symmetrical override on Agent / MAS / Flavour (partial or full)
    └─────────────┘
```

| Layer | Manifest kinds | Role in your model |
|-------|----------------|-------------------|
| **Application** | `MAS`, `Agent` | Design logic: design pattern (intra-agent Mealy), collaboration/delegation, workflow topology (inter-agent), models, skills, context sources, plugins that hook the trajectory |
| **Override** | `Patch` (overlay) | Same shapes as above; RFC 7396 merge patch on selected target (`MAS`, `Agent`, `Flavour`, or `any`) |
| **Deployment** | `Flavour` | Between app and infra: agent comm protocol (`local`, `grpc`, …), observability backends, tool/MCP policy, skills/RAG backend — **not** model endpoints |
| **Resources** | `infra/v1` (`InfraBundle`, `LLMProxy`, `ToolRegistry`, `MCPRegistry`, …) | LLM and tool providers, storage (OTel, KG connectors), communication endpoints |
| **Experiment** | `experiment:` | Metadata, execution modes, four lifecycle levels, evaluation, artifact declarations, pre/post pipelines per level |
| **Test inputs** | `Dataset` | Prompts, multi-turn, HITL, memory seeds, fixtures (tool params via patch `params`, etc.) |
| **Processing** | `pipeline:` and `kind: Pipeline` | DAG of steps; typed artifacts (streams in-process, serializable to files or infra) |

Deep dives that stay outside this hub (linked, not duplicated):

- [Overlays / patches](../overlays.md) — patch semantics, stacking, validation
- [Datasets](../dataset.md) — items, seeds, multi-turn, HITL
- [WorkflowContract](../workflow-contract.md) — orchestration vs design pattern
- [Runtime contract taxonomy](../../runtime/docs/dev/contracts/taxonomy.md) — capability / orchestration / governance

---

## Reference resolution: inline, `ref`, and `id`

Manifests may be **fully inline** or **split across files**. Resolution uses two conventions:

| Form | Example | Resolves via |
|------|---------|----------------|
| **Relative path (`ref`)** | `ref: ./agents/broker/agent.yaml` | Path relative to the referring manifest or lab root |
| **Logical id (`id` / name)** | `dataset.name: arborian-network`, `post: { id: analysis }` | Factory / registry: lab library, `mas.apps`, `mas.datasets`, pipeline library |
| **Library locator** | `@sre-skills/triage-protocol`, `app: trip-planner  # resolves mas.yaml via mas.apps` | Package and library search paths (`mas-workspace.yaml`, plugins) |
| **Plugin locator** | `design_pattern.ref: module://pkg.Class` | Runtime plugin registry |

Rule of thumb: **`ref` = file in the lab tree**; **`id` = name in a catalog** (datasets, pipelines, tool sets, scenarios).

---

## Originator packages

Schemas are owned by installable packages; the controller serves them at `GET /api/schemas/{id}`.

| Originator | Doc | Package path |
|------------|-----|--------------|
| **Runtime** (execution) | [runtime.md](runtime.md) | `mas-runtime` → `mas/runtime/manifest/schema/` |
| **Lab** (benchmarks) | [lab.md](lab.md) | `mas-lab-bench` → `mas/lab/manifests/schema/` |
| **Controller** (HTTP only) | — | `pipeline-step-types-*.json` (step catalog for UI) |

See also [manifest-schemas.md](../manifest-schemas.md) (package map and API ids).

---

## Per-manifest reference

### Runtime (`mas-runtime`)

| Manifest | `kind` / apiVersion | Reference |
|----------|---------------------|-----------|
| [Agent](agent.md) | `Agent` / `mas/v1` | Single-agent Mealy: design pattern, tools, skills, memory, plugins |
| [MAS](mas.md) | `MAS` / `mas/v1` | Topology, transport, agency, workflow |
| [Overlay](overlay.md) | `Overlay` / `mas/v1` | Overrides (overlays) |
| [Workflow](workflow.md) | `Workflow` / `workflow/v1` | Alternate topology document |
| [Flavour](flavour.md) | `Flavour` / `flavour/v1` | Protocol, observability, tool policy |
| [Infra](infra.md) | `infra/v1` | LLM proxy, bundles, MCP, tool registry |
| Tool family | `Tool`, `ToolBundle`, `PromptBundle` | [runtime.md](runtime.md#tool-family) |

### Lab (`mas-lab-bench`)

| Manifest | Top-level / kind | Reference |
|----------|----------------|-----------|
| [Experiment](experiment.md) | `experiment:` | Four levels, scenarios, runs, pipelines |
| [Dataset](dataset.md) | `Dataset` / `lab/v1` | [../dataset.md](../dataset.md) |
| [Pipeline](pipeline.md) | `pipeline:` vs `kind: Pipeline` | Step DAG, artifacts |

---

## Consistency review (schemas vs intent)

This section maps **your conceptual model** to **what exists today** and flags gaps.

### Agent & MAS — design logic and Mealy trajectory

| Intent | Schema / code status | Notes |
|--------|---------------------|-------|
| Design pattern (intra-agent loop) | **Present** — `spec.design_pattern` on Agent | `type` or `ref`; `params` (e.g. `max_steps`) |
| Inter-agent topology | **Present** — MAS `spec.workflow` + `spec.agency` | `delegates_to`, `entry`, optional `workflow.plugin` |
| Delegation engine | **Present** — Agent `spec.collaboration` | Separates topology (MAS) from decision engine (agent) |
| Context assembly | **Present** — `context`, `context_manager`, `skills` | Context facets vs `consult_skills` tool path |
| Model selection | **Present** — Agent `spec.models` | Correctly **not** in Flavour (separation enforced) |
| Contracts affecting trajectory | **Partial** — `spec.plugins[]` on Agent | Hook/governance plugins are manifest entries, not a first-class `contracts:` block; formal contracts also live in separate YAML ([mas-lab-core contracts](../../lab/components/core/README.md#contract-verification-framework)) |
| Communication channels | **Split** — MAS `spec.transport` vs Flavour `spec.agent_comm` | Overlap risk; MAS transport is thinner (`local`/`a2a`); flavour carries `protocol: local\|grpc\|hybrid` |

### Patch / overlay symmetry

| Intent | Status | Notes |
|--------|--------|-------|
| Override Agent or MAS fields | **Present** — `spec.patch` with `agents`, `workflow`, `design_pattern` | Merge semantics documented in [overlays.md](../overlays.md) |
| Override flavour / infra | **Partial** — `spec.target.kind` allows `Flavour` | Infra overrides typically via workspace or CLI `--infra-ref`, not patch |
| Kind name | **Aligned** | **Schema: `kind: Overlay`**. Legacy `kind: Patch` still accepted at load time |

### Flavour vs infra

| Intent | Status | Notes |
|--------|--------|-------|
| Governance / control plugins | **Partial** | Observability (`observability`, `telemetry`), tool policy (`tools.mcp_enabled`, `allowed`) in Flavour; **no dedicated `governance:` section** in flavour.schema.yaml — use Agent `plugins` or overlay `spec.patch` |
| Protocol selection | **Present** — Flavour `agent_comm` | Align with MAS `transport`; document precedence (CLI > flavour > mas) |
| Infra bundles | **Present** — `kind: InfraBundle` | `infra.schema.yaml` + Python (`infra_manifest.py`) |
| Resource providers | **Present** — `LLMProxy`, `ToolRegistry`, `MCPRegistry`, … | Paths via `infra_refs` on MAS / workspace, not flavour |

### Experiment four layers

| Level | Schema | Pre/post pipelines |
|-------|--------|-------------------|
| `application` | **Present** | `pre:` / `post:` lists |
| `scenario` | **Present** | same |
| `test` | **Present** | same |
| `run` | **Present** (+ `n_runs`) | same |

Matches your model. Deprecated shorthand: top-level `pipeline:` → use `application.post`.

### Dataset as global state input

| Intent | Status | Notes |
|--------|--------|-------|
| Prompt / id | **Present** | `spec.items[].prompt` |
| Multi-turn | **Present** | `turns` in schema; detail in [dataset.md](../dataset.md) |
| Memory seeds | **Documented** | Experiment- and item-level seeds in user doc; agent `memory_seed` in agent schema |
| HITL | **Present** | `turns[].role: hitl`, `hitl_responses` on dataset items |
| Tool fixtures | **Via patch** | `spec.patch.params` (e.g. `incident_fixture:`) — not dataset-native yet |

### Pipelines and artifacts

| Intent | Status | Notes |
|--------|--------|-------|
| Step DAG | **Present** (both formats) | `depends_on`, cycle checks in controller |
| Typed artifacts | **Present** in experiment | `artifacts:` with types (`trace`, `knowledge_graph`, …) |
| Stream vs serialize | **Documented** | `inputs`/`outputs` on pipeline steps; schema descriptions + [PIPELINE_DESIGN.md](../../lab/components/bench/src/mas/lab/benchmark/PIPELINE_DESIGN.md) |

---

## Reconciliation: outshift-open vs mas-lab-ui / PR #5 backend

| Topic | outshift-open (authoritative) | UI / legacy backend | Action |
|-------|------------------------------|---------------------|--------|
| Agent validation | `runtime/.../agent.schema.yaml` | UI bundles same YAML in `src/schemas/` | UI should fetch `GET /api/schemas/agent` (or depend on `mas-runtime` package data) |
| MAS validation | `runtime/.../mas.schema.yaml` | UI bundles YAML; unused `mas-manifest.schema.json` | Drop JSON or generate from YAML; use runtime YAML only |
| Overlay kind | `Overlay` | Overlay builder may omit `apiVersion` | Align UI save format with `kind: Overlay` + `apiVersion: mas/v1` |
| Pipeline library | `kind: Pipeline`, `apiVersion: mas/v1` | PipelineBuilder sometimes emits `api_version: pipeline/v1` | Normalize on `mas/v1` (schema accepts both aliases temporarily) |
| Experiment | `experiment:` root | UI CRUD via controller API | Already aligned at HTTP layer |
| Editor JSON (`agent-manifest.schema.json`) | **Removed from registry** | Copied in UI repo, **unused in TS** | UI fetches runtime YAML; delete bundled JSON when convenient |
| Dev docs | `runtime/docs/dev/schemas/agent-manifest.md` | — | **Redirect** to [agent.md](agent.md) + schema file |
| User overlays doc | `docs/overlays.md` | — | **Aligned** on `kind: Overlay` |

**No sync script.** Packages (`mas-runtime`, `mas-lab-bench`, `mas-lab-core`) ship schema files; controller resolves paths via `schema_registry.py`.

---

## UI consumption (recommended)

1. **Validation** — load `GET /api/schemas/agent` and `/mas` (YAML), compile with Ajv after YAML parse (as today).
2. **Forms** — drive fields from the same YAML (or TS types from `json2ts` on those files), not a parallel JSON subset.
3. **Pipelines** — `GET /api/pipeline-step-types` + `GET /api/schemas/pipeline`.
4. **Jobs** — poll `GET /api/jobs/{id}` today; subscribe to WebSocket/SSE when controller adds streams (same worker model).

---

## Related documentation

| Audience | Start here |
|----------|------------|
| Define an agent | [Tutorial 01](../tutorials/01-building-an-agent/README.md) → [agent.md](agent.md) |
| Define a MAS | [Tutorial 02](../tutorials/02-creating-a-mas/README.md) → [mas.md](mas.md) |
| Run experiments | [Tutorial 03](../tutorials/03-experiments-and-analysis/README.md) → [experiment.md](experiment.md) |
| Deploy / flavours | [runtime tutorial 05](../../runtime/docs/tutorials/05-flavours.md) → [flavour.md](flavour.md) |
| Controller + UI | [controller README](../../lab/components/controller/README.md) |

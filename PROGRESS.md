# Code Review Progress — outshift-open/mas-lab

**Goal**: Exhaustive code review for clean OSS release and production deployment.

**Principles**:
- Unify and consolidate — no duplication, minimal code
- Preserve formal theory: Mealy machines, bisimulation, phase contracts, design patterns
- Remove dead code, legacy shims, backwards-compat hacks
- Move a2a / SLIM / MCP transport implementations → cisco-eti (only abstract contracts stay here)
- All YAML schemas: minimal, strict, no optional noise
- No bugs, no TODOs left in production paths

**Legend**: `[ ]` not started · `[~]` in progress · `[x]` done · `[M]` move to cisco-eti · `[D]` dead code / delete · `[T]` theory / formal model · `[C]` contract / interface · `[P]` plugin implementation · `[S]` schema

---

## Layer Architecture (reference)

```
L1 — Mealy Machine Core (kernel)         runtime/core/mealy_machine.py
L2 — Hook Plane & Plugin Registry        runtime/core/hook_plane.py  runtime/core/plugin_registry.py
L3 — Design Pattern Phase Machines       runtime/contracts/dp_*.py  library-standard/plugins/design_patterns/
L4 — Governance & Coordination           library-standard/plugins/governance/
L5 — Transport & Surface                 library-standard/plugins/transport/  [SLIM/A2A → cisco-eti]
L6 — Lab / Evaluation Infrastructure    lab/  library-eval/  library-lab/
```

---

## Package: `runtime/`

### `runtime/src/mas/runtime/` — root

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [ ] | |
| `__main__.py` | [ ] | |
| `cli.py` | [ ] | |
| `config.py` | [ ] | |
| `control.py` | [ ] | |
| `control_protocol.py` | [ ] | |
| `dispatch.py` | [ ] | |
| `logging_setup.py` | [x] | slimrpc logger stubs removed |
| `observability_setup.py` | [ ] | |
| `overlay.py` | [ ] | |
| `package_refs.py` | [ ] | |
| `progress.py` | [ ] | |
| `prompt_manager.py` | [ ] | |
| `run_artifact.py` | [ ] | |
| `run_session.py` | [ ] | |
| `runtime.py` | [ ] | main entrypoint — audit plugin loading, session lifecycle |
| `secrets.py` | [ ] | |
| `stats_registry.py` | [ ] | |
| `structured_logging.py` | [ ] | |
| `workspace_config.py` | [ ] | |

### `runtime/core/`

| File | Status | Notes |
|------|--------|-------|
| `base_agent.py` | [ ] | [T] agent lifecycle, hooks |
| `hook_plane.py` | [ ] | [T][C] core hook dispatch — L2 kernel |
| `hooks.py` | [x] | a2a ref in AgentCommunicationEvent.message_type cleaned |
| `input_format.py` | [ ] | [C] normalize input formats |
| `main_loop.py` | [x] | A2A deployment mode comment cleaned; core logic sound |
| `mealy_composition.py` | [x] | ParallelMealyComposer + ProductMealyComposer — clean and correct |
| `mealy_machine.py` | [x] | [T] Complete formal model — transitions, traces, policy proofs, DOT export; no issues |
| `plugin_registry.py` | [ ] | [C] plugin discovery and priority ordering |
| `state_machine.py` | [ ] | [T] state machine mixin |

### `runtime/contracts/`

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [x] | A2AAgentDelegate removed from exports; transport description cleaned |
| `agent_state.py` | [ ] | [T] |
| `base.py` | [ ] | [C] root contract ABC |
| `budget_contract.py` | [ ] | [C] |
| `chat_contract.py` | [ ] | [C] |
| `cm_factory.py` | [ ] | context manager factory |
| `content_types.py` | [ ] | [C] |
| `context_contract.py` | [x] | 'Design alignment with A2A' heading removed; structured part model cleaned |
| `context_facet.py` | [ ] | [C][T] |
| `context_manager_contract.py` | [ ] | [C] |
| `context_source_contract.py` | [ ] | [C] |
| `control_contract.py` | [ ] | [C] |
| `coordination_contract.py` | [ ] | [C] |
| `delegation_contract.py` | [x] | A2AAgentDelegate removed; LocalAgentDelegate and abstract DelegationContract kept |
| `dp_bisimulation.py` | [ ] | [T] **HK bisimilarity** — Hopcroft-Karp, language equivalence |
| `dp_contract.py` | [ ] | [T][C] DPPhase enum + DesignPattern ABC |
| `dp_factory.py` | [ ] | [C] DP registry + liveness check at registration |
| `dp_phase_machine.py` | [ ] | [T] phase automaton, ValidatedDP, DOT export |
| `eval_contract.py` | [ ] | [C] |
| `execution_session.py` | [ ] | [C] |
| `execution_session_contract.py` | [ ] | [C] |
| `gateway_contract.py` | [ ] | [C] |
| `memory_contract.py` | [x] | MCPPlugin impl example replaced with InMemoryProvider |
| `message_contract.py` | [x] | Rewritten as minimal abstract contract — A2A hooks removed |
| `mixins.py` | [ ] | |
| `model_contract.py` | [ ] | [C] |
| `obs_event.py` | [ ] | [C] observability event contract |
| `observability_contract.py` | [ ] | [C] |
| `plugin_factory.py` | [ ] | [C] |
| `prompt_contract.py` | [x] | MCPPlugin impl example removed |
| `recorder_contract.py` | [ ] | [C] |
| `routing_contract.py` | [ ] | [C] |
| `sandbox_contract.py` | [ ] | [C] |
| `sensor_contract.py` | [ ] | [C] |
| `session_contract.py` | [ ] | [C] |
| `shared_context_contract.py` | [ ] | [C] |
| `surface_contract.py` | [x] | A2A surface type removed; generalized to HTTP/WebSocket |
| `tbac_contract.py` | [ ] | [C] tool-based access control |
| `tool_contract.py` | [x] | MCP-specific docstring examples removed; to_tool_spec generalized |
| `transport_contract.py` | [x] | Module docstring cleaned; MessageType enum renamed; InMemoryTransport kept |
| `workflow_contract.py` | [ ] | [C] |

### `runtime/manifest/`

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [ ] | |
| `agent_manifest.py` | [x] | as_a2a_agent_card → as_agent_card; A2A refs in docstrings cleaned |
| `bundle_loader.py` | [ ] | |
| `composition.py` | [ ] | |
| `contract.py` | [ ] | |
| `flavour_manifest.py` | [ ] | [S] audit slim/transport refs |
| `infra_manifest.py` | [ ] | [S] audit slim service refs |
| `mas_manifest.py` | [ ] | [S] |
| `patch_manifest.py` | [ ] | |
| `validator.py` | [ ] | |
| `workflow.py` | [ ] | |
| `schema/agent.py` | [ ] | [S] |
| `schema/agent.schema.yaml` | [ ] | [S] minimize — remove a2a/mcp fields |
| `schema/flavour.schema.yaml` | [ ] | [S] minimize |
| `schema/infra.schema.yaml` | [ ] | [S] minimize |
| `schema/mas.schema.yaml` | [ ] | [S] minimize |
| `schema/overlay.py` | [ ] | [S] |
| `schema/tool.py` | [ ] | [S] |
| `schema/tool.schema.yaml` | [ ] | [S] minimize — remove mcp fields |
| `schema/tool_bundle.py` | [ ] | [S] |
| `schema/tool_bundle.schema.yaml` | [ ] | [S] |

### `runtime/execution/`

| File | Status | Notes |
|------|--------|-------|
| `executor.py` | [ ] | |
| `providers.py` | [ ] | |

### `runtime/assembly/`

| File | Status | Notes |
|------|--------|-------|
| `contract_binders.py` | [ ] | audit a2a/mcp binder refs |

### `runtime/api/`

| File | Status | Notes |
|------|--------|-------|
| `client.py` | [ ] | |

### `runtime/legacy/`

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [x] | DELETED |
| `mock_llm.py` | [x] | DELETED (was re-export shim for library-standard mock_llm) |
- [x] `runtime/src/mas/runtime/builder.py` — DELETED (dead duplicate of assembly/builder.py)

### `runtime/plugins/`

| File | Status | Notes |
|------|--------|-------|
| `fault_injection_plugin.py` | [ ] | lab-only — audit if belongs in runtime or lab |

### `runtime/tools/`

| File | Status | Notes |
|------|--------|-------|
| `calculator_tool.py` | [ ] | |
| `datetime_tool.py` | [ ] | |
| `file_ops_tool.py` | [ ] | |
| `http_tool.py` | [ ] | |
| `json_tool.py` | [ ] | |
| `memory_search_tool.py` | [ ] | |
| `shell_tool.py` | [ ] | |
| `text_tool.py` | [ ] | |

---

## Package: `library-standard/`

### `library-standard/src/mas/library/standard/` — root

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [ ] | |
| `mock_llm.py` | [ ] | consolidate with runtime/legacy/mock_llm.py |
| `ui_feed.py` | [ ] | |

### `library-standard/plugins/` — core

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [ ] | audit a2a/mcp/slim exports |
| `config_patch.py` | [ ] | |
| `control_plugin.py` | [ ] | |
| `core_plugins.py` | [ ] | large — audit for consolidation |
| `few_shot_plugin.py` | [ ] | |
| `file_prompt_provider.py` | [ ] | audit mcp refs |
| `infra_backend_plugin.py` | [ ] | audit slim/a2a backend refs [M] |
| `oasf_plugin.py` | [ ] | |
| `petri_net.py` | [ ] | [T] Petri net model — keep |
| `planning_plugin.py` | [ ] | |
| `plugin_http_server.py` | [ ] | |
| `resource_emulation_plugin.py` | [ ] | |
| `role_instructions_provider.py` | [ ] | |
| `routing_plugin.py` | [ ] | |
| `sandbox_executor.py` | [ ] | |
| `sandbox_plugin.py` | [ ] | |
| `subagent_registry.py` | [ ] | |
| `system_tools.py` | [ ] | |

### `library-standard/plugins/context/`

| File | Status | Notes |
|------|--------|-------|
| `assembler.py` | [ ] | large (999L) — heavy audit |
| `default.py` | [ ] | |
| `facet_provider.py` | [ ] | |
| `policy.py` | [ ] | |

### `library-standard/plugins/design_patterns/`

| File | Status | Notes |
|------|--------|-------|
| `dp_accumulator.py` | [ ] | [T][P] |
| `dp_cot.py` | [ ] | [T][P] Chain-of-Thought |
| `dp_cot_native.py` | [ ] | [T][P] native CoT — audit vs dp_cot duplication |
| `dp_event_loop.py` | [ ] | [T][P] |
| `dp_introspection.py` | [ ] | [T][P] |
| `dp_phase_tracing.py` | [ ] | [T][P] |
| `dp_plan_execute.py` | [ ] | [T][P] |
| `dp_react.py` | [ ] | [T][P] |
| `dp_society_of_thought.py` | [ ] | [T][P] |
| `dp_tree_of_thoughts.py` | [ ] | [T][P] |
| `dp_verifier.py` | [ ] | [T][P] |

### `library-standard/plugins/governance/`

| File | Status | Notes |
|------|--------|-------|
| `budget.py` | [ ] | |
| `circuit_breaker.py` | [ ] | |
| `guard_bundle.py` | [ ] | |
| `guardrail.py` | [ ] | |
| `hitl.py` | [ ] | |

### `library-standard/plugins/llm/`

| File | Status | Notes |
|------|--------|-------|
| `mock.py` | [ ] | audit vs mock_llm.py duplication |
| `openai.py` | [ ] | |

### `library-standard/plugins/memory/`

| File | Status | Notes |
|------|--------|-------|
| `_citations.py` | [ ] | |
| `_compactors.py` | [ ] | |
| `_file_watcher.py` | [ ] | |
| `_overflow.py` | [ ] | |
| `_persistence.py` | [ ] | |
| `_retrievers.py` | [ ] | |
| `_summarizers.py` | [ ] | |
| `_types.py` | [ ] | |
| `_workspace.py` | [ ] | |
| `mem_cache_pruner.py` | [ ] | |
| `memory_context_plugin.py` | [ ] | |
| `memory_letta.py` | [ ] | [M] letta-specific — move or gate |
| `memory_plugin.py` | [ ] | |
| `memory_provider_plugin.py` | [ ] | audit mcp/slim refs |
| `memory_semantic.py` | [ ] | |

### `library-standard/plugins/observability/`

| File | Status | Notes |
|------|--------|-------|
| `exporters.py` | [ ] | |
| `middleware.py` | [ ] | |
| `native/plugin.py` | [ ] | large (1249L) — audit |
| `observe_sdk/plugin.py` | [ ] | large (1364L) — audit |
| `otel/__init__.py` | [ ] | |
| `otel/converter.py` | [ ] | large (901L) — recently updated |
| `otel/plugin.py` | [ ] | large (722L) — recently updated |
| `recorder.py` | [ ] | |
| `lib/observability/otel/compare.py` | [ ] | |
| `lib/observability/otel/converter.py` | [ ] | recently updated |

### `library-standard/plugins/skills/`

| File | Status | Notes |
|------|--------|-------|
| `eligibility.py` | [ ] | |
| `plugin.py` | [ ] | large (791L) — audit |
| `tool_policy.py` | [ ] | |

### `library-standard/plugins/surface/`

| File | Status | Notes |
|------|--------|-------|
| `cli.py` | [ ] | |
| `websocket.py` | [ ] | |

### `library-standard/plugins/tools/`

| File | Status | Notes |
|------|--------|-------|
| `agent_provider.py` | [ ] | |
| `controller.py` | [ ] | |
| `delegate.py` | [ ] | audit a2a/slim delegate refs [M] |
| `generic_delegation.py` | [ ] | audit [M] |
| `local_provider.py` | [ ] | |
| `policy_stack.py` | [ ] | |
| `provider_plugin.py` | [ ] | audit mcp tool provider refs [M] |
| `send_to_caller.py` | [ ] | |
| `web_search.py` | [ ] | |

### `library-standard/plugins/transport/`

| File | Status | Notes |
|------|--------|-------|
| `gateway.py` | [ ] | [M] SLIM gateway → cisco-eti |
| `grpc.py` | [ ] | [M] gRPC transport → cisco-eti |
| `local.py` | [ ] | keep — in-process transport; remove SLIM docstring |

### `library-standard/tools/`

| File | Status | Notes |
|------|--------|-------|
| `get_attractions_tool.py` | [ ] | sample — belongs in library-samples |
| `get_schedule_tool.py` | [ ] | sample — belongs in library-samples |
| `standard/filesystem.py` | [ ] | |
| `standard/git.py` | [ ] | |
| `standard/shell.py` | [ ] | |
| `verify_fact_tool.py` | [ ] | sample — belongs in library-samples |
| `web_search_tool.py` | [ ] | |

### `library-standard/flavours/`

| File | Status | Notes |
|------|--------|-------|
| `grpc.yaml` | [ ] | [M] gRPC flavour → cisco-eti |
| `local-benchmark.yaml` | [ ] | |
| `local.yaml` | [ ] | |
| `mock.yaml` | [ ] | |

### `library-standard/lib/observability/otel/`

| File | Status | Notes |
|------|--------|-------|
| `compare.py` | [ ] | |
| `converter.py` | [ ] | recently updated — verify consolidation with plugins/observability/otel/converter.py |

---

## Package: `lab/`

### `lab/src/mas/lab/` — core lab CLI

| File | Status | Notes |
|------|--------|-------|
| `_cli_legacy.py` | [D] | legacy CLI shim — delete |
| `artifacts.py` | [ ] | |
| `benchmark/runner_protocol.py` | [ ] | |
| `benchmark/runner_registry.py` | [ ] | |
| `cli.py` | [ ] | |
| `cli/__init__.py` | [ ] | audit mcp command registration |
| `cli/commands/mcp.py` | [M] | MCP commands → cisco-eti |
| `cli/extensions.py` | [ ] | |
| `cli_benchmark.py` | [D] | legacy monolith — audit for deletion |
| `cli_demo.py` | [ ] | |
| `components/__init__.py` | [ ] | |
| `components/benchmark_runner.py` | [ ] | |
| `components/demo_orchestrator.py` | [ ] | audit mcp/a2a refs |
| `components/mas_controller.py` | [ ] | |
| `connections.py` | [ ] | |
| `dataset/extractor.py` | [ ] | |
| `emulation_resolver.py` | [ ] | |
| `eval/__init__.py` | [ ] | |
| `eval/evaluator.py` | [ ] | |
| `eval_ioc_runner.py` | [ ] | |
| `evaluation/__init__.py` | [ ] | |
| `evaluation/eval_contract.py` | [ ] | |
| `evaluation/events.py` | [ ] | |
| `evaluation/obs_event.py` | [ ] | |
| `lab/config.py` | [ ] | |
| `mcp_server.py` | [M] | MCP server → cisco-eti |
| `paths.py` | [ ] | |
| `pipe.py` | [ ] | |
| `processor.py` | [ ] | |
| `studio/__init__.py` | [ ] | |
| `studio/server.py` | [ ] | |
| `telemetry/__init__.py` | [ ] | |
| `telemetry/otlp_push.py` | [ ] | recently updated — verify |
| `tools/__init__.py` | [ ] | |
| `tools/experiment_designer_tools.py` | [ ] | |

### `lab/components/bench/` (benchmark engine)

| File | Status | Notes |
|------|--------|-------|
| `benchmark/analysis.py` | [ ] | |
| `benchmark/codecs/base.py` | [ ] | |
| `benchmark/codecs/otel_codecs.py` | [ ] | |
| `benchmark/codecs/registry.py` | [ ] | |
| `benchmark/dataset.py` | [ ] | |
| `benchmark/deduplication.py` | [ ] | |
| `benchmark/experiment.py` | [ ] | |
| `benchmark/lock.py` | [ ] | |
| `benchmark/metadata.py` | [ ] | |
| `benchmark/migrate.py` | [D] | migration shim — audit for deletion |
| `benchmark/otel_collector.py` | [ ] | |
| `benchmark/pipeline/` (old pipeline) | [D] | `pipeline/` is superseded by `pipelines/` — verify |
| `benchmark/pipelines/cache.py` | [ ] | |
| `benchmark/pipelines/cli.py` | [ ] | |
| `benchmark/pipelines/executor.py` | [ ] | |
| `benchmark/pipelines/pipeline.py` | [ ] | |
| `benchmark/pipelines/resolver.py` | [ ] | |
| `benchmark/pipelines/steps/analysis.py` | [ ] | |
| `benchmark/pipelines/steps/annotate_metrics.py` | [ ] | |
| `benchmark/pipelines/steps/compute_drift.py` | [ ] | |
| `benchmark/pipelines/steps/dataset.py` | [ ] | |
| `benchmark/pipelines/steps/deserialize.py` | [ ] | |
| `benchmark/pipelines/steps/embed.py` | [ ] | |
| `benchmark/pipelines/steps/embed_states.py` | [ ] | |
| `benchmark/pipelines/steps/eval_ioc.py` | [ ] | |
| `benchmark/pipelines/steps/eval_mce.py` | [ ] | |
| `benchmark/pipelines/steps/experiment.py` | [ ] | |
| `benchmark/pipelines/steps/export_otel.py` | [ ] | |
| `benchmark/pipelines/steps/extract_trajectories.py` | [ ] | |
| `benchmark/pipelines/steps/generate_dataset.py` | [ ] | |
| `benchmark/pipelines/steps/list_clickhouse_sessions.py` | [ ] | |
| `benchmark/pipelines/steps/metric.py` | [ ] | |
| `benchmark/pipelines/steps/plot.py` | [ ] | |
| `benchmark/pipelines/steps/plot_*.py` (6 files) | [ ] | |
| `benchmark/pipelines/steps/serialize.py` | [ ] | |
| `benchmark/pipelines/steps/to_impact_dataframe.py` | [ ] | |
| `benchmark/progress.py` | [ ] | |
| `benchmark/results.py` | [ ] | |
| `benchmark/run_manager.py` | [ ] | |
| `benchmark/runner.py` | [ ] | |
| `benchmark/runners/mas_runtime.py` | [ ] | |
| `benchmark/scenario_dedup.py` | [ ] | |
| `benchmark/scheduler.py` | [ ] | |
| `benchmark/service_manager.py` | [ ] | |
| `benchmark/state.py` | [ ] | |
| `benchmark/storage.py` | [ ] | |
| `benchmark/visualization.py` | [ ] | |
| `benchmark/worker.py` | [ ] | |
| `plots/` (all plot files) | [ ] | |
| `manifests/legacy/` | [D] | legacy manifest loaders — verify and delete |
| `manifests/loader.py` | [ ] | |
| `manifests/validator.py` | [ ] | |
| `manifests/versions.py` | [ ] | |

### `lab/components/eval/`

| File | Status | Notes |
|------|--------|-------|
| `eval/mce/runner.py` | [ ] | recently updated |
| (other eval files) | [ ] | |

### `lab/components/content/`, `core/`, `tutorial/`

| File | Status | Notes |
|------|--------|-------|
| all files | [ ] | audit for mcp/a2a refs |

---

## Package: `ctl/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/ctl/__init__.py` | [ ] | |
| `src/mas/ctl/_runner.py` | [ ] | |
| `src/mas/ctl/cli/__init__.py` | [ ] | |
| `src/mas/ctl/cli_config.py` | [ ] | |
| `src/mas/ctl/libs/__init__.py` | [ ] | |
| `src/trip_planner/__init__.py` | [ ] | |
| `src/user_emulation_mas_statemachine/__init__.py` | [ ] | |
| YAML manifests (trip_planner) | [ ] | |
| YAML manifests (user_emulation) | [ ] | |

---

## Package: `apps/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/apps/__init__.py` | [ ] | |
| `src/mas/apps/_registry.py` | [ ] | |
| `src/mas/registry.py` | [ ] | |
| `trip-planner/` YAMLs | [ ] | |

---

## Package: `library-samples/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/library/samples/apps.py` | [ ] | |
| `src/mas/library/samples/datasets.py` | [ ] | |
| `src/mas/library/samples/tools.py` | [ ] | |
| `apps/trip-planner/` | [ ] | consolidate with ctl/trip_planner |
| `apps/qa-agent/` | [ ] | |
| `tools/calculator/calc.py` | [ ] | |

---

## Package: `library-eval/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/library/eval/__init__.py` | [ ] | |
| (all tests) | [ ] | |

---

## Package: `library-lab/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/library/lab/__init__.py` | [ ] | |
| `src/mas/library/lab/plots.py` | [ ] | |

---

## Labs

| Path | Status | Notes |
|------|--------|-------|
| `labs/design-space.lab/` | [ ] | experiment YAML recently updated |
| `labs/extensions.lab/` | [ ] | |
| `labs/lifecycle-control.lab/` | [ ] | |
| `labs/results/` scripts | [ ] | |

---

## Examples & Docs

| Path | Status | Notes |
|------|--------|-------|
| `examples/sample-workspace/` | [ ] | |
| `docs/tutorials/` YAMLs | [ ] | audit mcp/slim refs in tool-providers.yaml |

---

## Scripts

| File | Status | Notes |
|------|--------|-------|
| `scripts/gen_docs.py` | [ ] | |
| `scripts/gen_trajectory_html.py` | [ ] | |
| `scripts/version_manager.py` | [ ] | |
| `demo_adversarial_metrics.py` | [D] | root-level script — move to scripts/ or delete |
| `test_adversarial_provider.py` | [D] | root-level test — move to library-eval/tests/ |

---

## Root-level config

| File | Status | Notes |
|------|--------|-------|
| `pyproject.toml` | [ ] | verify workspace member consistency |
| `Taskfile.yml` | [ ] | |
| `README.md` | [ ] | |
| `CHANGELOG.md` | [ ] | |
| `docs/` markdown | [ ] | |
| `infra/` | [ ] | |

---

## Move to cisco-eti checklist

These items contain SLIM / A2A / MCP protocol specifics that belong in the private repo:

- [x] `library-standard/plugins/transport/gateway.py` — actually LocalGateway (in-process) — OSS, stays
- [ ] `library-standard/plugins/transport/grpc.py` — gRPC transport
- [ ] `library-standard/flavours/grpc.yaml` — gRPC flavour
- [ ] `library-standard/plugins/infra_backend_plugin.py` — SLIM/A2A backend wiring
- [ ] `library-standard/plugins/tools/delegate.py` — A2A delegation
- [ ] `library-standard/plugins/tools/generic_delegation.py` — A2A generic delegate
- [ ] `library-standard/plugins/tools/provider_plugin.py` — MCP tool provider
- [ ] `library-standard/plugins/memory/memory_letta.py` — Letta memory backend
- [x] `lab/src/mas/lab/cli/commands/mcp.py` — **deleted** (cisco-eti library-ioa has equivalent)
- [x] `lab/src/mas/lab/mcp_server.py` — **deleted** (cisco-eti `ioa_mcp_bundle_server.py` is a superset)
- [x] `lab/src/mas/lab/components/mitm/a2a_mitm.py` — **deleted** (identical copy in cisco-eti mas-lab-demo)
- [x] `lab/src/mas/lab/components/mitm/mcp_mitm.py` — **deleted** (identical copy in cisco-eti mas-lab-demo)
- [x] `runtime/docs/instrumentation/{a2a,mcp}-mitm.md` — **deleted** (impl moved to cisco-eti)
- [ ] `runtime/src/mas/runtime/logging_setup.py` — slimrpc logger entries
- [ ] Remove `SLIMTransportPlugin` from `library-standard/library.yaml`

## Files retained in OSS (intentional)

- `runtime/src/mas/runtime/contracts/dp_bisimulation.py` — L3 architecture, re-exported from `contracts/__init__.py`, consumed by `dp_factory`, `dp_contract`, `dp_accumulator`, and tests. NOT experimental — it is the bisimulation kernel for DP equivalence.
- `runtime/src/mas/runtime/contracts/dp_phase_machine.py` — L3 architecture (ValidatedDP, GenericMealyMachine, builtin phase machines for accumulator/react/event_loop). Same rationale.
- `runtime/manifest/infra_manifest.py` `MCPServerSpec` / `mcp_servers` schema fields — these describe **external** MCP servers users may deploy; they are deployment-spec, not protocol code.

---

## Theoretical invariants to verify (cross-cutting)

- [ ] Every `DesignPattern` subclass implements `get_phase_machine()` → liveness checked at factory registration
- [ ] `MealyMachine` transition table is complete (no missing (state, input) pairs) for core states
- [ ] `DPBisimulation` is used in CI to verify DP version compatibility
- [ ] `ValidatedDP` wrapping is applied in `DPFactory` for all registered DPs
- [ ] All contracts are ABCs — no partial implementations in `contracts/`
- [ ] `plugin_registry` priority ordering is documented and tested
- [ ] No circular imports at module load (lazy imports only for cross-package)
- [ ] `obs_event` schema is consistent between `runtime/contracts/obs_event.py` and `evaluation/obs_event.py`
- [ ] Petri net encoding is consistent with phase machine transitions

---

*Last updated: 2026-06-03 | Reviewer: automated code review*

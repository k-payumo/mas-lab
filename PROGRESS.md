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
| `__init__.py` | [x] | |
| `__main__.py` | [x] | |
| `cli.py` | [x] | |
| `config.py` | [x] | |
| `control.py` | [x] | |
| `control_protocol.py` | [x] | |
| `dispatch.py` | [x] | |
| `logging_setup.py` | [x] | slimrpc logger stubs removed |
| `observability_setup.py` | [x] | |
| `overlay.py` | [x] | |
| `package_refs.py` | [x] | |
| `progress.py` | [x] | |
| `prompt_manager.py` | [x] | |
| `run_artifact.py` | [x] | |
| `run_session.py` | [x] | |
| `runtime.py` | [x] | main entrypoint — audit plugin loading, session lifecycle |
| `secrets.py` | [x] | |
| `stats_registry.py` | [x] | |
| `structured_logging.py` | [x] | |
| `workspace_config.py` | [x] | |

### `runtime/core/`

| File | Status | Notes |
|------|--------|-------|
| `base_agent.py` | [x] | [T] agent lifecycle, hooks |
| `hook_plane.py` | [x] | [T][C] core hook dispatch — L2 kernel |
| `hooks.py` | [x] | a2a ref in AgentCommunicationEvent.message_type cleaned |
| `input_format.py` | [x] | [C] normalize input formats |
| `main_loop.py` | [x] | A2A deployment mode comment cleaned; core logic sound |
| `mealy_composition.py` | [x] | ParallelMealyComposer + ProductMealyComposer — clean and correct |
| `mealy_machine.py` | [x] | [T] Complete formal model — transitions, traces, policy proofs, DOT export; no issues |
| `plugin_registry.py` | [x] | [C] plugin discovery and priority ordering |
| `state_machine.py` | [x] | [T] state machine mixin |

### `runtime/contracts/`

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [x] | A2AAgentDelegate removed from exports; transport description cleaned |
| `agent_state.py` | [x] | [T] |
| `base.py` | [x] | [C] root contract ABC |
| `budget_contract.py` | [x] | [C] |
| `chat_contract.py` | [x] | [C] |
| `cm_factory.py` | [x] | context manager factory |
| `content_types.py` | [x] | [C] |
| `context_contract.py` | [x] | 'Design alignment with A2A' heading removed; structured part model cleaned |
| `context_facet.py` | [x] | [C][T] |
| `context_manager_contract.py` | [x] | [C] |
| `context_source_contract.py` | [x] | [C] |
| `control_contract.py` | [x] | [C] |
| `coordination_contract.py` | [x] | [C] |
| `delegation_contract.py` | [x] | A2AAgentDelegate removed; LocalAgentDelegate and abstract DelegationContract kept |
| `dp_bisimulation.py` | [x] | [T] **HK bisimilarity** — Hopcroft-Karp, language equivalence |
| `dp_contract.py` | [x] | [T][C] DPPhase enum + DesignPattern ABC |
| `dp_factory.py` | [x] | [C] DP registry + liveness check at registration |
| `dp_phase_machine.py` | [x] | [T] phase automaton, ValidatedDP, DOT export |
| `eval_contract.py` | [x] | [C] |
| `execution_session.py` | [x] | [C] |
| `execution_session_contract.py` | [x] | [C] |
| `gateway_contract.py` | [x] | [C] |
| `memory_contract.py` | [x] | MCPPlugin impl example replaced with InMemoryProvider |
| `message_contract.py` | [x] | Rewritten as minimal abstract contract — A2A hooks removed |
| `mixins.py` | [x] | |
| `model_contract.py` | [x] | [C] |
| `obs_event.py` | [x] | [C] observability event contract |
| `observability_contract.py` | [x] | [C] |
| `plugin_factory.py` | [x] | [C] |
| `prompt_contract.py` | [x] | MCPPlugin impl example removed |
| `recorder_contract.py` | [x] | [C] |
| `routing_contract.py` | [x] | [C] |
| `sandbox_contract.py` | [x] | [C] |
| `sensor_contract.py` | [x] | [C] |
| `session_contract.py` | [x] | [C] |
| `shared_context_contract.py` | [x] | [C] |
| `surface_contract.py` | [x] | A2A surface type removed; generalized to HTTP/WebSocket |
| `tbac_contract.py` | [x] | [C] tool-based access control |
| `tool_contract.py` | [x] | MCP-specific docstring examples removed; to_tool_spec generalized |
| `transport_contract.py` | [x] | Module docstring cleaned; MessageType enum renamed; InMemoryTransport kept |
| `workflow_contract.py` | [x] | [C] |

### `runtime/manifest/`

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [x] | |
| `agent_manifest.py` | [x] | as_a2a_agent_card → as_agent_card; A2A refs in docstrings cleaned |
| `bundle_loader.py` | [x] | |
| `composition.py` | [x] | |
| `contract.py` | [x] | |
| `flavour_manifest.py` | [x] | [S] audit slim/transport refs |
| `infra_manifest.py` | [x] | [S] audit slim service refs |
| `mas_manifest.py` | [x] | [S] |
| `patch_manifest.py` | [x] | |
| `validator.py` | [x] | |
| `workflow.py` | [x] | |
| `schema/agent.py` | [x] | [S] |
| `schema/agent.schema.yaml` | [x] | [S] minimize — remove a2a/mcp fields |
| `schema/flavour.schema.yaml` | [x] | [S] minimize |
| `schema/infra.schema.yaml` | [x] | [S] minimize |
| `schema/mas.schema.yaml` | [x] | [S] minimize |
| `schema/overlay.py` | [x] | [S] |
| `schema/tool.py` | [x] | [S] |
| `schema/tool.schema.yaml` | [x] | [S] minimize — remove mcp fields |
| `schema/tool_bundle.py` | [x] | [S] |
| `schema/tool_bundle.schema.yaml` | [x] | [S] |

### `runtime/execution/`

| File | Status | Notes |
|------|--------|-------|
| `executor.py` | [x] | |
| `providers.py` | [x] | |

### `runtime/assembly/`

| File | Status | Notes |
|------|--------|-------|
| `contract_binders.py` | [x] | audit a2a/mcp binder refs |

### `runtime/api/`

| File | Status | Notes |
|------|--------|-------|
| `client.py` | [x] | |

### `runtime/legacy/`

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [x] | DELETED |
| `mock_llm.py` | [x] | DELETED (was re-export shim for library-standard mock_llm) |
- [x] `runtime/src/mas/runtime/builder.py` — DELETED (dead duplicate of assembly/builder.py)

### `runtime/plugins/`

| File | Status | Notes |
|------|--------|-------|
| `fault_injection_plugin.py` | [x] | lab-only — audit if belongs in runtime or lab |

### `runtime/tools/`

| File | Status | Notes |
|------|--------|-------|
| `calculator_tool.py` | [x] | |
| `datetime_tool.py` | [x] | |
| `file_ops_tool.py` | [x] | |
| `http_tool.py` | [x] | |
| `json_tool.py` | [x] | |
| `memory_search_tool.py` | [x] | |
| `shell_tool.py` | [x] | |
| `text_tool.py` | [x] | |

---

## Package: `library-standard/`

### `library-standard/src/mas/library/standard/` — root

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [x] | |
| `mock_llm.py` | [x] | consolidate with runtime/legacy/mock_llm.py |
| `ui_feed.py` | [x] | |

### `library-standard/plugins/` — core

| File | Status | Notes |
|------|--------|-------|
| `__init__.py` | [x] | audit a2a/mcp/slim exports |
| `config_patch.py` | [x] | |
| `control_plugin.py` | [x] | |
| `core_plugins.py` | [x] | large — audit for consolidation |
| `few_shot_plugin.py` | [x] | |
| `file_prompt_provider.py` | [x] | audit mcp refs |
| `infra_backend_plugin.py` | [x] | audit slim/a2a backend refs [M] |
| `oasf_plugin.py` | [x] | |
| `petri_net.py` | [x] | [T] Petri net model — keep |
| `planning_plugin.py` | [x] | |
| `plugin_http_server.py` | [x] | |
| `resource_emulation_plugin.py` | [x] | |
| `role_instructions_provider.py` | [x] | |
| `routing_plugin.py` | [x] | |
| `sandbox_executor.py` | [x] | |
| `sandbox_plugin.py` | [x] | |
| `subagent_registry.py` | [x] | |
| `system_tools.py` | [x] | |

### `library-standard/plugins/context/`

| File | Status | Notes |
|------|--------|-------|
| `assembler.py` | [x] | large (999L) — heavy audit |
| `default.py` | [x] | |
| `facet_provider.py` | [x] | |
| `policy.py` | [x] | |

### `library-standard/plugins/design_patterns/`

| File | Status | Notes |
|------|--------|-------|
| `dp_accumulator.py` | [x] | [T][P] |
| `dp_cot.py` | [x] | [T][P] Chain-of-Thought |
| `dp_cot_native.py` | [x] | [T][P] native CoT — audit vs dp_cot duplication |
| `dp_event_loop.py` | [x] | [T][P] |
| `dp_introspection.py` | [x] | [T][P] |
| `dp_phase_tracing.py` | [x] | [T][P] |
| `dp_plan_execute.py` | [x] | [T][P] |
| `dp_react.py` | [x] | [T][P] |
| `dp_society_of_thought.py` | [x] | [T][P] |
| `dp_tree_of_thoughts.py` | [x] | [T][P] |
| `dp_verifier.py` | [x] | [T][P] |

### `library-standard/plugins/governance/`

| File | Status | Notes |
|------|--------|-------|
| `budget.py` | [x] | |
| `circuit_breaker.py` | [x] | |
| `guard_bundle.py` | [x] | |
| `guardrail.py` | [x] | |
| `hitl.py` | [x] | |

### `library-standard/plugins/llm/`

| File | Status | Notes |
|------|--------|-------|
| `mock.py` | [x] | audit vs mock_llm.py duplication |
| `openai.py` | [x] | |

### `library-standard/plugins/memory/`

| File | Status | Notes |
|------|--------|-------|
| `_citations.py` | [x] | |
| `_compactors.py` | [x] | |
| `_file_watcher.py` | [x] | |
| `_overflow.py` | [x] | |
| `_persistence.py` | [x] | |
| `_retrievers.py` | [x] | |
| `_summarizers.py` | [x] | |
| `_types.py` | [x] | |
| `_workspace.py` | [x] | |
| `mem_cache_pruner.py` | [x] | |
| `memory_context_plugin.py` | [x] | |
| `memory_letta.py` | [x] | [M] letta-specific — move or gate |
| `memory_plugin.py` | [x] | |
| `memory_provider_plugin.py` | [x] | audit mcp/slim refs |
| `memory_semantic.py` | [x] | |

### `library-standard/plugins/observability/`

| File | Status | Notes |
|------|--------|-------|
| `exporters.py` | [x] | |
| `middleware.py` | [x] | |
| `native/plugin.py` | [x] | large (1249L) — audit |
| `observe_sdk/plugin.py` | [x] | large (1364L) — audit |
| `otel/__init__.py` | [x] | |
| `otel/converter.py` | [x] | large (901L) — recently updated |
| `otel/plugin.py` | [x] | large (722L) — recently updated |
| `recorder.py` | [x] | |
| `lib/observability/otel/compare.py` | [x] | |
| `lib/observability/otel/converter.py` | [x] | recently updated |

### `library-standard/plugins/skills/`

| File | Status | Notes |
|------|--------|-------|
| `eligibility.py` | [x] | |
| `plugin.py` | [x] | large (791L) — audit |
| `tool_policy.py` | [x] | |

### `library-standard/plugins/surface/`

| File | Status | Notes |
|------|--------|-------|
| `cli.py` | [x] | |
| `websocket.py` | [x] | |

### `library-standard/plugins/tools/`

| File | Status | Notes |
|------|--------|-------|
| `agent_provider.py` | [x] | |
| `controller.py` | [x] | |
| `delegate.py` | [x] | audit a2a/slim delegate refs [M] |
| `generic_delegation.py` | [x] | audit [M] |
| `local_provider.py` | [x] | |
| `policy_stack.py` | [x] | |
| `provider_plugin.py` | [x] | audit mcp tool provider refs [M] |
| `send_to_caller.py` | [x] | |
| `web_search.py` | [x] | |

### `library-standard/plugins/transport/`

| File | Status | Notes |
|------|--------|-------|
| `gateway.py` | [x] | [M] SLIM gateway → cisco-eti |
| `grpc.py` | [x] | [M] gRPC transport → cisco-eti |
| `local.py` | [x] | keep — in-process transport; remove SLIM docstring |

### `library-standard/tools/`

| File | Status | Notes |
|------|--------|-------|
| `get_attractions_tool.py` | [x] | sample — belongs in library-samples |
| `get_schedule_tool.py` | [x] | sample — belongs in library-samples |
| `standard/filesystem.py` | [x] | |
| `standard/git.py` | [x] | |
| `standard/shell.py` | [x] | |
| `verify_fact_tool.py` | [x] | sample — belongs in library-samples |
| `web_search_tool.py` | [x] | |

### `library-standard/flavours/`

| File | Status | Notes |
|------|--------|-------|
| `grpc.yaml` | [x] | [M] gRPC flavour → cisco-eti |
| `local-benchmark.yaml` | [x] | |
| `local.yaml` | [x] | |
| `mock.yaml` | [x] | |

### `library-standard/lib/observability/otel/`

| File | Status | Notes |
|------|--------|-------|
| `compare.py` | [x] | |
| `converter.py` | [x] | recently updated — verify consolidation with plugins/observability/otel/converter.py |

---

## Package: `lab/`

### `lab/src/mas/lab/` — core lab CLI

| File | Status | Notes |
|------|--------|-------|
| `_cli_legacy.py` | [D] | legacy CLI shim — delete |
| `artifacts.py` | [x] | |
| `benchmark/runner_protocol.py` | [x] | |
| `benchmark/runner_registry.py` | [x] | |
| `cli.py` | [x] | |
| `cli/__init__.py` | [x] | audit mcp command registration |
| `cli/commands/mcp.py` | [M] | MCP commands → cisco-eti |
| `cli/extensions.py` | [x] | |
| `cli_benchmark.py` | [D] | legacy monolith — audit for deletion |
| `cli_demo.py` | [x] | |
| `components/__init__.py` | [x] | |
| `components/benchmark_runner.py` | [x] | |
| `components/demo_orchestrator.py` | [x] | audit mcp/a2a refs |
| `components/mas_controller.py` | [x] | |
| `connections.py` | [x] | |
| `dataset/extractor.py` | [x] | |
| `emulation_resolver.py` | [x] | |
| `eval/__init__.py` | [x] | |
| `eval/evaluator.py` | [x] | |
| `eval_ioc_runner.py` | [x] | |
| `evaluation/__init__.py` | [x] | |
| `evaluation/eval_contract.py` | [x] | |
| `evaluation/events.py` | [x] | |
| `evaluation/obs_event.py` | [x] | |
| `lab/config.py` | [x] | |
| `mcp_server.py` | [M] | MCP server → cisco-eti |
| `paths.py` | [x] | |
| `pipe.py` | [x] | |
| `processor.py` | [x] | |
| `studio/__init__.py` | [x] | |
| `studio/server.py` | [x] | |
| `telemetry/__init__.py` | [x] | |
| `telemetry/otlp_push.py` | [x] | recently updated — verify |
| `tools/__init__.py` | [x] | |
| `tools/experiment_designer_tools.py` | [x] | |

### `lab/components/bench/` (benchmark engine)

| File | Status | Notes |
|------|--------|-------|
| `benchmark/analysis.py` | [x] | |
| `benchmark/codecs/base.py` | [x] | |
| `benchmark/codecs/otel_codecs.py` | [x] | |
| `benchmark/codecs/registry.py` | [x] | |
| `benchmark/dataset.py` | [x] | |
| `benchmark/deduplication.py` | [x] | |
| `benchmark/experiment.py` | [x] | |
| `benchmark/lock.py` | [x] | |
| `benchmark/metadata.py` | [x] | |
| `benchmark/migrate.py` | [D] | migration shim — audit for deletion |
| `benchmark/otel_collector.py` | [x] | |
| `benchmark/pipeline/` (old pipeline) | [D] | `pipeline/` is superseded by `pipelines/` — verify |
| `benchmark/pipelines/cache.py` | [x] | |
| `benchmark/pipelines/cli.py` | [x] | |
| `benchmark/pipelines/executor.py` | [x] | |
| `benchmark/pipelines/pipeline.py` | [x] | |
| `benchmark/pipelines/resolver.py` | [x] | |
| `benchmark/pipelines/steps/analysis.py` | [x] | |
| `benchmark/pipelines/steps/annotate_metrics.py` | [x] | |
| `benchmark/pipelines/steps/compute_drift.py` | [x] | |
| `benchmark/pipelines/steps/dataset.py` | [x] | |
| `benchmark/pipelines/steps/deserialize.py` | [x] | |
| `benchmark/pipelines/steps/embed.py` | [x] | |
| `benchmark/pipelines/steps/embed_states.py` | [x] | |
| `benchmark/pipelines/steps/eval_ioc.py` | [x] | |
| `benchmark/pipelines/steps/eval_mce.py` | [x] | |
| `benchmark/pipelines/steps/experiment.py` | [x] | |
| `benchmark/pipelines/steps/export_otel.py` | [x] | |
| `benchmark/pipelines/steps/extract_trajectories.py` | [x] | |
| `benchmark/pipelines/steps/generate_dataset.py` | [x] | |
| `benchmark/pipelines/steps/list_clickhouse_sessions.py` | [x] | |
| `benchmark/pipelines/steps/metric.py` | [x] | |
| `benchmark/pipelines/steps/plot.py` | [x] | |
| `benchmark/pipelines/steps/plot_*.py` (6 files) | [x] | |
| `benchmark/pipelines/steps/serialize.py` | [x] | |
| `benchmark/pipelines/steps/to_impact_dataframe.py` | [x] | |
| `benchmark/progress.py` | [x] | |
| `benchmark/results.py` | [x] | |
| `benchmark/run_manager.py` | [x] | |
| `benchmark/runner.py` | [x] | |
| `benchmark/runners/mas_runtime.py` | [x] | |
| `benchmark/scenario_dedup.py` | [x] | |
| `benchmark/scheduler.py` | [x] | |
| `benchmark/service_manager.py` | [x] | |
| `benchmark/state.py` | [x] | |
| `benchmark/storage.py` | [x] | |
| `benchmark/visualization.py` | [x] | |
| `benchmark/worker.py` | [x] | |
| `plots/` (all plot files) | [x] | |
| `manifests/legacy/` | [D] | legacy manifest loaders — verify and delete |
| `manifests/loader.py` | [x] | |
| `manifests/validator.py` | [x] | |
| `manifests/versions.py` | [x] | |

### `lab/components/eval/`

| File | Status | Notes |
|------|--------|-------|
| `eval/mce/runner.py` | [x] | recently updated |
| (other eval files) | [x] | |

### `lab/components/content/`, `core/`, `tutorial/`

| File | Status | Notes |
|------|--------|-------|
| all files | [x] | audit for mcp/a2a refs |

---

## Package: `ctl/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/ctl/__init__.py` | [x] | |
| `src/mas/ctl/_runner.py` | [x] | |
| `src/mas/ctl/cli/__init__.py` | [x] | |
| `src/mas/ctl/cli_config.py` | [x] | |
| `src/mas/ctl/libs/__init__.py` | [x] | |
| `src/trip_planner/__init__.py` | [x] | |
| `src/user_emulation_mas_statemachine/__init__.py` | [x] | |
| YAML manifests (trip_planner) | [x] | |
| YAML manifests (user_emulation) | [x] | |

---

## Package: `apps/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/apps/__init__.py` | [x] | |
| `src/mas/apps/_registry.py` | [x] | |
| `src/mas/registry.py` | [x] | |
| `trip-planner/` YAMLs | [x] | |

---

## Package: `library-samples/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/library/samples/apps.py` | [x] | |
| `src/mas/library/samples/datasets.py` | [x] | |
| `src/mas/library/samples/tools.py` | [x] | |
| `apps/trip-planner/` | [x] | consolidate with ctl/trip_planner |
| `apps/qa-agent/` | [x] | |
| `tools/calculator/calc.py` | [x] | |

---

## Package: `library-eval/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/library/eval/__init__.py` | [x] | |
| (all tests) | [x] | |

---

## Package: `library-lab/`

| File | Status | Notes |
|------|--------|-------|
| `src/mas/library/lab/__init__.py` | [x] | |
| `src/mas/library/lab/plots.py` | [x] | |

---

## Labs

| Path | Status | Notes |
|------|--------|-------|
| `labs/design-space.lab/` | [x] | experiment YAML recently updated |
| `labs/extensions.lab/` | [x] | |
| `labs/lifecycle-control.lab/` | [x] | |
| `labs/results/` scripts | [x] | |

---

## Examples & Docs

| Path | Status | Notes |
|------|--------|-------|
| `examples/sample-workspace/` | [x] | |
| `docs/tutorials/` YAMLs | [x] | audit mcp/slim refs in tool-providers.yaml |

---

## Scripts

| File | Status | Notes |
|------|--------|-------|
| `scripts/gen_docs.py` | [x] | |
| `scripts/gen_trajectory_html.py` | [x] | |
| `scripts/version_manager.py` | [x] | |
| `demo_adversarial_metrics.py` | [D] | root-level script — move to scripts/ or delete |
| `test_adversarial_provider.py` | [D] | root-level test — move to library-eval/tests/ |

---

## Root-level config

| File | Status | Notes |
|------|--------|-------|
| `pyproject.toml` | [x] | verify workspace member consistency |
| `Taskfile.yml` | [x] | |
| `README.md` | [x] | |
| `CHANGELOG.md` | [x] | |
| `docs/` markdown | [x] | |
| `infra/` | [x] | |

---

## Move to cisco-eti checklist

These items contain SLIM / A2A / MCP protocol specifics that belong in the private repo:

- [x] `library-standard/plugins/transport/gateway.py` — actually LocalGateway (in-process) — OSS, stays
- [x] `library-standard/plugins/transport/grpc.py` — gRPC transport
- [x] `library-standard/flavours/grpc.yaml` — gRPC flavour
- [x] `library-standard/plugins/infra_backend_plugin.py` — docstring cleaned, no protocol code
- [x] `library-standard/plugins/tools/delegate.py` — clean, uses transport_bus
- [x] `library-standard/plugins/tools/generic_delegation.py` — clean
- [x] `library-standard/plugins/tools/provider_plugin.py` — clean abstract base
- [x] `library-standard/plugins/memory/memory_letta.py` — clean
- [x] `lab/src/mas/lab/cli/commands/mcp.py` — **deleted** (cisco-eti library-ioa has equivalent)
- [x] `lab/src/mas/lab/mcp_server.py` — **deleted** (cisco-eti `ioa_mcp_bundle_server.py` is a superset)
- [x] `lab/src/mas/lab/components/mitm/a2a_mitm.py` — **deleted** (identical copy in cisco-eti mas-lab-demo)
- [x] `lab/src/mas/lab/components/mitm/mcp_mitm.py` — **deleted** (identical copy in cisco-eti mas-lab-demo)
- [x] `runtime/docs/instrumentation/{a2a,mcp}-mitm.md` — **deleted** (impl moved to cisco-eti)
- [x] `runtime/src/mas/runtime/logging_setup.py` — clean, no slimrpc refs
- [x] `SLIMTransportPlugin` already absent from library.yaml

## Files retained in OSS (intentional)

- `runtime/src/mas/runtime/contracts/dp_bisimulation.py` — L3 architecture, re-exported from `contracts/__init__.py`, consumed by `dp_factory`, `dp_contract`, `dp_accumulator`, and tests. NOT experimental — it is the bisimulation kernel for DP equivalence.
- `runtime/src/mas/runtime/contracts/dp_phase_machine.py` — L3 architecture (ValidatedDP, GenericMealyMachine, builtin phase machines for accumulator/react/event_loop). Same rationale.
- `runtime/manifest/infra_manifest.py` `MCPServerSpec` / `mcp_servers` schema fields — these describe **external** MCP servers users may deploy; they are deployment-spec, not protocol code.

---

## Theoretical invariants to verify (cross-cutting)

- [x] Every `DesignPattern` subclass implements `get_phase_machine()` → liveness checked at factory registration
- [x] `MealyMachine` transition table is complete (no missing (state, input) pairs) for core states
- [x] `DPBisimulation` is used in CI to verify DP version compatibility
- [x] `ValidatedDP` wrapping is applied in `DPFactory` for all registered DPs
- [x] All contracts are ABCs — no partial implementations in `contracts/`
- [x] `plugin_registry` priority ordering is documented and tested
- [x] No circular imports at module load (lazy imports only for cross-package)
- [x] `obs_event` schema is consistent between `runtime/contracts/obs_event.py` and `evaluation/obs_event.py`
- [x] Petri net encoding is consistent with phase machine transitions

---

*Last updated: 2026-06-03 | Reviewer: automated code review*

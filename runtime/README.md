# mas-runtime

> Contract-driven runtime composition for LLM agents.

---

## Objective

`agent-runtime` is the **core runtime library** of the MAS Framework. It provides five
standardized contracts (Message, Tool, State, Control, Recorder), a composable plugin
system, and three semantic governance hooks — all **framework-agnostic**.

Acts as a **Hardware Abstraction Layer (HAL)** for LLM agents: governance policies,
observability, and state management work identically across LangChain, LangGraph,
AutoGen, and LlamaIndex — without modifying application code.

---

## Stack position

```
agent-runtime  ←  single agent : contracts + plugins + hooks
mas-ctl        ←  multi-agent  : topology + lifecycle + policies
mas-lab        ←  evaluation   : benchmarks + demo UI
```

---

## Setup

### 1. Install

```bash
uv pip install -e "agent-runtime[all]"   # all plugins (LlamaIndex, Redis, A2A, …)
uv pip install -e "agent-runtime"        # core only
```

### 2. Credentials

The runtime never embeds secrets in manifests.  It reads them from the
environment at startup.  Set the key once in your shell:

```bash
export OPENAI_API_KEY=sk-team-key-xxxxxxxxxxxx
```

Or create a `.env` file (gitignored) and pass it to every CLI call:

```dotenv
# .env — NEVER commit this file
OPENAI_API_KEY=sk-team-key-xxxxxxxxxxxx
```

```bash
mas-runtime run-agent agent.yaml --env .env --interactive
```

For persistent local credentials across sessions, the workspace uses
`config/secrets/personal-tokens.yaml` (gitignored):

```yaml
# config/secrets/personal-tokens.yaml
OPENAI_API_KEY: sk-team-key-xxxxxxxxxxxx
```

### 3. Infrastructure

Manifests reference infrastructure symbolically via **InfraBundles** — YAML
files under `config/infra/` that declare LLM proxy endpoints and allowed models.
An infra bundle, for example, points to a shared team proxy and
lists the permitted model names.

A **flavour** (`flavour/v1`) stitches together an infra bundle, a default model,
and tool settings into a named deployment configuration.  The workspace provides
`flavours/local.yaml` as a ready-to-use starting point.

You never embed a secret value in a flavour or infra file — only the env-var
**name** (e.g. `api_key_env: OPENAI_API_KEY`).

See [`docs/plugin-flavours.md`](docs/plugin-flavours.md) for the full flavour
reference.

---

## Quickstart

```python
from mas.runtime.builder import AgentBuilder

builder = AgentBuilder.from_manifest("agent.yaml", flavour="local")
agent = builder.build()
result = agent.handle_task({
   "prompt": "What is the capital of France?",
   "task_id": "demo",
})
print(result)
```

The CLI is a wrapper over the same library flow:

```bash
mas-runtime run-agent agent.yaml --interactive
```

---

## Core concepts

### Five contracts

| Contract | Purpose |
|----------|---------|
| **Message** | Agent-to-agent communication — correlation IDs, schema versioning |
| **Tool** | External API invocation — idempotency, result hooks |
| **State** | Session context — versioning, checkpoints |
| **Control** | Execution flow — pause, abort, checkpoint |
| **Recorder** | Observability — OpenTelemetry spans, trace-id hierarchy |

### Three hook categories

| Hook | Scope | Examples |
|------|-------|---------|
| `pre_agent_communication` | Inter-agent | A2A messages, broadcasts |
| `pre_agent_action` | Agent-infra | Tool calls, API calls |
| `pre_agent_state_update` | Intra-agent | Memory, ontology writes |

### Plugin families

| Family | Plugins |
|--------|---------|
| **Governance** | `GovernancePlugin` · `GuardrailPlugin` · `RateLimitPlugin` · `ContentFilterPlugin` · `AuthPlugin` |
| **Observability** | `MasOtelPlugin` · `SpanRecorder` · `AuditPlugin` |
| **State & Memory** | `StateManagerPlugin` · `MemoryPlugin` · `RedisMemoryPlugin` · `LocalRedisMemoryPlugin` |
| **Skills & Tools** | `SkillPlugin` · `LlamaIndexSkillPlugin` · `LlamaIndexToolPlugin` |
| **A2A communication** | `A2APlugin` · `SLIMTransportPlugin` · `HTTPTransportPlugin` · `MailboxTransportPlugin` |
| **Reasoning** | `DSPyPlugin` · `TreeOfThoughtsPlugin` · `LocalPlanningPlugin` |
| **Testing** | `BiasedPerturbationPlugin` · `DriftingPerturbationPlugin` · `FailurePerturbationPlugin` · `LatencyPerturbationPlugin` |
| **Design patterns** | CoT · ReAct · Reflection · Tree-of-Thoughts · Reflexion *(loaded via manifest overlay)* |

---

## Design philosophy

1. **Wrap, don't replace.** The runtime instruments existing frameworks rather than
   requiring a framework switch.
2. **Contract over inheritance.** Plugins implement Python `Protocol` interfaces —
   no base class required.
3. **Declarative configuration.** Agent manifests (YAML) describe plugins and
   patterns; the runtime assembles them at startup.
4. **Library-centric runtime.** The CLI is a wrapper over `AgentBuilder` and
   `AgentRuntime`; orchestration concerns stay declarative and reusable.

---

## Tutorials

See **[docs/tutorials/README.md](docs/tutorials/README.md)** for the full learning path.

| # | Tutorial | Key concept |
|---|---------|-------------|
| 01 | [Hello agent](docs/tutorials/01-hello-agent.md) | Minimal manifest · `mas-runtime run-agent` |
| 02 | [Add tools](docs/tutorials/02-add-tools.md) | `ToolContract` · `SkillPlugin` |
| 03 | [Memory](docs/tutorials/03-memory.md) | `MemoryPlugin` · session vs persistent |
| 04 | [Design patterns](docs/tutorials/04-design-patterns.md) | CoT / ReAct / Reflection via overlays |
| 05 | [Flavours](docs/tutorials/05-flavours.md) | local / mock / benchmark environments |
| 06 | [Custom plugin](docs/tutorials/06-custom-plugin.md) | `PluginContract` · hooks |

## Examples

| Example | What it provides |
|---------|-----------------|
| [examples/build-an-agent/](examples/build-an-agent/) | **Full step-by-step lab** — manifest, tools, overlays, flavours, validation |
| [examples/question-answering/](examples/question-answering/) | Minimal Q&A manifest used in experiments |

---

## Documentation

### User documentation

| Document | What it answers |
|----------|----------------|
| [docs/user-guide.md](docs/user-guide.md) | Fast onboarding path for runtime users (install, run, integrate) |
| [docs/contracts-reference.md](docs/contracts-reference.md) | Which contracts do I implement for my plugin? |
| [../docs/data-management.md](../docs/data-management.md) | Where are run artifacts stored? What is `events.jsonl`? How to package data for transfer? |
| [docs/plugin-hooks.md](docs/plugin-hooks.md) | Which hooks fire when, and in what order? |
| [docs/plugin-flavours.md](docs/plugin-flavours.md) | How do I configure dev vs prod environments? |
| [docs/design-patterns.md](docs/design-patterns.md) | How do I enable CoT / ReAct / Reflection? |
| [docs/semantic-protocols.md](docs/semantic-protocols.md) | What are semantic governance scopes? |
| [docs/context-segmentation.md](docs/context-segmentation.md) | How does context assembly and budget eviction work? |
| [docs/naming-standards.md](docs/naming-standards.md) | What naming conventions must I follow? |

### Developer documentation

| Document | What it covers |
|----------|---------------|
| [docs/developer-guide.md](docs/developer-guide.md) | Extension workflow for plugins, tools, overlays, and tests |
| [docs/architecture.md](docs/architecture.md) | Overall runtime architecture |
| [docs/architecture-instrumentation.md](docs/architecture-instrumentation.md) | Three integration methods; A2A vs SimpleLoop; Mealy usage |
| [docs/hook-architecture.md](docs/hook-architecture.md) | Hook dispatch, ordering, and extension points |
| [docs/trajectory-schema.md](docs/trajectory-schema.md) | Trajectory / OTel trace schema |
| [docs/ontology-extensions.md](docs/ontology-extensions.md) | Ontology extensions and semantic annotations |
| [docs/architectural-decisions.md](docs/architectural-decisions.md) | ADRs — design decisions and tradeoffs |
| [docs/theoretical-contribution.md](docs/theoretical-contribution.md) | Formal Mealy machine foundation |

Full docs hub: **[docs/index.md](docs/index.md)**

---

## Testing

```bash
uv run pytest tests/ -v
uv run pytest tests/ --cov=src/mas/runtime --cov-report=html
```

---

## Related packages

| Package | Role |
|---------|------|
| [`mas-ctl/`](../mas-ctl/) | Multi-agent orchestration (the `kubectl` for agents) |
| [`mas-lab/`](../mas-lab/) | Benchmarking, evaluation, demo UI |
| [`cognitive-mas/`](../cognitive-mas/) | Example MAS applications (SRE triage, trip planner, …) |
| [`papers/agent-runtime-cais26/`](../papers/agent-runtime-cais26/) | CAIS 2026 paper artifacts |

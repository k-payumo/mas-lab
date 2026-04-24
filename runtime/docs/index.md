# agent-runtime — Documentation Hub

> **This is the public documentation hub for agent-runtime users & integrators.**
>
> For framework architecture and research contributions, see the [mas-framework repository](https://github.com/cisco-eti/mas-framework/tree/dev/agent-runtime/docs).

---

## Reading paths

| I want to… | Start here |
| --- | --- |
| Use `agent-runtime` for the first time | [README.md](../README.md) → [examples/](../examples/) |
| Integrate with LangChain / LangGraph / AutoGen | [architecture-instrumentation.md](architecture-instrumentation.md) |
| Implement a plugin | [plugin-and-tool-authoring.md](plugin-and-tool-authoring.md) → [contracts-reference.md](contracts-reference.md) |
| Enable CoT / ReAct / Reflection | [design-patterns.md](design-patterns.md) |
| Configure dev vs prod (flavours) | [plugin-flavours.md](plugin-flavours.md) |
| Debug hook ordering | [plugin-hooks.md](plugin-hooks.md) · [hook-architecture.md](hook-architecture.md) |
| Contribute to the runtime | [Developer documentation](#developer-documentation) below |

---

## User documentation

Guides for teams building agents with the runtime.

### Getting started

1. **Install**: `uv pip install -e "agent-runtime[all]"`
2. **Choose a runtime integration**:

- `AgentBuilder` + `AgentRuntime` — manifest-driven default path
- LangGraph + runtime wrapper — use for graph workflows that still need contracts/hooks
- A2A SDK + runtime — use for multi-agent coordination

1. **Add plugins** — see the plugin families table in [README.md](../README.md)
2. **Configure a flavour** — see [plugin-flavours.md](plugin-flavours.md)

### Reference guides

| Document | Answers |
| --- | --- |
| [contracts-reference.md](contracts-reference.md) | Which contracts exist? Which do I implement for my use-case? |
| [plugin-and-tool-authoring.md](plugin-and-tool-authoring.md) | `@plugin` decorator, tool library, governance events, new L8 / surface contracts |
| [plugin-hooks.md](plugin-hooks.md) | Which lifecycle hooks fire, in what order, with what payload? |
| [plugin-flavours.md](plugin-flavours.md) | How to configure environment-specific settings (model, keys, log level) |
| [design-patterns.md](design-patterns.md) | How to enable CoT, ReAct, Reflection, Tree-of-Thoughts via overlay |
| [naming-standards.md](naming-standards.md) | Naming conventions for plugins, spans, tools, and manifests |

### Tutorials

See **[docs/tutorials/README.md](tutorials/README.md)** for the full learning path.

| # | Tutorial | Key concept |
| --- | --- | --- |
| 01 | [Hello agent](tutorials/01-hello-agent.md) | Minimal manifest · `agent-runtime run-agent` |
| 02 | [Add tools](tutorials/02-add-tools.md) | `ToolContract` · `SkillPlugin` |
| 03 | [Memory](tutorials/03-memory.md) | `MemoryPlugin` · session vs persistent |
| 04 | [Design patterns](tutorials/04-design-patterns.md) | CoT / ReAct / Reflection via overlays |
| 05 | [Flavours](tutorials/05-flavours.md) | local / mock / benchmark environments |
| 06 | [Custom plugin](tutorials/06-custom-plugin.md) | `PluginContract` · hooks · `on_pre_llm_call` |

Also see **[examples/build-an-agent/](../examples/build-an-agent/README.md)** — a self-contained lab combining all of the above.

### Common how-tos

| Task | Where |
| --- | --- |
| Wrap an existing LangChain app | [architecture-instrumentation.md](architecture-instrumentation.md) §1 |
| Add custom governance (tool allowlist) | `GovernancePlugin` in [contracts-reference.md](contracts-reference.md) §2 |
| Emit custom OTel spans | `MasOtelPlugin` + `SpanRecorder` in [contracts-reference.md](contracts-reference.md) §3 |
| Use MCP / LlamaIndex tools | [architecture-instrumentation.md](architecture-instrumentation.md) §2 |

### FAQ

**Do I need LangChain or LangGraph?**
No. The default library path is `AgentBuilder` + `AgentRuntime` with declarative manifests.

**How do I add custom governance logic?**
Implement `ToolContract` (`pre_tool_call`, `post_tool_call`) as a plugin. See
[contracts-reference.md](contracts-reference.md) §7.

**What's the difference between A2A SDK and AgentRuntime?**
`A2A SDK` = multi-agent coordination and transport.
`AgentRuntime` = single-agent execution kernel with contracts, hooks, and plugins.

**Can I use multiple frameworks side-by-side?**
Yes — plugins operate via contracts, not framework APIs.

---

## Developer documentation

For teams extending the runtime with custom plugins and contracts.

### Architecture & integration

| Document | For |
| --- | --- |
| [architecture-instrumentation.md](architecture-instrumentation.md) | Wrapping LangChain / LangGraph / AutoGen; Mealy machine in execution; A2A vs single-agent |
| [hook-architecture.md](hook-architecture.md) | Understanding hook dispatch, ordering, and extension points |
| [contracts-reference.md](contracts-reference.md) | Implementing custom contracts and plugins |
| [trajectory-schema.md](trajectory-schema.md) | OTel span format, trace hierarchy, logging agent execution |
| [plugin-and-tool-authoring.md](plugin-and-tool-authoring.md) | Writing plugins with the `@plugin` decorator; governance integration |

### Contract developer reference

Deep dive into how contracts work, how they interact, and how to extend them:

| Document | Purpose |
| --- | --- |
| [dev/contracts/index.md](dev/contracts/index.md) | Overview of all contract types with examples |
| [dev/contracts/taxonomy.md](dev/contracts/taxonomy.md) | Complete contract definitions and requirements |
| [dev/contracts/design-patterns.md](dev/contracts/design-patterns.md) | How contracts compose and interact in plugins |
| [dev/contracts/mealy-hooks-and-closure.md](dev/contracts/mealy-hooks-and-closure.md) | Execution model: 5-chokepoint Mealy machine, state transitions |
| [dev/contracts/messaging-and-orchestration.md](dev/contracts/messaging-and-orchestration.md) | Agent communication patterns and orchestration protocols |
| [dev/contracts/execution-control-and-observability.md](dev/contracts/execution-control-and-observability.md) | Control flow, observability hooks, and event routing |
| [dev/contracts/model-and-tools.md](dev/contracts/model-and-tools.md) | LLM and tool contract details with lifecycle |

### Schema Specifications

Detailed schema documentation for declarative configuration files:

| Schema | File | Purpose |
| --- | --- | --- |
| [Agent Manifest](dev/schemas/agent-manifest.md) | `agent.yaml` | Agent configuration, LLM settings, plugins, tools |
| [MAS Topology](dev/schemas/mas-topology.md) | `topology.yaml` | Multi-agent system definition, agent coordination, policies |
| [Tool Definition](dev/schemas/tool-definition.md) | Tool schema | Tool implementation specification with input/output parameters |

### API Reference

Complete library API documentation for building agents and experiments:

| API | Document | For |
| --- | --- | --- |
| **Agent-Runtime** | [dev/api-reference/agent-runtime-api.md](dev/api-reference/agent-runtime-api.md) | `AgentBuilder`, `AgentRuntime`, plugins, tools, hooks |
| **Mas-Lab** | [../lab/docs/api-reference.md](../lab/docs/api-reference.md) | `Lab`, `Experiment`, `Scenario`, `Run`, artifacts, `QuerySet` |

### Command-Line Interface (CLI)

Complete reference for all CLI tools:

**[dev/cli/cli-reference.md](dev/cli/cli-reference.md)** covers:

- `agent-runtime` — Single agent execution with manifests
- `mas-lab` — Experiment benchmarking and analysis
- `mas-ctl` — Multi-agent orchestration and deployment

### Framework architecture (deep dives)

For design decisions, theoretical foundations, and OpenClaw preset internals:

👉 **See the [mas-framework repository](https://github.com/cisco-eti/mas-framework/tree/dev/agent-runtime/docs)** — contains:

- `architectural-decisions.md` — ADRs 1–7 with design rationale
- `context-segmentation.md` — memory assembly and budget management
- `dev/contracts/` — OpenClaw-specific presets and validation internals
- `theoretical-contribution.md` — formal Mealy machine theory and compositionality

### Contributing

Before submitting a PR to this repository:

1. Ensure your changes are **user-facing, integration-focused, or developer-reference**
2. **User docs**: tutorials, guides, integration examples, API reference
3. **Developer reference**: contract explanations, hook dispatch, execution model
4. **Internal/theoretical docs**: submit to the [mas-framework repository](https://github.com/cisco-eti/mas-framework) instead
5. Update `index.md` and cross-references if adding a new document
6. Test all links with `make check-links` (or equivalent in your environment)

---

- **Code examples**: Must be executable and tested.

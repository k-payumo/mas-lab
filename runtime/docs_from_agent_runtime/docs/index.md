# agent-runtime — Documentation Hub

> **Note**: This is the **internal** documentation hub for mas-framework contributors.  
> **For end users & integrators**: See [outshift-open/mas-lab/runtime/docs/](https://github.com/outshift-open/mas-lab/tree/main/runtime/docs) for the public documentation hub.
>
> See [INTERNAL.md](INTERNAL.md) for a guide to what's kept here vs what's migrated.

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
| Understand design decisions | [architectural-decisions.md](architectural-decisions.md) |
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

3. **Add plugins** — see the plugin families table in [README.md](../README.md)
2. **Configure a flavour** — see [plugin-flavours.md](plugin-flavours.md)

### Reference guides

| Document | Answers |
| --- | --- |
| [contracts-reference.md](contracts-reference.md) | Which contracts exist? Which do I implement for my use-case? |
| [plugin-and-tool-authoring.md](plugin-and-tool-authoring.md) | `@plugin` decorator, tool library, governance events, new L8 / surface contracts |
| [plugin-hooks.md](plugin-hooks.md) | Which lifecycle hooks fire, in what order, with what payload? |
| [plugin-flavours.md](plugin-flavours.md) | How to configure environment-specific settings (model, keys, log level) |
| [design-patterns.md](design-patterns.md) | How to enable CoT, ReAct, Reflection, Tree-of-Thoughts via overlay |
| [context-segmentation.md](context-segmentation.md) | Context assembly, section placement, budget eviction |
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
| Validate agent traces in CI | [architectural-decisions.md](architectural-decisions.md) ADR-005 |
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

Internals, extension points, and design rationale for contributors.

### Architecture

| Document | Depth | What it covers |
| --- | --- | --- |
| [architecture-instrumentation.md](architecture-instrumentation.md) | Deep | Three integration methods; A2A vs SimpleLoop decision; Mealy usage |
| [hook-architecture.md](hook-architecture.md) | Deep | Hook dispatch pipeline, ordering guarantees, extension points |
| [dev/contracts/index.md](dev/contracts/index.md) | Reference | Contract-by-contract developer reference with parameters, call paths, and examples |
| [dev/contracts/mealy-hooks-and-closure.md](dev/contracts/mealy-hooks-and-closure.md) | Deep | How contracts, hooks, and the Mealy machine fit together under a 5-chokepoint closure model |
| [dev/contracts/oc-architecture.md](dev/contracts/oc-architecture.md) | Deep | Canonical OpenClaw-compatible architecture over runtime bricks, with stabilized vocabulary and minimal required surfaces |
| [dev/contracts/oc-observability.md](dev/contracts/oc-observability.md) | Deep | Progressive observability levels, metadata routing, and MAS-Lab alignment for OpenClaw-style profiles |
| [dev/contracts/oc-validation-and-governance.md](dev/contracts/oc-validation-and-governance.md) | Deep | Verification planes, compaction safeguards, session freshness, and policy layering for OpenClaw-style profiles |
| [dev/contracts/oc-preset-checklist.md](dev/contracts/oc-preset-checklist.md) | Reference | Implementation checklist for the OpenClaw preset, grouped by observability, working memory, governance, compaction, and validation |
| [trajectory-schema.md](trajectory-schema.md) | Reference | OTel span schema, trajectory fields, trace-id hierarchy |

### Design decisions (ADRs)

All major architectural decisions are recorded in [architectural-decisions.md](architectural-decisions.md):

| ADR | Decision |
| --- | --- |
| ADR-001 | Wrap frameworks, don't replace them |
| ADR-002 | Default execution kernel is library-centric and manifest-driven |
| ADR-003 | A2A SDK for multi-agent; AgentRuntime for single-agent execution |
| ADR-004 | Component decomposition (tools vs events vs main loop) |
| ADR-005 | Explicit Mealy machine for validation; implicit for execution |
| ADR-006 | Registry is core infrastructure, not a plugin |
| ADR-007 | Contract types are distinct from plugin implementations |

### Theoretical foundation

| Document | What it covers |
| --- | --- |
| [theoretical-contribution.md](theoretical-contribution.md) | Formal Mealy machine model, compositionality theorem, IoC challenge taxonomy |

### Key source files

| File | Purpose | Size |
| --- | --- | --- |
| `src/mas/runtime/contracts/` | Contract definitions and taxonomy | core |
| `src/mas/runtime/core/main_loop.py` | Default event loop | core |
| `src/mas/runtime/core/mealy_machine.py` | Explicit Mealy machine for validation | core |
| `src/mas/runtime/plugins/` | All plugin implementations | — |
| `tests/` | Unit test suite | 60+ tests |

### Developer FAQs

**Why is registry not a plugin?**
The registry is core infrastructure (loads plugins). Making it a plugin would create
a bootstrapping paradox. See ADR-006.

**When do I use the explicit Mealy machine?**
For property-based validation in CI/CD and to reason about the execution kernel.
Framework integrations may hide the machine, but the runtime still relies on the
same transition model. See ADR-005.

**How do I know which contracts to implement?**
Use the layer mapping table in [contracts-reference.md](contracts-reference.md) §6.
Most plugins implement 1–3 contracts.

---

## Contributing to documentation

### Adding or updating a document

1. Determine the type: **Reference**, **Guide**, **Decision**, or **Tutorial**
2. Check existing docs to avoid duplication — extend rather than create
3. Use kebab-case filenames: `my-new-guide.md`
4. Add a row to the relevant table in this index
5. Add a cross-reference in the related documents
6. Stage specifically: `git add docs/my-new-guide.md docs/index.md`

### Documentation types

| Type | Examples | Purpose |
| --- | --- | --- |
| **Reference** | `contracts-reference.md` | Complete inventory, exhaustive tables |
| **Guide** | `architecture-instrumentation.md` | Step-by-step integration instructions |
| **Decision** | `architectural-decisions.md` | Why we made a choice, tradeoffs |
| **Tutorial** | `examples/*.py` | Executable hands-on code samples |

### Principles

- **No duplication**: Each concept has exactly one authoritative document.
- **User / developer split**: User docs answer "how do I use this?"; developer docs
  answer "how does this work internally?".
- **Cross-references**: Every document should link to related documents.
- **Code examples**: Must be executable and tested.

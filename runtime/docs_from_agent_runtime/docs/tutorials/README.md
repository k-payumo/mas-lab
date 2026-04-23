# agent-runtime — Tutorials

Step-by-step guides for building agents with the `agent-runtime` library.
They complement the [reference documentation](../index.md) with runnable,
progressive examples that start from a blank slate and grow toward advanced
features.

> **Setup once** — all tutorials assume:
> ```bash
> uv pip install -e agent-runtime        # from workspace root
> cp agent-runtime/examples/build-an-agent/flavours/local.yaml flavours/local.yaml
> # edit flavours/local.yaml → set api_key_env to your key name
> export OPENAI_API_KEY=sk-...
> ```

---

## Learning path

### Level 1 — First agent

| # | Tutorial | Key concept |
|---|---------|-------------|
| 01 | [Hello agent](01-hello-agent.md) | Minimal manifest · `agent-runtime run-agent` |
| 02 | [Add tools](02-add-tools.md) | `ToolContract` · `SkillPlugin` · tool registry |
| 03 | [Memory](03-memory.md) | `MemoryPlugin` · session vs persistent memory |

These three tutorials build on each other.  Complete them in order.

### Level 2 — Design patterns

| # | Tutorial | Key concept |
|---|---------|-------------|
| 04 | [Apply design patterns via overlays](04-design-patterns.md) | CoT · ReAct · Reflection · overlay composition |
| 05 | [Flavour configuration](05-flavours.md) | local / mock / prod flavours · secrets hygiene |

### Level 3 — Extension

| # | Tutorial | Key concept |
|---|---------|-------------|
| 06 | [Write a custom plugin](06-custom-plugin.md) | `PluginContract` · hooks · `on_pre_llm_call` |
| 07 | [Instrumentation & telemetry](07-instrumentation.md) | OpenTelemetry spans · trace export |

### Level 4 — Multi-agent systems

Once you are comfortable with a single agent, the `mas-ctl` tutorials show how
to connect several together:

→ **[mas-ctl tutorials](../../mas-ctl/docs/tutorials/README.md)**

---

## Examples vs. tutorials

| Location | Purpose |
|----------|---------|
| `examples/<name>/` | Runnable manifest + flavour + overlays for a specific use-case |
| `docs/tutorials/` (**here**) | Narrative guides explaining *why* each piece exists |

The tutorials reference examples by relative paths so you can run every snippet
without copying files.

---

## Suggested new tutorials

The following topics are documented in the reference but not yet covered by a
standalone tutorial.  Contributions welcome.

| Suggested title | Reference doc |
|----------------|--------------|
| Context-window budgeting | [context-segmentation.md](../context-segmentation.md) |
| Semantic protocol governance | [semantic-protocols.md](../semantic-protocols.md) |
| Ontology extensions | [ontology-extensions.md](../ontology-extensions.md) |
| MiTM instrumentation (A2A / MCP / OTel) | [instrumentation/](../instrumentation/) |
| Tree-of-Thoughts pattern | [design-patterns.md](../design-patterns.md) §4 |
| Stateful ReAct agent (state machine) | [design-patterns.md](../design-patterns.md) §1 |
| Prompt manager + templating | [prompts.md](../prompts.md) |
| LangGraph / AutoGen integration | [architecture-instrumentation.md](../architecture-instrumentation.md) |

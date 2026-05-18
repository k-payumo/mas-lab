# Plugin Hooks

This document describes the hook interface exposed by `PluginContract` and how
the runtime dispatches hooks to registered plugins.

The runtime ships the hook infrastructure only — no concrete plugins are
bundled.  Plugins are provided by your own code or by a plugin library.

## Available hooks

Every hook receives a `PluginContext` dict-like object and must return it
(modified or unchanged).  Returning `None` is a contract violation.

| Hook | When it fires | Typical use |
|------|--------------|-------------|
| `on_pre_llm_call` | Before prompt is sent to the model | Inject context, enforce budget, log tokens |
| `on_post_llm_call` | After the model returns a response | Parse, audit, redact, measure latency |
| `on_pre_tool_call` | Before a tool is executed | Validate arguments, sandbox check, TBAC |
| `on_post_tool_call` | After a tool returns its result | Audit, transform, inject into context |

All four hooks are **optional**.  Implement only the ones your plugin needs.

```python
from mas.runtime.contracts import PluginContract, PluginContext

class MyPlugin(PluginContract):
    def __init__(self, config: dict) -> None:
        ...

    def on_pre_llm_call(self, ctx: PluginContext) -> PluginContext:
        return ctx

    def on_post_llm_call(self, ctx: PluginContext) -> PluginContext:
        return ctx

    def on_pre_tool_call(self, ctx: PluginContext) -> PluginContext:
        return ctx

    def on_post_tool_call(self, ctx: PluginContext) -> PluginContext:
        return ctx
```

## Execution order

Plugins registered in `spec.plugins` are called in **declaration order** for
every hook.  Each plugin receives the `PluginContext` returned by the
previous one — forming a processing chain.

```
on_pre_llm_call:  plugin_1 → plugin_2 → plugin_3 → LLM call
on_post_llm_call: plugin_1 → plugin_2 → plugin_3 → caller
```

Order matters when multiple plugins modify the same field.  Document the
intended order in your manifest or plugin library README.

## Hook conflicts

Multiple plugins mutating the same context field can conflict.  The
recommended approach is:

- **Append-only fields** (e.g. extra system messages): each plugin appends;
  no conflict.
- **Replace fields** (e.g. redacting a response): document which plugin has
  priority and place it last in the chain.
- **Guard fields**: the first plugin sets a sentinel key; later plugins check
  for it before overwriting.

## Design principles

1. Hooks **return data** (modification hooks) or the unchanged context (pass-through).
2. Hooks are **optional** — omit any you don't need.
3. Plugins are **composable** — no hidden dependencies between plugins.
4. Execution order is **explicit** — determined by manifest declaration order.

## See also

- [06 — Write a custom plugin](tutorials/06-custom-plugin.md) — step-by-step guide
- [contracts-reference.md](contracts-reference.md) — full contract catalogue
- [plugin-and-tool-authoring.md](plugin-and-tool-authoring.md) — advanced authoring guide

# 06 — Write a Custom Plugin

Add new behaviour to the agent by implementing a plugin that hooks into the
runtime lifecycle — without touching the core runtime code.

> **Prerequisites:** Complete [01 — Hello agent](01-hello-agent.md) and read
> [plugin-hooks.md](../plugin-hooks.md).

---

## What you will learn

- The `PluginContract` interface
- The most useful hooks: `on_pre_llm_call`, `on_post_llm_call`, `on_pre_tool_call`
- How to package and register a plugin in a manifest
- A realistic example: a latency-logging plugin

---

## 1. The PluginContract

Every plugin is a Python class that implements `PluginContract`:

```python
from mas.runtime.contracts import PluginContract, PluginContext

class MyPlugin(PluginContract):
    """Required: init from the manifest config block."""
    def __init__(self, config: dict) -> None:
        self.config = config

    # Optional hooks — implement only the ones you need

    def on_pre_llm_call(self, ctx: PluginContext) -> PluginContext:
        """Called just before the LLM receives the prompt."""
        return ctx

    def on_post_llm_call(self, ctx: PluginContext) -> PluginContext:
        """Called just after the LLM returns a response."""
        return ctx

    def on_pre_tool_call(self, ctx: PluginContext) -> PluginContext:
        """Called before a tool is executed."""
        return ctx

    def on_post_tool_call(self, ctx: PluginContext) -> PluginContext:
        """Called after a tool returns its result."""
        return ctx
```

Hooks receive a `PluginContext` dict-like object and must return it (modified
or unchanged).  Returning `None` is an error.

---

## 2. Example: latency logger

```python
# my_plugins/latency_plugin.py
import time
import logging
from mas.runtime.contracts import PluginContract, PluginContext

log = logging.getLogger(__name__)

class LatencyPlugin(PluginContract):
    """Logs the duration of every LLM call."""

    def __init__(self, config: dict) -> None:
        self._start: float = 0.0

    def on_pre_llm_call(self, ctx: PluginContext) -> PluginContext:
        self._start = time.perf_counter()
        return ctx

    def on_post_llm_call(self, ctx: PluginContext) -> PluginContext:
        elapsed = time.perf_counter() - self._start
        log.info("LLM call took %.3f s", elapsed)
        ctx["llm_latency_s"] = elapsed     # surface to trace
        return ctx
```

---

## 3. Register in the manifest

```yaml
spec:
  plugins:
    - name: latency_logger
      module_path: my_plugins.latency_plugin
      class_name: LatencyPlugin
      config: {}          # no config needed for this plugin
```

The runtime finds the class via `module_path` + `class_name` (standard Python
import path).  Make sure the module is on `PYTHONPATH` or installed as a
package.

---

## 4. Plugin ordering

Plugins are called in the order they appear in `spec.plugins`.  If two plugins
both implement `on_pre_llm_call`, the first one runs first.

You can measure ordering effects by checking `traces/events.jsonl` — each
hook invocation is recorded as a separate event.

---

## Summary

| Step | What to do |
|------|-----------|
| 1 | Subclass `PluginContract`, implement needed hooks |
| 2 | Constructor receives `config: dict` from the manifest |
| 3 | Each hook receives and returns `PluginContext` |
| 4 | Register in `spec.plugins` with `module_path` + `class_name` |

---

## Reference

- [plugin-hooks.md](../plugin-hooks.md) — complete hook list with payloads
- [contracts-reference.md](../contracts-reference.md) — all contracts
- Design-pattern plugins in `agent-runtime/src/mas/runtime/plugins/dp_*.py`

## Next steps

→ **[mas-ctl tutorials](../../mas-ctl/docs/tutorials/README.md)** — connect your agent to a multi-agent system

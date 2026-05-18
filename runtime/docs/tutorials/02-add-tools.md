# 02 — Add Tools

Equip your agent with callable tools by implementing `ToolContract` and wiring
it via a plugin.

> **Prerequisites:** Complete [01 — Hello agent](01-hello-agent.md).

---

## What you will learn

- `ToolContract` — the interface every tool implements
- How to write a plugin that registers tools and injects them into the LLM context
- How the LLM decides *when* to call a tool (function-calling / tool-use)

---

## 1. Implement a tool

Any class implementing `ToolContract` is accepted as a tool:

```python
# my_tools/word_count_tool.py
from mas.runtime.contracts import ToolContract, ToolResult

class WordCountTool(ToolContract):
    name = "word_count"
    description = "Count the number of words in a text."
    parameters = {
        "text": {"type": "string", "description": "The text to count words in."}
    }

    def execute(self, text: str) -> ToolResult:
        count = len(text.split())
        return ToolResult(result=str(count))
```

## 2. Wire tools via a plugin

The runtime does not ship a built-in tool-dispatch plugin.  You wire your tools
by implementing a plugin that injects tool schemas before each LLM call and
dispatches tool calls at execution time.  See
[06 — Write a custom plugin](06-custom-plugin.md) for the full plugin authoring
guide.

A minimal tool-aware plugin skeleton:

```python
from mas.runtime.contracts import PluginContract, PluginContext, ToolContract
from typing import list

class MyToolPlugin(PluginContract):
    def __init__(self, config: dict) -> None:
        self.tools: list[ToolContract] = [WordCountTool()]

    def on_pre_llm_call(self, ctx: PluginContext) -> PluginContext:
        # Inject tool schemas so the LLM knows which tools are available
        ctx["tools"] = [t.schema() for t in self.tools]
        return ctx

    def on_post_llm_call(self, ctx: PluginContext) -> PluginContext:
        # Dispatch any tool call the LLM requested
        tool_call = ctx.get("tool_call")
        if tool_call:
            tool = next(t for t in self.tools if t.name == tool_call["name"])
            ctx["tool_result"] = tool.execute(**tool_call["arguments"])
        return ctx
```

Register it in `agent.yaml`:

```yaml
spec:
  plugins:
    - name: tools
      module_path: my_tools.my_tool_plugin
      class_name: MyToolPlugin

  system_prompt: |
    You are a helpful assistant with access to tools.
```

---

## 3. Write a custom tool

Any class implementing `ToolContract` is accepted as a tool (shown in step 1
above).  Register it in your plugin's tool list.

---

## 4. An overlay for tools

You can add tools at runtime without editing the base manifest by using an
overlay that adds or replaces a plugin's config:

```yaml
# overlays/add-tools.yaml
spec:
  plugins:
    - name: tools
      config:
        extra_tools:
          - module_path: mas.runtime.tools.calculator_tool
            class_name: CalculatorTool
```

```bash
mas-runtime run-agent agent.yaml \
  --flavour flavours/local.yaml \
  --overlay overlays/add-tools.yaml \
  --prompt "What is 2347 × 89?"
```

---

## Summary

| Concept | Description |
|---------|-------------|
| `ToolContract` | Python Protocol: `name`, `description`, `parameters`, `execute()` |
| Tool plugin | A `PluginContract` that injects schemas pre-LLM and dispatches calls post-LLM |
| Overlay | Adds / overrides plugin config without forking the base manifest |

---

## Reference

- [contracts-reference.md](../contracts-reference.md) — full contract catalogue
- [06 — Write a custom plugin](06-custom-plugin.md) — full plugin authoring guide
- [build-an-agent §4 Libraries](../../examples/build-an-agent/README.md#4-libraries----built-in-and-external-tools)

## Next steps

→ **[03 — Memory](03-memory.md)** — give the agent short-term and long-term memory  
→ **[04 — Design patterns](04-design-patterns.md)** — chain-of-thought, ReAct, Reflection

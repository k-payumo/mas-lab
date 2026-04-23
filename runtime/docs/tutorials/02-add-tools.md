# 02 — Add Tools

Equip your agent with callable tools using `ToolContract` and `SkillPlugin`.

> **Prerequisites:** Complete [01 — Hello agent](01-hello-agent.md).

---

## What you will learn

- `ToolContract` — the interface every tool implements
- `SkillPlugin` — the plugin that registers tools and injects them into the LLM context
- How the LLM decides *when* to call a tool (function-calling / tool-use)
- How to add a built-in tool vs. a custom tool

---

## 1. Add SkillPlugin to the manifest

Extend `agent.yaml` from tutorial 01:

```yaml
spec:
  plugins:
    - name: skills
      module_path: mas.runtime.plugins.skill_plugin
      class_name: SkillPlugin
      config:
        tools:
          - module_path: mas.runtime.tools.calculator_tool
            class_name: CalculatorTool
          - module_path: mas.library.standard.sample.verify_fact_tool
            class_name: VerifyFactTool

  system_prompt: |
    You are a helpful assistant with access to tools.
    Use the calculator for maths and verify_fact to check statements.
```

`SkillPlugin` auto-generates the tool schemas and adds them to every LLM call,
so the model knows which tools exist and what arguments each one accepts.

---

## 2. Run with tools

```bash
mas-runtime run-agent agent.yaml \
  --flavour flavours/local.yaml \
  --prompt "What is 2347 × 89? And is it true that Paris is in Germany?"
```

The trace will now contain `tool_call` and `tool_result` events alongside the
normal `llm_call_*` events.

---

## 3. Write a custom tool

Any class implementing `ToolContract` is accepted:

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

Register it in the manifest:

```yaml
- module_path: my_tools.word_count_tool
  class_name: WordCountTool
```

---

## 4. An overlay for tools

You can add or remove tools at runtime without editing the base manifest,
using an overlay file:

```yaml
# overlays/add-filesystem-tools.yaml
spec:
  plugins:
    - name: skills
      config:
        tools:
          - module_path: mas.runtime.tools.file_read_tool
            class_name: FileReadTool
```

```bash
mas-runtime run-agent agent.yaml \
  --flavour flavours/local.yaml \
  --overlay overlays/add-filesystem-tools.yaml \
  --prompt "How many lines are in README.md?"
```

---

## Summary

| Concept | Description |
|---------|-------------|
| `ToolContract` | Python Protocol: `name`, `description`, `parameters`, `execute()` |
| `SkillPlugin` | Registers tools, generates LLM schemas, dispatches calls |
| Overlay | Adds / overrides tools without forking the base manifest |

---

## Reference

- [contracts-reference.md](../contracts-reference.md) — full contract catalogue
- [build-an-agent §4 Libraries](../../examples/build-an-agent/README.md#4-libraries----built-in-and-external-tools)

## Next steps

→ **[03 — Memory](03-memory.md)** — give the agent short-term and long-term memory  
→ **[04 — Design patterns](04-design-patterns.md)** — chain-of-thought, ReAct, Reflection

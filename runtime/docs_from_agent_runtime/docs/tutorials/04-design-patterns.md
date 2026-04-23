# 04 — Apply Design Patterns via Overlays

Switch your agent from bare LLM calls to Chain-of-Thought, ReAct, or
Reflection by adding a single overlay — no changes to the base manifest.

> **Prerequisites:** Complete [02 — Add tools](02-add-tools.md).

---

## What you will learn

- What a design-pattern plugin (`dp_*.py`) does
- How overlays compose on top of a base manifest
- Concrete examples: CoT, ReAct, Reflection
- How to combine patterns

---

## 1. The overlay mechanism

An overlay is a partial manifest that is *merged* on top of `agent.yaml` at
run-time:

```
agent.yaml                      (base: tools, memory, system prompt)
  + overlays/cot_balanced.yaml  (injects CoT instruction into prompts)
  ──────────────────────────────
  = effective manifest for this run
```

The base manifest and the overlay live in separate files, so you can mix and
match patterns without forking.

---

## 2. Chain-of-Thought

Create `overlays/cot_balanced.yaml`:

```yaml
# overlays/cot_balanced.yaml
spec:
  plugins:
    - name: dp_cot
      module_path: mas.runtime.plugins.dp_cot_plugin
      class_name: CotPlugin
      config:
        strategy: balanced          # or: minimal | exhaustive
        inject_at: pre_llm_call
```

Run:

```bash
agent-runtime run-agent agent.yaml \
  --flavour flavours/local.yaml \
  --overlay overlays/cot_balanced.yaml \
  --prompt "Is 1031 a prime number? Show reasoning."
```

The agent now thinks step-by-step before producing its final answer.

---

## 3. ReAct (Reason → Act)

```yaml
# overlays/react.yaml
spec:
  plugins:
    - name: dp_react
      module_path: mas.runtime.plugins.dp_react_plugin
      class_name: ReactPlugin
      config:
        max_iterations: 5
```

ReAct requires tools to be present in the base manifest (see tutorial 02).
The agent loops: *Thought → Action (tool call) → Observation → repeat*.

---

## 4. Reflection

```yaml
# overlays/reflection.yaml
spec:
  plugins:
    - name: dp_reflection
      module_path: mas.runtime.plugins.dp_reflection_plugin
      class_name: ReflectionPlugin
      config:
        reflection_rounds: 1        # how many self-critique rounds
```

After producing a first answer the agent critiques it and revises.  Useful for
tasks with high output quality requirements.

---

## 5. Combining patterns

Overlays are applied in order; the last one wins for conflicting keys.
You can stack them:

```bash
agent-runtime run-agent agent.yaml \
  --flavour flavours/local.yaml \
  --overlay overlays/cot_balanced.yaml \
  --overlay overlays/reflection.yaml \
  --prompt "Draft a 3-sentence summary of the Treaty of Westphalia."
```

---

## Summary

| Pattern | Plugin class | When to use |
|---------|-------------|-------------|
| Chain-of-Thought | `CotPlugin` | Reasoning-heavy tasks, maths, logic |
| ReAct | `ReactPlugin` | Tasks requiring tool use + iteration |
| Reflection | `ReflectionPlugin` | High-quality outputs, factual tasks |

---

## Reference

- [design-patterns.md](../design-patterns.md) — full pattern catalogue
- [build-an-agent §5 Overlays](../../examples/build-an-agent/README.md#5-overlays----extend-without-forking)

## Next steps

→ **[05 — Flavours](05-flavours.md)** — configure local / mock / production environments  
→ **[06 — Custom plugin](06-custom-plugin.md)** — write your own hook-based plugin

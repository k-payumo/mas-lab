# 01 — Hello Agent

Build and run your first agent manifest from scratch in five minutes.

> **Prerequisites:** `uv pip install -e agent-runtime` · a valid flavour file.

---

## What you will learn

- Anatomy of a `kind: Workflow` manifest
- Running an agent from the CLI with `agent-runtime run-agent`
- Passing a prompt on the command line vs. stdin

---

## 1. Create the manifest

Create a file `agent.yaml`:

```yaml
apiVersion: mas/v1
kind: Workflow

metadata:
  name: hello-agent
  description: "Minimal conversational agent"
  version: "0.1.0"

spec:
  plugins: []          # no plugins yet — bare LLM call
  system_prompt: |
    You are a helpful assistant. Answer concisely.
```

That's the minimum required structure.  `spec.plugins` is empty, so the agent
makes a direct LLM call without any extra behaviour.

---

## 2. Create a flavour

The flavour separates secrets from the manifest.  Create `flavours/local.yaml`:

```yaml
apiVersion: flavour/v1

spec:
  llm:
    model: openai/gpt-4o-mini
    api_key_env: OPENAI_API_KEY    # name of the env var — never the value
```

---

## 3. Run it

```bash
# Single prompt
agent-runtime run-agent agent.yaml \
  --flavour flavours/local.yaml \
  --prompt "What is the capital of France?"

# Interactive (reads from stdin)
agent-runtime run-agent agent.yaml --flavour flavours/local.yaml
```

The agent prints the LLM response and exits.

---

## 4. Inspect the trace

Every run writes a `traces/events.jsonl` file (relative to the working
directory).  Each line is a structured event:

```jsonb
{"event_type": "llm_call_start", "ts": "...", "prompt": "..."}
{"event_type": "llm_call_end",   "ts": "...", "response": "..."}
```

These traces are the raw material for `mas-lab` evaluations.

---

## Summary

| Concept | Where it lives |
|---------|---------------|
| Agent identity + behaviour | `agent.yaml` — `metadata` + `spec` |
| LLM credentials | `flavours/local.yaml` — `spec.llm.api_key_env` |
| Trace output | `traces/events.jsonl` |

---

## Next steps

→ **[02 — Add tools](02-add-tools.md)** — give the agent CalculatorTool and VerifyFactTool  
→ **[build-an-agent example](../../examples/build-an-agent/README.md)** — full walkthrough with overlays

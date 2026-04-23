# 05 — Flavour Configuration

Wire your agent to different environments (development, CI, production) without
changing the manifest.

> **Prerequisites:** Complete [01 — Hello agent](01-hello-agent.md).

---

## What you will learn

- The `flavour/v1` schema
- `local` vs `mock` vs `benchmark` flavours
- Secrets hygiene: how API keys flow through the system
- Switching flavours at runtime

---

## 1. What a flavour is

A flavour is a separate YAML file that injects environment-specific values —
model name, endpoint, log level — into the running agent.  It is the only
place where secret *names* (`api_key_env`) appear.  The secret *values* never
touch disk.

```
agent.yaml      ←  what the agent does (behaviour, plugins, prompt)
flavour.yaml    ←  how it runs (model, endpoint, key reference)
```

---

## 2. The local flavour

Used for development on a laptop with a public API endpoint:

```yaml
# flavours/local.yaml
apiVersion: flavour/v1

spec:
  llm:
    model: openai/gpt-4o-mini
    api_key_env: OPENAI_API_KEY   # the env var name — not the value

  logging:
    level: DEBUG
    trace_dir: ./traces
```

---

## 3. The mock flavour

For unit tests and CI — no real LLM call, deterministic responses:

```yaml
# flavours/mock.yaml
apiVersion: flavour/v1

spec:
  llm:
    provider: mock
    mock_response: "This is a mock LLM response."

  logging:
    level: WARNING
    trace_dir: /tmp/traces
```

No API key needed.  Runs offline.

---

## 4. The benchmark flavour

Used to run large batches of evaluations.  Typically points to a proxy
(LiteLLM / custom) that routes to the real LLM behind a rate limiter:

```yaml
# flavours/local-benchmark.yaml
apiVersion: flavour/v1

spec:
  llm:
    model: openai/gpt-4o-mini
    api_base: https://proxy.internal/v1     # route through a proxy
    api_key_env: PROXY_API_KEY

  logging:
    level: INFO
    trace_dir: ~/mas-data/benchmark/traces
```

---

## 5. Switching flavours

```bash
# Development
agent-runtime run-agent agent.yaml --flavour flavours/local.yaml

# CI
agent-runtime run-agent agent.yaml --flavour flavours/mock.yaml

# Benchmark
agent-runtime run-agent agent.yaml --flavour flavours/local-benchmark.yaml
```

---

## Security rules

| Rule | Why |
|------|-----|
| Never put key *values* in YAML | Files are committed to git |
| Use `api_key_env` (name only) | Runtime reads the env var at startup |
| Never `export LLM_MODEL=...` for non-secrets | Config belongs in flavour, not env |

---

## Reference

- [plugin-flavours.md](../plugin-flavours.md) — full flavour schema reference
- [build-an-agent §8 Flavours](../../examples/build-an-agent/README.md#8-the-flavours-mechanism)

## Next steps

→ **[06 — Custom plugin](06-custom-plugin.md)** — extend the runtime with your own hook

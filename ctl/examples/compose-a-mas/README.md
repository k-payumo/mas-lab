# compose-a-mas — Connect Agents into a Multi-Agent System

This tutorial takes the single agent you built in
[`agent-runtime/examples/build-an-agent`](../../../agent-runtime/examples/build-an-agent/README.md)
and shows you how to connect multiple agents into a **Multi-Agent System (MAS)**
orchestrated by `mas-ctl`.

> **Prerequisites:**
>
> - Complete the [build-an-agent](../../../agent-runtime/examples/build-an-agent/README.md) tutorial first.
> - `uv pip install -e agent-runtime -e mas-ctl` from the workspace root.
> - A valid `OPENAI_API_KEY` in your environment.

> **Conceptual guide.** The YAML snippets in this tutorial are illustrative —
> the files referenced (`agents/reviewer/agent.yaml`, `workflows/review-pipeline.yaml`)
> are not included in this directory.  For a **fully runnable 4-agent MAS** see
> [`mas-ctl/examples/trip-planner/`](../trip-planner/) and validate it with:
>
> ```bash
> mas-lab check mas-ctl/examples/trip-planner/mas.yaml -v
> ```

---

## Table of contents

1. [From single agent to MAS](#1-from-single-agent-to-mas)
2. [The MAS manifest](#2-the-mas-manifest)
3. [Running the MAS](#3-running-the-mas)
4. [Named scenarios and overlays](#4-named-scenarios-and-overlays)
5. [InfraBundle — composing infrastructure references](#5-infrabundle----composing-infrastructure-references)
6. [Useful mas-ctl commands](#6-useful-mas-ctl-commands)
7. [Going further](#going-further)

---

## 1. From single agent to MAS

A single `kind: Workflow` manifest defines one agent.  When your task requires
several cooperating agents — a writer plus a reviewer, or a planner plus several
executors — you switch to `kind: MAS`.

The `mas-ctl` CLI orchestrates the lifecycle of all agents in a MAS: it starts
them, routes messages between them, applies flavours and overlays, and records
telemetry.

---

## 2. The MAS manifest

```yaml
# mas.yaml
apiVersion: mas/v1
kind: MAS

metadata:
  name: qa-with-reviewer
  description: "Q&A followed by an independent reviewer"

spec:
  agents:
    - ref: ../../../agent-runtime/examples/build-an-agent/agent.yaml
    - ref: agents/reviewer/agent.yaml

  workflow: workflows/review-pipeline.yaml   # path to the agent graph topology

  flavour: flavours/local.yaml
```

### Key fields

| Field | Purpose |
|-------|---------|
| `spec.agents[].ref` | Path to the agent's `kind: Workflow` manifest (relative to `mas.yaml`) |
| `spec.workflow` | Path to the topology YAML, or an inline workflow dict |
| `spec.flavour` | Deployment configuration (LLM endpoint, tools, infra) |

### Workflow topology

The topology file (`spec.workflow`) describes the agent graph:

```yaml
# workflows/review-pipeline.yaml
apiVersion: mas/v1
kind: Workflow

spec:
  type: llm-routed
  entry: qa
  nodes:
    - id: qa
      agent: qa
      role: broker
      delegates_to: [reviewer]

    - id: reviewer
      agent: reviewer
      role: specialist
```

---

## 3. Running the MAS

### 3.1 One-shot prompt

```bash
mas-ctl run-mas mas.yaml \
  --prompt "What is the boiling point of water at altitude?"
```

`mas-ctl run-mas` accepts both `kind: Workflow` (single agent) and `kind: MAS`
manifests.  For a `kind: Workflow` it is equivalent to `mas-runtime run-agent`.

### 3.2 Read the prompt from stdin

```bash
echo "Explain quantum entanglement." | mas-ctl run-mas mas.yaml
```

### 3.3 Selecting a flavour

```bash
mas-ctl run-mas mas.yaml \
  --flavour flavours/local.yaml \
  --prompt "Is 17 a prime number?"
```

### 3.4 Loading secrets from a .env file

```bash
mas-ctl run-mas mas.yaml \
  --env .env \
  --prompt "List the continents in order of area."
```

The `.env` file should contain only secret values:

```dotenv
OPENAI_API_KEY=sk-...
```

---

## 4. Named scenarios and overlays

A **scenario** is a named overlay that lives next to the MAS manifest.  It lets
you switch the whole system behaviour (baseline, stress-test, fault-injection)
without modifying any YAML:

```
mas.yaml
scenarios/
  baseline.yaml
  budget-overrun.yaml
  privilege-check.yaml
```

```bash
# Run the baseline scenario
mas-ctl run-mas mas.yaml --scenario baseline --prompt "Plan a trip to Tokyo."

# Run with a stress-test scenario
mas-ctl run-mas mas.yaml --scenario budget-overrun --prompt "Plan a trip to Tokyo."
```

See the [`trip-planner`](../trip-planner/) example for a full set of scenarios.

---

## 5. InfraBundle — composing infrastructure references

An `InfraBundle` composes multiple infrastructure references into a single name
that any flavour can reference.

### 5.1 The workspace bundle

```yaml
# config/infra/base.yaml
apiVersion: infra/v1
kind: InfraBundle

metadata:
  name: base
  bundle_id: team:base

spec:
  includes:
    - team:llm-proxy       # → config/infra/llm-proxy.yaml
    - team:mcp-registry    # → config/infra/mcp-registry.yaml
    - team:secrets         # → config/infra/secrets-provider.yaml
    - team:neo4j           # → config/infra/neo4j.yaml
```

Reference a bundle in any flavour:

```yaml
spec:
  infra_refs:
    - team:llm-proxy     # only the proxy is needed for most agents
```

### 5.2 LLM proxy configuration

```yaml
# config/infra/llm-proxy.yaml
apiVersion: infra/v1
kind: LLMProxy

metadata:
  name: outshift-proxy
  bundle_id: team:llm-proxy

spec:
  proxy:
    api_base: https://litellm.prod.outshift.ai/v1
    api_key_env: OPENAI_API_KEY      # resolved at runtime from env

  models:
    allowed:
      - vertex_ai/gemini-3-pro-preview
      - azure/gpt-4o
      - azure/gpt-4o-mini
      - bedrock/global.anthropic.claude-sonnet-4-5-20250929-v1:0
      - bedrock/amazon.titan-embed-text-v2:0
    defaults:
      llm: vertex_ai/gemini-3-pro-preview
      embed: bedrock/amazon.titan-embed-text-v2:0
```

The `api_base` and model list are fully declarative.  The only secret is the API
key, referenced by env-var name — never the value itself.

### 5.3 Local credentials

Create a `.env` file (gitignored) with secrets only:

```dotenv
# .env — NEVER commit this file
OPENAI_API_KEY=sk-team-key-xxxxxxxxxxxx
```

For persistent local credentials the workspace uses
`config/secrets/personal-tokens.yaml` (gitignored).

---

## 6. Useful mas-ctl commands

```bash
# List available flavours
mas-ctl flavour list

# Show what a flavour resolves to (all merged values)
mas-ctl flavour show local

# List all env-var secrets referenced by a manifest
mas-ctl secrets list

# Inspect an infra bundle
mas-ctl infra show team:llm-proxy

# Validate a MAS manifest without running it
agent-runtime validate mas.yaml --kind mas
```

---

## Going further

| Resource | What it covers |
|----------|----------------|
| [`trip-planner`](../trip-planner/) | Real 4-agent pipeline with scenarios |
| [`user-emulation-mas-statemachine`](../user-emulation-mas-statemachine/) | State-machine orchestration pattern |
| [`mas-ctl/README.md`](../../README.md) | Full `mas-ctl` CLI reference |

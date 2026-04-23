# Agent Manifest Schema Reference

Complete specification for agent manifest YAML/JSON files used with `AgentBuilder` and `agent-runtime run-agent`.

## Overview

An agent manifest is a declarative configuration that defines:

- Agent identity and metadata
- LLM model and configuration
- Plugins and their configuration
- Tools available to the agent
- Memory and context settings
- Observability and logging

## Root Schema

```yaml
# agent.yaml
apiVersion: "mas.framework/v1"
kind: "Agent"
metadata:
  name: "my-agent"
  version: "1.0.0"
spec:
  # LLM Configuration
  llm:
    model: "openai/gpt-4"
    api_key_env: "OPENAI_API_KEY"
    temperature: 0.7
    max_tokens: 2048

  # Plugins (executed in order)
  plugins:
    - module_path: "mas.runtime.plugins.memory_plugin"
      enabled: true
      config:
        backend: "in-memory"
    - module_path: "my_company.plugins.custom_plugin"
      enabled: true
      config:
        param1: "value1"

  # Tools (skill library)
  tools:
    - module_path: "mas.runtime.tools.calculator"
    - module_path: "my_company.tools.domain_search"

  # Design pattern overlay
  design_pattern: "cot"  # or: "react", "reflection", "tree_of_thoughts"

  # Context & memory limits
  context:
    max_tokens: 4096
    max_history: 10
```

## LLM Configuration (`spec.llm`)

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `model` | string | ✅ | Model identifier: `provider/model-name` (e.g., `openai/gpt-4`, `anthropic/claude-3-opus`, `vertex_ai/gemini-2-pro`) |
| `api_key_env` | string | ✅ | Environment variable name containing the API key (never hardcode secrets) |
| `api_base` | string | ❌ | Custom API endpoint (e.g., for proxy or self-hosted models) |
| `temperature` | float | ❌ | Sampling temperature (0.0–2.0). Default: 0.7 |
| `max_tokens` | int | ❌ | Max tokens in LLM response. Default: 2048 |
| `top_p` | float | ❌ | Nucleus sampling parameter (0.0–1.0) |

## Plugins (`spec.plugins[]`)

Each plugin is a contract implementation loaded at runtime.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `module_path` | string | ✅ | Python module path to plugin class (e.g., `mas.runtime.plugins.memory_plugin.MemoryPlugin`) |
| `enabled` | bool | ❌ | If `false`, plugin is skipped. Default: `true` |
| `config` | object | ❌ | Plugin-specific configuration (plugin defines schema) |

### Built-in Plugins

| Plugin | Purpose | Config |
| --- | --- | --- |
| `mas.runtime.plugins.memory_plugin` | Session & persistent memory | `backend: "in-memory"` or `"redis"` |
| `mas.runtime.plugins.otel_plugin` | OpenTelemetry observability | `exporter: "console"` or `"jaeger"` |
| `mas.runtime.plugins.governance_plugin` | Tool governance & allowlisting | `mode: "whitelist"`, `tools: [...]` |

### Custom Plugin Example

```yaml
plugins:
  - module_path: "my_company.plugins.analytics_plugin"
    enabled: true
    config:
      tracking_endpoint: "https://analytics.example.com"
      sample_rate: 0.1
      enabled_events:
        - "llm_call"
        - "tool_use"
```

## Tools (`spec.tools[]`)

Tools are callable functions available to the agent.

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `module_path` | string | ✅ | Python module path to tool implementation |
| `config` | object | ❌ | Tool-specific configuration |

### Tool Module Requirements

A tool module must export a class implementing `ToolContract`:

```python
# my_company/tools/search.py
from mas.runtime.contracts import ToolContract, ToolInput

class SearchTool(ToolContract):
    name = "web_search"
    description = "Search the web for information"
    
    class Input(ToolInput):
        query: str
        num_results: int = 10
    
    async def execute(self, input: Input) -> str:
        # Perform search
        return results
```

Then reference in manifest:

```yaml
tools:
  - module_path: "my_company.tools.search.SearchTool"
```

## Design Pattern Overlay (`spec.design_pattern`)

Apply a chain-of-thought or reasoning pattern to the agent's prompt and behavior.

| Pattern | Effect |
| --- | --- |
| `cot` | Chain-of-Thought: Decompose into steps before acting |
| `react` | ReAct: Reason about observations and take actions |
| `reflection` | Add reflection loop after each action |
| `tree_of_thoughts` | Explore multiple reasoning paths |
| `none` | No overlay (raw LLM behavior) |

## Context & Memory (`spec.context`)

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `max_tokens` | int | 4096 | Maximum tokens in context window |
| `max_history` | int | 10 | Number of turns to keep in history |
| `compaction_strategy` | string | `"sliding"` | How to manage context: `"sliding"` or `"summary"` |

## Example Manifests

### Minimal Agent

```yaml
apiVersion: "mas.framework/v1"
kind: "Agent"
metadata:
  name: "simple-agent"
spec:
  llm:
    model: "openai/gpt-4"
    api_key_env: "OPENAI_API_KEY"
```

### Full-Featured Agent

```yaml
apiVersion: "mas.framework/v1"
kind: "Agent"
metadata:
  name: "search-agent"
  version: "2.0.0"
spec:
  llm:
    model: "openai/gpt-4-turbo"
    api_key_env: "OPENAI_API_KEY"
    temperature: 0.5
    max_tokens: 4096

  plugins:
    - module_path: "mas.runtime.plugins.memory_plugin"
      config:
        backend: "redis"
        ttl: 3600
    - module_path: "mas.runtime.plugins.otel_plugin"
      config:
        exporter: "jaeger"
        endpoint: "localhost:6831"
    - module_path: "my_app.plugins.custom_governance"
      config:
        strict_mode: true

  tools:
    - module_path: "my_app.tools.web_search"
    - module_path: "my_app.tools.calculator"
    - module_path: "my_app.tools.database_query"

  design_pattern: "react"

  context:
    max_tokens: 8192
    max_history: 20
```

## Usage

### Load with AgentBuilder

```python
from mas.runtime import AgentBuilder

builder = AgentBuilder.from_manifest("agent.yaml")
agent = builder.build()

# Run agent
output = await agent.run("What is 2 + 2?")
print(output)
```

### Run via CLI

```bash
agent-runtime run-agent agent.yaml --input "What is 2 + 2?"
```

## Validation

Manifests are validated on load:

- All required fields must be present
- Model identifiers must match provider format
- Plugin module paths must be importable
- Tool module paths must implement `ToolContract`

See [plugin-and-tool-authoring.md](../../plugin-and-tool-authoring.md) for extending with custom plugins.

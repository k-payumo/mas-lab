# Agent-Runtime API Reference

Core library API for building and executing agents programmatically.

## Overview

The agent-runtime API provides:

- `AgentBuilder` — declarative agent construction from manifests
- `AgentRuntime` — agent execution engine  
- Plugin system — extend with custom functionality
- Tool library — callable functions available to agents
- Contracts — compose plugins and tools

## AgentBuilder

Factory for creating agents from manifest definitions.

### Methods

#### `from_manifest(path: str | Path) -> AgentBuilder`

Load agent configuration from YAML/JSON.

```python
from mas.runtime import AgentBuilder

builder = AgentBuilder.from_manifest("agent.yaml")
agent = builder.build()
```

**Parameters:**

- `path`: Path to agent.yaml manifest file

**Returns:** `AgentBuilder` instance

**Raises:**

- `FileNotFoundError`: Manifest file not found
- `ValidationError`: Manifest validation failed

---

#### `with_overlay(overlay: str | Path | dict) -> AgentBuilder`

Merge overlay configuration (useful for applying design patterns).

```python
builder = AgentBuilder.from_manifest("agent.yaml")
builder = builder.with_overlay("patterns/cot_balanced.yaml")

# or dict overlay
builder = builder.with_overlay({
    "spec": {
        "design_pattern": "react",
        "llm": {"temperature": 0.5}
    }
})

agent = builder.build()
```

**Parameters:**

- `overlay`: Path or dict of configuration to merge

**Returns:** `AgentBuilder` (chainable)

---

#### `with_llm(model: str, api_key: str | None = None, **kwargs) -> AgentBuilder`

Override LLM configuration.

```python
builder = builder.with_llm(
    model="openai/gpt-4-turbo",
    temperature=0.7,
    max_tokens=2048
)
```

**Parameters:**

- `model`: Model identifier (e.g., `"openai/gpt-4"`)
- `api_key`: API key (if not in env)
- `**kwargs`: Additional LLM options

**Returns:** `AgentBuilder` (chainable)

---

#### `with_tool(tool_class: type[ToolContract]) -> AgentBuilder`

Add a tool programmatically.

```python
from my_company.tools import CustomSearchTool

builder = builder.with_tool(CustomSearchTool)
```

**Parameters:**

- `tool_class`: Class implementing `ToolContract`

**Returns:** `AgentBuilder` (chainable)

---

#### `with_plugin(plugin_class: type[GovernancePlugin]) -> AgentBuilder`

Add a plugin programmatically.

```python
from my_company.plugins import CustomPlugin

builder = builder.with_plugin(CustomPlugin)
```

**Parameters:**

- `plugin_class`: Class implementing contract interface

**Returns:** `AgentBuilder` (chainable)

---

#### `build() -> AgentRuntime`

Construct and return the agent.

```python
agent = builder.build()
```

**Returns:** `AgentRuntime` instance

**Raises:**

- `ValidationError`: Configuration invalid or incomplete
- `ImportError`: Plugin/tool module not found

---

## AgentRuntime

Execution engine for running agents.

### Methods

#### `async run(input: str, **kwargs) -> str`

Execute agent with given input.

```python
from mas.runtime import AgentBuilder

builder = AgentBuilder.from_manifest("agent.yaml")
agent = builder.build()

# Synchronous (for script)
import asyncio
result = asyncio.run(agent.run("What is the capital of France?"))
print(result)

# Or in async context
async def main():
    result = await agent.run("Your question here")
    return result
```

**Parameters:**

- `input`: User query/input text
- `**kwargs`: Optional context (varies by plugin)

**Returns:** Agent's text response

**Raises:**

- `TimeoutError`: Execution exceeded timeout
- `RuntimeError`: Plugin or tool error

---

#### `async step(input: str) -> StepResult`

Execute single agent step (reasoning + optional tool call).

Useful for step-by-step tracing.

```python
step_result = await agent.step("Solve this problem")
print(step_result.reasoning)
print(step_result.tool_calls)
print(step_result.output)
```

**Returns:** `StepResult` with:

- `reasoning: str` — agent's thinking
- `tool_calls: list` — tools invoked
- `output: str` — step output

---

#### `trace(input: str) -> Iterator[Event]`

Get execution trace (events during run).

```python
events = agent.trace("Your question")
for event in events:
    print(f"{event.type}: {event.data}")
```

**Yields:** `Event` objects:

- `type`: `"llm_call"`, `"tool_use"`, `"plugin_hook"`, etc.
- `data`: Event-specific payload

---

#### `config() -> dict`

Get current configuration.

```python
cfg = agent.config()
print(cfg["llm"]["model"])
print(cfg["plugins"])
```

**Returns:** Configuration dict

---

### Properties

#### `model: str`

Current LLM model name.

```python
print(agent.model)  # "openai/gpt-4"
```

---

#### `tools: list[ToolContract]`

Available tools.

```python
for tool in agent.tools:
    print(f"{tool.name}: {tool.description}")
```

---

## Tool Development

### ToolContract

Base class for tool implementation.

```python
from mas.runtime.contracts import ToolContract, ToolInput
from pydantic import Field

class MyTool(ToolContract):
    name = "my_tool"
    description = "What this tool does"
    
    class Input(ToolInput):
        query: str = Field(..., description="Search query")
        limit: int = Field(10, description="Max results")
    
    async def execute(self, input: Input) -> str:
        # Tool logic here
        results = search(input.query, limit=input.limit)
        return json.dumps(results)
```

**Properties:**

- `name: str` — Unique tool identifier
- `description: str` — What tool does (shown to LLM)

**Methods:**

- `execute(input: Input) -> Awaitable[str]` — Tool implementation

**Input Class Requirements:**

- Inherit from `ToolInput`
- Use Pydantic fields with descriptions
- All fields are LLM-visible (shown to agent)

---

### Tool Registration

Reference tool in manifest:

```yaml
spec:
  tools:
    - module_path: "my_company.tools.SearchTool"
    - module_path: "my_company.tools.CalculatorTool"
```

Or programmatically:

```python
from my_company.tools import SearchTool
builder = builder.with_tool(SearchTool)
```

---

## Plugin Development

### Contract Interfaces

Plugins implement one or more contracts:

```python
from mas.runtime.contracts import (
    GovernancePlugin,
    SkillPlugin,
    MemoryPlugin,
    MasOtelPlugin,
)

class MyPlugin(GovernancePlugin):
    """Custom governance enforcement"""
    
    async def check_tool_use(self, tool_name: str, input: dict) -> bool:
        # Return True to allow, False to deny
        return tool_name in self.allowed_tools
```

See [contracts-reference.md](../../contracts-reference.md) for full contract details.

---

## Execution Hooks

Hooks are callback points in agent execution.

```python
from mas.runtime import AgentBuilder

builder = AgentBuilder.from_manifest("agent.yaml")

# Register hook
async def before_llm_call(agent, input_tokens):
    print(f"About to call LLM with {input_tokens} tokens")

builder.on("before_llm_call", before_llm_call)

agent = builder.build()
```

### Hook Events

| Hook | When Fired | Parameters |
| --- | --- | --- |
| `before_llm_call` | Before LLM invocation | `(agent, input_tokens)` |
| `after_llm_call` | After LLM response | `(agent, output_tokens, response)` |
| `before_tool_call` | Before tool execution | `(agent, tool_name, tool_input)` |
| `after_tool_call` | After tool execution | `(agent, tool_name, result)` |
| `on_error` | When error occurs | `(agent, exception)` |

---

## Configuration

### Via Manifest (YAML)

```yaml
# agent.yaml
spec:
  llm:
    model: "openai/gpt-4"
    api_key_env: "OPENAI_API_KEY"
    temperature: 0.7
  tools:
    - module_path: "my_tools.SearchTool"
```

See [agent-manifest.md](../schemas/agent-manifest.md) for complete schema.

### Via Builder (Python)

```python
from mas.runtime import AgentBuilder

agent = (
    AgentBuilder.from_manifest("agent.yaml")
    .with_llm("openai/gpt-4-turbo", temperature=0.5)
    .with_tool(MyTool)
    .build()
)
```

---

## Complete Example

```python
import asyncio
from mas.runtime import AgentBuilder
from mas.runtime.contracts import ToolContract, ToolInput

# Define custom tool
class CalculatorTool(ToolContract):
    name = "calculator"
    description = "Perform mathematical calculations"
    
    class Input(ToolInput):
        expression: str
    
    async def execute(self, input: Input) -> str:
        try:
            result = eval(input.expression)
            return str(result)
        except Exception as e:
            return f"Error: {e}"

# Build agent
builder = AgentBuilder.from_manifest("agent.yaml")
builder = builder.with_tool(CalculatorTool)
agent = builder.build()

# Run agent
async def main():
    response = await agent.run("What is the square root of 16?")
    print(response)

asyncio.run(main())
```

For more details:

- [plugin-and-tool-authoring.md](../../plugin-and-tool-authoring.md)
- [contracts-reference.md](../../contracts-reference.md)
- [design-patterns.md](../../design-patterns.md)

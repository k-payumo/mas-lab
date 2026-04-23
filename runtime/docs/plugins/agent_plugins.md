# Plugins and Agent Composition

## Overview

Plugins add optional capabilities to the MAS runtime. They keep the core runtime
small while letting agent behavior be composed per scenario.

Primary entry points:
- [src/mas_skeleton/agent_plugins/__init__.py](src/mas_skeleton/agent_plugins/__init__.py)
- [src/mas_skeleton/agent_plugins/core](src/mas_skeleton/agent_plugins/core)

## PromptInputPlugin (Prompt Sources)

`PromptInputPlugin` builds the task payload from prompt text or a prompt reference.
The runtime resolves prompt references with a local-first strategy:

- **Local file (dev)**: If a prompt file contains `prompt`, `text`, or `content`,
  the runtime uses that text directly.
- **MCP registry (prod)**: If the prompt file only contains `prompt_id`, the
  runtime fetches the prompt via MCP using that id.

Implementation details:
- Task construction: [src/mas_skeleton/agent_plugins/core/common.py](src/mas_skeleton/agent_plugins/core/common.py)
- Prompt resolution: [src/mas_skeleton/runtime.py](src/mas_skeleton/runtime.py#L288-L338)
- MCP prompt fetch uses `id` (payload key is `name`): [src/mas_skeleton/mcp_http.py](src/mas_skeleton/mcp_http.py#L136-L146)

Example assets:
- Prompt ref file (MCP id): [examples/incident-triage/artifacts/prompts/sre.json](examples/incident-triage/artifacts/prompts/sre.json)
- MCP registry (prompt ids): [examples/incident-triage/mcp-registry.json](examples/incident-triage/mcp-registry.json)

## Plugins Catalog

### Core

- `CapabilityPlugin`: capability flags (`skills`, `memory`, `mcp_tools`, `ontology_alignment`).
- `PromptInputPlugin`: builds task payloads with `prompt` and `prompt_ref`.
- `ReActPlugin`: JSON-only tool/final action protocol helpers.
- `MetricsPlugin`: derives simple metrics from telemetry logs.
- `OntologyAlignmentPlugin`: optional ontology negotiation and telemetry.
- `HumanInteractionPlugin`: emits `human_interaction` events (legacy alias `UserIOPlugin`).

Core plugins live in [src/mas_skeleton/agent_plugins/core](src/mas_skeleton/agent_plugins/core).

### Observability

- `OTelPlugin`: adds optional OpenTelemetry spans and events when OTel is installed.

Source: [src/mas_skeleton/agent_plugins/observability.py](src/mas_skeleton/agent_plugins/observability.py)

### Network

- `A2ACommunicationPlugin`: agent-to-agent messaging and discovery.
- `ToolCallPlugin`: protocol-based tool calls (MCP/HTTP).
- `APIClientPlugin`: generic HTTP API client with telemetry.

Source: [src/mas_skeleton/agent_plugins/network.py](src/mas_skeleton/agent_plugins/network.py)

### Transport

- `TransportPlugin`: base transport abstraction.
- `SLIMPlugin`: semantic layer on top of A2A transport.
- `GRPCPlugin`: placeholder for gRPC transport.
- `HTTPTransportPlugin`: HTTP/REST transport.
- `MailboxPlugin`: async mailbox abstraction.
- `LocalMailboxPlugin`: in-process mailbox implementation.

Source: [src/mas_skeleton/agent_plugins/transport.py](src/mas_skeleton/agent_plugins/transport.py)

### User I/O

- `UserIOPlugin`: base user I/O protocol.
- `CLIUserIOPlugin`: CLI input/output with telemetry.
- `APIUserIOPlugin`: API job-based input/output.
- `GUIUserIOPlugin`: GUI output placeholder (emits events).
- `LocalUserIOPlugin`: zero-dependency stdin/stdout interaction.

Sources:
- [src/mas_skeleton/agent_plugins/user_io.py](src/mas_skeleton/agent_plugins/user_io.py)
- [src/mas_skeleton/agent_plugins/local.py](src/mas_skeleton/agent_plugins/local.py)

### HITL (Human-in-the-Loop)

- `HITLPlugin`: approval/permission/feedback hooks for human oversight.

Source: [src/mas_skeleton/agent_plugins/hitl.py](src/mas_skeleton/agent_plugins/hitl.py)

### Tools

- `MCPToolsPlugin`: MCP tool listing and calls with telemetry.
- `NativeToolsPlugin`: direct Python function tools.
- `LLMToolCallPlugin`: LLM function-call shaping for tool execution.
- `LocalToolsPlugin`: zero-dependency local tool registry.

Sources:
- [src/mas_skeleton/agent_plugins/tools.py](src/mas_skeleton/agent_plugins/tools.py)
- [src/mas_skeleton/agent_plugins/local.py](src/mas_skeleton/agent_plugins/local.py)

### Skills

- `SkillRegistryPlugin`: remote skill discovery/load (agent-skills.io).
- `LocalSkillsPlugin`: local skill registry with explicit implementations.
- `LocalSkillsPluginLocal`: local skills from the zero-dependency bundle.

Sources:
- [src/mas_skeleton/agent_plugins/skills.py](src/mas_skeleton/agent_plugins/skills.py)
- [src/mas_skeleton/agent_plugins/local.py](src/mas_skeleton/agent_plugins/local.py)

### Memory

- `MCPMemoryPlugin`: MCP-based memory store/recall.
- `EpisodicMemoryPlugin`: in-memory episodic buffer with telemetry.
- `LocalMemoryPlugin`: zero-dependency memory storage.

Sources:
- [src/mas_skeleton/agent_plugins/memory.py](src/mas_skeleton/agent_plugins/memory.py)
- [src/mas_skeleton/agent_plugins/local.py](src/mas_skeleton/agent_plugins/local.py)

### Planning and Reasoning

- `PlanningPlugin`: base planning interface.
- `TreeOfThoughtsPlugin`: multi-branch planning API.
- `LocalPlanningPlugin`: mock planning with telemetry.
- `DSPyReasoningPlugin`: DSPy-based reasoning engine.
- `LocalDSPyPlugin`: mock DSPy reasoning for tests.

Sources:
- [src/mas_skeleton/agent_plugins/planning.py](src/mas_skeleton/agent_plugins/planning.py)
- [src/mas_skeleton/agent_plugins/reasoning.py](src/mas_skeleton/agent_plugins/reasoning.py)

### Governance

- `AuthPlugin`: signing and identity verification interface.
- `LocalAuthPlugin`: local mock auth implementation.

Source: [src/mas_skeleton/agent_plugins/governance.py](src/mas_skeleton/agent_plugins/governance.py)

### Perturbation and Testing

- `BiasedBehaviorPlugin`: biased tool output injection.
- `DriftingBehaviorPlugin`: gradual quality degradation.
- `RandomFailurePlugin`: intermittent tool/memory failures.
- `LatencyInjectionPlugin`: simulated latency.
- `PerturbationPlugin`: combined perturbation behavior.

Source: [src/mas_skeleton/agent_plugins/perturbation.py](src/mas_skeleton/agent_plugins/perturbation.py)

### Semantic Negotiation

- `SemanticNegotiationPlugin`: demonstration of hook-driven ontology negotiation.

Source: [src/mas_skeleton/agent_plugins/semantic_negotiation.py](src/mas_skeleton/agent_plugins/semantic_negotiation.py)

## How Agents Are Built

- The runtime loads config, builds MCP/memory clients, and constructs `AgentRuntime`.
- Plugins determine which capabilities are enabled before agent construction.

Core flow: [src/mas_skeleton/runtime.py](src/mas_skeleton/runtime.py).

## Related Protocols

- [A2A protocol](docs/protocols/a2a.md)
- [MCP protocol](docs/protocols/mcp.md)
- [Skills schema](docs/protocols/skills.md)
- [Observe SDK](docs/protocols/observe-sdk.md)
- [Instrumentation tools](docs/instrumentation/index.md)

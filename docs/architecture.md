# Architecture & Design Philosophy

<<<<<<< HEAD
=======
**⚠️ DEPRECATED**: This document describes the legacy mixin-based architecture. The framework has migrated to a **Plugin Registry** system. See the current implementation in `mas-framework/mf-runtime/src/mf_runtime/plugin_registry.py`.

---

## Legacy: Mixin-Based Composition (Deprecated)

>>>>>>> a3dd958 (initial: MAS Framework - Clean modular architecture)
`mf-framework` (mas-skeleton) is designed as a **Meta-Framework**. Unlike monolithic frameworks that impose a specific runtime (like LangGraph or AutoGen), `mf-framework` provides a composable skeleton that standardizes how agent capabilities are built, observed, and deployed.

## Core Abstractions

### 1. The Minimal Unit: `BaseAgent`
The foundational atom of the framework is intentionally empty of logic.
```python
class BaseAgent:
    def __init__(self, agent_id: str, recorder: Optional[Any] = None, **kwargs):
        self.agent_id = agent_id
        self.recorder = recorder
```
*   **Identity (`agent_id`)**: The only required state.
*   **Observability (`recorder`)**: A generic sink for events. This protocol-first approach ensures that observability is a first-class citizen, not an afterthought.

### 2. Composition over Configuration
Capabilities are added via **Mixins**. We leverage Python's **Cooperative Multiple Inheritance** (via `super()` and MRO) to layer behaviors.

#### The Mixin Taxonomy (Dimensions of Agency)
Agents are constructed by composing mixins from orthogonal categories. This taxonomy allows specialized teams (InfoSec, DevOps, AI Research) to contribute mixins independently.

**1. Transport & I/O (The Interface Layer)**
*Handles how the agent communicates with the outside world.*
*   `LocalUserIOMixin`: Direct stdin/stdout interaction (CLI).
*   `A2ACommunicationMixin`: Agent-to-Agent protocol implementation.
*   `HTTPTransportMixin` / `GRPCMixin`: Network transport bindings.
*   `SLIMMixin`: Semantic Layer for Inter-agent Messaging wrapper.

**2. Cognition & Logic (The Control Plane)**
*Defines the agent's reasoning loop and decision-making process.*
*   `ReActMixin`: Implements the Observation-Reasoning-Action loop.
*   `SemanticNegotiationMixin`: Negotiates protocols and capabilities with other agents.
*   `OntologyAlignmentMixin`: Aligns semantic concepts across different agent ontologies.

**3. Capabilities & State (The Data Plane)**
*Manages the tools, knowledge, and context the agent operates on.*
*   `LocalToolsMixin`: Python function registry.
*   `MCPToolsMixin`: Connects to remote Model Context Protocol servers.
*   `LocalMemoryMixin`: Abstract interface for STM/LTM (Short/Long Term Memory).
*   `LocalSkillsMixin`: Domain-specific business logic libraries.

**4. Governance & Safety (The Safety Layer)**
*Enforces constraints and policies typically required by platform teams.*
*   `HITLMixin`: Human-in-the-Loop intervention logic.
*   `HITLGovernanceMixin`: Extended governance policies requiring approval.
*   `BiasedBehaviorMixin` / `PerturbationMixin`: Testing mixins to stress-test governance by injecting faults.

**5. Observability (The Insight Layer)**
*Provides visibility without changing business logic.*
*   `OTelMixin`: OpenTelemetry traces for distributed systems.
*   `MetricsMixin`: Prometheus/StatsD metrics export.

<<<<<<< HEAD
=======
### Deployment Flavours (Metadata-Driven)
We encode environment requirements as **flavour metadata** rather than specialized runtime classes.
The flavour registry enumerates the only configurations that satisfy both local and production
requirements, and the builder composes the agent accordingly.

**Local requirements**
*   No external infrastructure required.
*   Deterministic, reproducible runs for debugging.
*   File-based observability.
*   Local tool execution.

**Production requirements**
*   Remote MCP tools and network transports.
*   Governance/auth policies enabled.
*   OpenTelemetry traces.
*   Configurable LLM backends and credentials.

**Resolution**
*   Each flavour maps required layers (L10/L9/L8/L4) to concrete mixins and parameters.
*   Flavours are documented as metadata (see `mas.runtime/flavours.py`) and validated by the builder.

>>>>>>> a3dd958 (initial: MAS Framework - Clean modular architecture)
### 3. The Lifecycle Hook System (`hooks.py`)
To allow mixins to interact without tight coupling, we implement an Event-Driven Hook System. This is not just for logging—it's for **manipulating** the flow of execution.

**Key Hook Points:**
*   `pre_execution` / `post_execution`: Setup/Teardown.
*   `pre_prompt_build` / `post_prompt_build`: **Context Manipulation**. Inject memories, few-shot examples, or compress instructions.
*   `pre_llm_call` / `post_llm_call`: **Inference Middleware**. Modify parameters, mock responses, or scrub PII from outputs.
*   `pre_tool_call` / `post_tool_call`: **Capability Governance**. Block tools, modify arguments, or require human approval.

## Rationalizing the Stack: The Agentic OSI Model
The framework rationalizes agent development by extending the standard OSI model concept. We view agents as operating on "Layers 8, 9, and 10":

1.  **Transport (Layers 4-7)**: Handling HTTP, JSON, Queues. (Infrastructure)
2.  **Cognition (Layer 8)**: The reasoning loop (`ReActMixin`). (Application Logic)
3.  **Capabilities (Layer 9)**: Tools and Memory (`MCPToolsMixin`). (Data/Skills)
4.  **Governance (Layer 10)**: Safety and Policy (`HITLGovernanceMixin`). (Social/Legal)

## Mixin Inventory & Status
The following table tracks the implementation status of mixins against the Agentic OSI model.

| OSI Layer | Category | Mixin Class | Status | Description |
|---|---|---|---|---|
| **L10: Governance** | Human Oversight | `HITLMixin` | ✅ Implemented | Request approval, intervention hooks. |
| **L10: Governance** | Policy | `HITLGovernanceMixin` | ✅ Implemented | Enforce policy checks before actions. |
| **L10: Governance** | Adversarial | `BiasedBehaviorMixin` | ✅ Implemented | Inject systematic bias to test monitoring. |
| **L10: Governance** | Resilience | `PerturbationMixin` | ✅ Implemented | Inject random faults and drift. |
| **L9: Capabilities** | Skills | `LocalSkillsMixin` | ✅ Implemented | Registry for local Python functions. |
| **L9: Capabilities** | Tools | `MCPToolsMixin` | ✅ Implemented | Client for Model Context Protocol. |
| **L9: Capabilities** | Tools | `NativeToolsMixin` | ✅ Implemented | Support for pure Python toolsets. |
| **L9 Capabilities** | Tools | `LLMToolCallMixin` | ✅ Implemented | Logic for formatting LLM tool calls. |
| **L8: Cognition** | Reasoning | `ReActMixin` | ✅ Implemented | Observation-Reasoning-Action loop. |
| **L8: Cognition** | Semantics | `SemanticNegotiationMixin` | ✅ Implemented | Negotiate meaning/protocols. |
| **L8: Cognition** | Semantics | `OntologyAlignmentMixin` | ✅ Implemented | Align diverse ontologies. |
| **L8: Cognition** | Memory | `LocalMemoryMixin` | ✅ Implemented | Local in-memory store. |
| **L7: Application** | Interaction | `CLIUserIOMixin` | ✅ Implemented | Command-line interface interaction. |
| **L7: Application** | Interaction | `APIUserIOMixin` | ✅ Implemented | REST API interface wrapper. |
| **L7: Application** | Client | `APIClientMixin` | ✅ Implemented | Generic API consumption. |
| **L4-6: Transport** | Protocol | `SLIMMixin` | ✅ Implemented | Semantic Layer messaging. |
| **L4-6: Transport** | Wire | `HTTPTransportMixin` | ✅ Implemented | HTTP/2 transport binding. |
| **L4-6: Transport** | Wire | `GRPCMixin` | ✅ Implemented | gRPC transport binding. |
| **Ops** | Telemetry | `OTelMixin` | ✅ Implemented | OpenTelemetry integration. |
| **Ops** | Metrics | `MetricsMixin` | ✅ Implemented | Metrics collection. |

### Gap Analysis & Roadmap
The following mixins are planned to complete the "Internet of Agents" vision:

*   **Identity & Auth (L10)**: `AuthMixin` for cryptographic identity verification between agents.
*   **Distributed Memory (L9)**: `RedisMemoryMixin` or `VectorDBMixin` for shared/persistent state.
*   **Advanced Planning (L8)**: `TreeOfThoughtsMixin` or `HierarchicalPlanningMixin` for complex tasks.
*   **Async Transport (L4)**: `MailboxMixin` (AMQP/Kafka) for disruption-tolerant networking.

## Expandability & Plugins

The framework is designed to be a "Plugin Container".

### decoupling Platform, Tooling, and Logic
*   **Platform**: Handled by **Runtime Mixins** (e.g., `AgentRuntime` in the `components/` folder) which provide the web server, queue consumers, etc.
*   **Tooling**: Abstracted via the `ToolsMixin` interface. Whether tools come from a local file or a remote MCP server is transparent to the agent logic.
*   **User Logic**: Implemented in the Agent's specific class or `SkillsMixin`.

### Native Observability
All mixins auto-instrument themselves via the `OTelMixin`. When a mixin method is called, it automatically starts a span, meaning that tracing is "free" for the developer.

## Perturbation & Benchmarking
Uniquely, `mf-framework` includes **Active Testing** capabilities via `PerturbationMixin`.

*   **Chaos Engineering**: `RandomFailureMixin` and `LatencyInjectionMixin` allow testing agent resilience.
*   **Bias Testing**: `BiasedBehaviorMixin` allows testing how downstream components handle skewed data.
*   **A/B Testing**: `ABTestMixin` allows dynamic reconfiguration of agent capabilities at runtime.

This makes the framework not just a tool for *building* agents, but a lab for *evaluating* them.
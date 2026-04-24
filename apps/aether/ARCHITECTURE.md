# Aether Agents MAS: Architecture & Implementation Guide

This document benchmarks the implementation of the **Aether Agents MAS** using the `mas-framework` and `agent-runtime`. It details how we leverage modern agentic best practices, plugin architectures, and declarative definitions to ship a scalable Change Management Verification system.

## 1. Core Philosophy: Declarative & Composable

The architecture shifts away from monolithic "Agent Classes" toward **Agents as Declarative Configurations**. An agent is defined by *what it has access to*, not *how it runs loops*.

### The Agent Manifest
The `AgentManifest` is the single source of truth. It does not contain runtime logic. It defines:
1.  **Identity**: Name, description, version.
2.  **Plugins**: The capabilities (A2A, Memory, Skills).
3.  **Dependencies**: Infrastructure requirements (Tenant IDs, API tokens).

**Benefit**: This allows the `mas-ctl` to instantiate agents in any environment (local, Docker, Kubernetes) without changing the agent's code.

## 2. Leveraged Technologies & Patterns

We utilize `agent-runtime` as the kernel, extending it only where domain specificity is required.

### 2.1 Plugin System (The "Hook Algebra")
Everything is a plugin. Agents are composed of plugins that bind to lifecycle hooks (`on_start`, `pre_step`, `post_step`).

*   **A2A Plugin (`mas.runtime.a2a_plugin`)**: Handles asynchronous messaging (SLIM protocol).
*   **LlamaIndex Tool Plugin (`mas.runtime.llamaindex_tools_plugin`)**: Manages tool execution, argument validation, and now **MCP Integration**.
*   **Memory Plugin (`mas.runtime.memory_plugin`)**: Handles short-term and semantic memory.

### 2.2 Model Context Protocol (MCP) as the Universal Connector
We adopt MCP (Model Context Protocol) as the standard for all external interactions.
*   **Tools as MCP**: APIs (ServiceNow, NDM) are exposed as MCP Servers. The agent connects via `BasicMCPClient`.
*   **Prompts as MCP**: System prompts are fetched from an MCP Prompt Registry, allowing "PromptOps" (versioning, hot-swapping) without redeploying code.
*   **Skills as MCP**: *Proposed expansion* (see Skills Library section).

### 2.3 RAG-based Procedural Memory (Skills)
Instead of stuffing complex rules into the System Prompt (Context Window pollution), we implement **Dynamic Skills**:
*   Rules, templates, and procedures are **Markdown Documents**.
*   A `AgentSkillsPlugin` indexes these documents (Vector Store).
*   Agents "consult" their skills on-demand using RAG.

## 3. Key Deliverables (Artifacts)

In this architecture, shipping "Aether" means shipping these distinct artifacts:

| Artifact Type | Description | Location |
| :--- | :--- | :--- |
| **Manifests** | Python configurations defining Agent Composition. | `src/aether_mas/agents/*.py` |
| **Tool Implementations** | Python functions exposing domain logic (NDM queries). | `src/aether_mas/skills/*_tools.py` |
| **Knowledge Base** | Markdown files defining *how* to perform tasks. | `skills/markdown/*.md` |
| **Prompts** | Lightweight identity & objective definitions. | `prompts/*.yaml` (migrating to MCP) |

## 4. The Change Management Verification Skills Library

A specific focus of Aether is ensuring network safety during changes. We built a specialized **Skills Library** for this domain.

### Structure
1.  **Impact Assessment Skills**:
    *   *Change Decomposition*: Rules for breaking down high-level intents (e.g., "Add BGP peer") into atomic network operations.
    *   *Reachability Logic*: Hard-coded logic for determining verifying reachability (e.g., "Test A->B and B->A for bidirectional flows").
    *   *Topology Analysis*: Checklists for verifying up/downstream dependencies.

2.  **Test Planning Skills**:
    *   *Protocol Safety*: Strict rules for routing verification (e.g., "Check Neighbor ADJ-RIB-IN, not just local RIB").
    *   *Summarization Logic*: Algorithms for validating prefix aggregation (Null0 check, Specific suppression).
    *   *Exclusion Lists*: What *not* to test (avoiding false positives).

### From Files to MCP
Currently, these are Markdown files on disk. The roadmap moves this to **MCP Resources**:
*   **URI**: `mcp://aether-skills/impact_assessment/templates/report`
*   **Benefit**: Centralized management of compliance rules. An update to the MCP server instantly updates behavior for all deployed agents.

## 5. Migration: Old vs. New Architecture

We successfully migrated `aether-agent-mas` from a legacy monolithic adapter pattern to this new declarative standard.

### The "Old" Way (Legacy)
*   **Wrappers everywhere**: `CompatRuntime`, `TaskAdapters`.
*   **Tight Coupling**: Skills imported `Runtime` classes directly.
*   **Massive Prompts**: 500+ line prompts containing all logic.
*   **Custom Discovery**: Bespoke mechanisms to find tools.

### The "New" Way (Modern)
*   **Composition**: `BaseAgent` + `Plugins`. No wrappers.
*   **Loose Coupling**: Skills are pure Python functions (Tools) or Text (Knowledge). They rely on Dependency Injection for access to A2A.
*   **Minimal Prompts**: Prompts only define Identity. Logic is retrieved via `consult_skills`.
*   **Standard Discovery**: Tools are registered via LlamaIndex abstractions.

### Benefits
1.  **Testability**: Tools can be unit tested in isolation from the agent loop.
2.  **Observability**: `agent-runtime` provides OTel tracing for every plugin hook automatically.
3.  **Maintainability**: A junior developer can add a Markdown rule without touching Python code.
4.  **Reusability**: The `AgentSkillsPlugin` is generic and can be moved to `agent-runtime` core.

### Reusable Components Developed
*   **`AgentSkillsPlugin`**: A RAG-backed tool provider.
*   **`AetherA2APlugin`**: A specialized configuration of the standard A2A plugin for Broadcast/Delegate patterns.
*   **Refactored Tools**: Clean separation of `ask_network_query_agent` from the underlying transport.

---

*This architecture standardizes Aether on the `mas-framework`, ensuring it is ready for Kubernetes deployment, scale, and rigorous compliance auditing.*

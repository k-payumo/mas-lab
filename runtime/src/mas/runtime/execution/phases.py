"""Runtime execution phases — canonical boundary between assembly and execution.

The MAS runtime has two distinct phases:

ASSEMBLY (manifest → wired agent graph)
    Inputs: mas.yaml, agent.yaml, overlay.yaml, flavour.yaml
    Outputs: AgentRuntime instances with all plugins registered
    Performed by: AgentBuilder, MasRuntime._build_agents, contract_binders
    Invariant: NO LLM calls, NO tool dispatch, NO side-effects

EXECUTION (wired graph → task results)
    Inputs: AgentRuntime instance + task dict (prompt, session_id, …)
    Outputs: AgentResponse (content, tool_results, usage, events)
    Performed by: AgentRuntime.handle_task → _execute_llm_loop (Mealy machine)
    Invariant: NO manifest parsing, NO plugin registration

The UI MUST wait for assembly to complete before dispatching tasks.
The control/governance plugins are BOUND during assembly but EVALUATED during execution.
"""

from enum import Enum


class RuntimePhase(str, Enum):
    """Current phase of a runtime instance.

    Exposed via AgentRuntime.phase so external systems (UI, debugger, HITL)
    can query whether the agent is still being wired or is actively processing.
    """

    INIT = "init"                # AgentRuntime created, not yet configured
    ASSEMBLY = "assembly"        # Plugins being registered, contracts bound
    READY = "ready"              # Assembly complete, waiting for tasks
    EXECUTING = "executing"      # Inside handle_task / _execute_llm_loop
    PAUSED = "paused"            # Execution suspended (HITL / debugger)
    TERMINATED = "terminated"    # Agent shutdown, no further tasks accepted


class AssemblyStage(str, Enum):
    """Sub-stages within the assembly phase (for progress reporting)."""

    MANIFEST_LOAD = "manifest_load"
    PLUGIN_REGISTRATION = "plugin_registration"
    CONTRACT_BINDING = "contract_binding"
    DELEGATION_WIRING = "delegation_wiring"
    VALIDATION = "validation"


class ExecutionStage(str, Enum):
    """Sub-stages within the execution phase (for observability)."""

    CONTEXT_ASSEMBLY = "context_assembly"
    LLM_CALL = "llm_call"
    TOOL_DISPATCH = "tool_dispatch"
    DELEGATION = "delegation"
    RESPONSE_SYNTHESIS = "response_synthesis"

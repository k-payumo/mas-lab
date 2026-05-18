"""Contract Interfaces — three-level taxonomy.

Paper Reference: Section 4 — "Contracts and Invariants"

═══════════════════════════════════════════════════════════════════════════════
CONTRACT TAXONOMY
═══════════════════════════════════════════════════════════════════════════════

    ContractBase (auto-registers into ContractRegistry)
    ├── CapabilityContract      — WHAT the agent can access
    │   (14 contracts)
    ├── OrchestrationContract   — HOW control flows between agents
    │   (1 contract)
    └── GovernanceContract      — POLICY over capabilities
        (4 contracts, including RoutingContract ROADMAP F2)

Capability contracts define resource boundaries.  Plugins implement them.
Orchestration contracts govern execution topology.  One is active per MAS run.
Governance contracts enforce constraints.  The runtime applies them cross-cuttingly.

─────────────────────────────────────────────────────────────────────────────
CAPABILITY CONTRACTS  (contracts/capability/)
─────────────────────────────────────────────────────────────────────────────
  "tool"          ToolContract          Tool execution boundary
  "prompt"        PromptContract        Prompt template fetching
  "memory"        MemoryContract        Memory read/write
  "sensor"        SensorContract        World → agent inbound signals
  "session"       SessionContract       Durable per-contact session state
  "execution"     ExecutionSessionContract  Mealy execution state checkpoint (resilience)
  "transport"     TransportContract     Inter-agent messaging (SLIM)
  "message"       MessageContract       Simple message send
  "recorder"      RecorderContract      Observability / telemetry
  "control"       ControlContract       Pause / resume / abort / steer
  "shared_context" SharedContextContract  Multi-agent shared state
  "delegation"    DelegationContract    Agent-as-tool
  "model_access"  ModelAccessContract   Model selection / routing
  "context"       ContextContract       Prompt assembly
  "llm"           LLMContract           Direct LLM call
  "dp"            DesignPatternContract Reasoning pattern realizability

─────────────────────────────────────────────────────────────────────────────
ORCHESTRATION CONTRACTS
─────────────────────────────────────────────────────────────────────────────
  "workflow"    WorkflowContract      Execution topology (dynamic, supervised, sequential…)

  Key distinction from CapabilityContract:
    CapabilityContract  → resource boundary (POSIX syscall surface)
    OrchestrationContract → control-flow topology (scheduler / dispatch policy)
  WorkflowContract is NOT a resource; it is the workflow driver above resources.

─────────────────────────────────────────────────────────────────────────────
GOVERNANCE CONTRACTS  (contracts/governance/)
─────────────────────────────────────────────────────────────────────────────
  "budget"   BudgetContract   Token / cost / call-rate LIFETIME CEILINGS
  "sandbox"  SandboxContract  Filesystem + shell + network SPATIAL CONSTRAINTS
  "tbac"     TBACContract     Task-scoped RBAC
  "routing"  RoutingContract  Topology / edge policy (abstract; ROADMAP F2)

  Key distinction vs Petri net rate limits:
    Petri net  → FLOW RATE (tokens restored after firing; back-pressure)
    Governance → LIFETIME CEILING (monotone counter; terminal when exhausted)
  See §28 of formal_governance_and_ops.md for the formal proof.

─────────────────────────────────────────────────────────────────────────────
PLUGIN METADATA SYSTEM
─────────────────────────────────────────────────────────────────────────────
Every plugin declares its contract relationships:

    # Style A — decorator (recommended, zero ceremony):
    @plugin
    class MyTool(ToolContract):
        def get_name(self): return "my-tool"
        def execute(self, **kw): return {"ok": True}

    # Style B — explicit ClassVars (advanced use only):
    class MyPlugin(BasePlugin):
        plugin_id   = "my_plugin@v1"
        implements  = ["tool"]           # contract IDs this plugin fulfills
        requires    = ["recorder"]       # contracts that must be wired
        governed_by = ["budget", "sandbox"]  # governance applied to it

Registries:
    ContractRegistry.get("tool")         → ToolContract class
    ContractRegistry.all_governance()    → [BudgetContract, SandboxContract, TBACContract]
    PluginRegistry.all_implementing("tool") → [MCPPlugin, …]
    PluginRegistry.all_governed_by("budget") → [MCPPlugin, …]

─────────────────────────────────────────────────────────────────────────────
SIGNAL FLOW (unchanged)
─────────────────────────────────────────────────────────────────────────────
    SensorEvent → SensorContract.on_pre_sensor_event (hook / filter / PII)
               → AgentState (session_id loaded from SessionContract)
               → LLM step     ← BudgetContract.on_pre_llm_call (ceiling check)
               → ToolContract  ← SandboxContract.on_pre_tool_call (policy check)
               → SensorContract.push_reply (back to channel)

─────────────────────────────────────────────────────────────────────────────
HOOK BASIS  (Paper Section 5)
─────────────────────────────────────────────────────────────────────────────
    ToolContract.call_tool()        → pre_tool_call, post_tool_call
    PromptContract.fetch_prompt()   → pre_prompt_build, post_prompt_build
    MemoryContract.read_memory()    → pre_memory_store, post_memory_store
    MessageContract.send_message()  → pre_agent_communication, post_agent_comm
    ControlContract.steer()         → (queued; consumed in pre_llm_call)
    SensorContract.pull()           → on_pre_sensor_event, on_post_sensor_event
    SessionContract.load/save()              → on_pre_session_access, on_post_session_access
    ExecutionSessionContract.checkpoint()    → on_pre_checkpoint, on_post_checkpoint
    ExecutionSessionContract.load/latest()   → on_pre_restore, on_post_restore
    SandboxContract.on_pre_tool_call() → path/cmd/net check, overlay remap
    BudgetContract.on_pre_llm_call()   → ceiling check
    BudgetContract.on_post_llm_call()  → deduct tokens + cost

See contracts/base.py for ContractBase, CapabilityContract, GovernanceContract,
ContractRegistry and PolicyViolation.
"""

# ── taxonomy base classes ────────────────────────────────────────────────────
from .base import (
    ContractBase,
    CapabilityContract,
    OrchestrationContract,
    GovernanceContract,
    ContractRegistry,
    PolicyViolation,
    BasePlugin,
    plugin,
)

# ── state-machine types re-exported at L3 ───────────────────────────────────
# L4 plugins must import StateEnum / Transition / StateTransitionEvent from
# mas.runtime.contracts (L3 boundary), NOT from mas.runtime.core.state_machine
# (L2) directly.  This ensures the strict L4 → L3 → L2 dependency chain.
from mas.runtime.core.state_machine import (
    StateEnum,
    Transition,
    StateTransitionEvent,
)

# ── capability contracts ─────────────────────────────────────────────────────
from .tool_contract import ToolContract
from .prompt_contract import PromptContract
from .memory_contract import MemoryContract, DummyMemoryStore
from .message_contract import MessageContract
from .recorder_contract import RecorderContract
from .control_contract import ControlContract
from .shared_context_contract import SharedContextContract, LocalSharedContext
from .transport_contract import TransportContract, MessageType, MessagePriority, InMemoryTransport
from .agent_state import AgentState
from .execution_session import ExecutionSession, CallType, PendingCall
from .execution_session_contract import ExecutionSessionContract, InMemoryExecutionStore
from .sensor_contract import SensorContract, SensorEvent
from .session_contract import SessionContract, SessionState, InMemorySessionStore
# ── governance contracts ─────────────────────────────────────────────────────
from .budget_contract import BudgetContract, BudgetExhausted, BudgetInterrupt, BudgetUsage
from .sandbox_contract import SandboxContract, SandboxPolicy, SandboxViolation, IsolationLevel, EgressRule
from .tbac_contract import (
    TBACContract, 
    TBACViolation, 
    LocalTBACPlugin, 
    TaskContext, 
    TaskType
)
from .routing_contract import RoutingContract
from .gateway_contract import (
    GatewayContract,
    ChannelMessage,
    AgentInfo,
    ArrivalPolicy,
    ChannelBinding,
)
from .dp_contract import (
    DesignPatternContract,
    DPState,
    DPAction,
    DPPhase,
    DPViolation,
    validate_dp_contract,
)
from .dp_phase_machine import (
    DPPhaseMachine,
    ValidatedDP,
    DPPhaseViolation,
    GenericMealyMachine,
    PhaseEdge,
    accumulator_phase_machine,
    react_phase_machine,
    event_loop_phase_machine,
    get_builtin_phase_machine,
    check_dp_liveness,
)
from .dp_bisimulation import (
    BisimulationResult,
    is_bisimilar,
    find_distinguishing_trace,
    bisimulation_classes,
    check_bisimulation,
    minimize,
)
from .llm_contract import LLMContract, LLMResponse
from .model_contract import ModelAccessContract, ModelSpec, ModelCatalog
from .content_types import (
    Content,
    ContentPart,
    ContentPartType,
    normalize_content,
    content_to_api,
    content_to_str,
    estimate_content_tokens,
    is_multimodal,
    strip_non_text,
    make_multimodal,
    merge_content,
)
from .context_contract import (
    ContextContract, ContextPart, ContextPlacement, ContextResolver,
    CollectContextRequest, ContextProvenance, ProvenanceOp,
    RetrievalMethod, DecisionAuthority,
)
from .delegation_contract import (
    DelegationContract,
    LocalAgentDelegate,
    A2AAgentDelegate,
)
from .workflow_contract import WorkflowContract
from .evolution_contract import EvolutionContract, EvolutionRecord
from .surface_contract import SurfaceAdapter, SurfaceEnvelope
from .observability_contract import ObservabilityPluginBase, OBSERVABILITY_HOOKS
# ── Factories (canonical location — shims in core/ for backward compat) ────
from .dp_factory import DPFactory
from .cm_factory import CMFactory
from .plugin_factory import PluginFactory

# ── Lazy-loaded OC-parity contracts ───────────────────────────────────────
# ChatContract is NOT imported eagerly to avoid contaminating non-OC paths.
_LAZY_OC_CONTRACTS: dict[str, tuple[str, ...]] = {
    ".chat_contract": ("ChatContract", "ChatMessage", "ChatRoom"),
}

_LAZY_CONTRACT_ATTR: dict[str, str] = {}
for _mod, _names in _LAZY_OC_CONTRACTS.items():
    for _name in _names:
        _LAZY_CONTRACT_ATTR[_name] = _mod


def __getattr__(name: str):
    _mod = _LAZY_CONTRACT_ATTR.get(name)
    if _mod is not None:
        import importlib
        module = importlib.import_module(_mod, __package__)
        return getattr(module, name)
    # Deprecated alias — warn on first access, not on import
    if name == "ContextSourceContract":
        import warnings
        warnings.warn(
            "ContextSourceContract is deprecated; use ContextContract instead. "
            "This alias will be removed in 1.0.",
            DeprecationWarning,
            stacklevel=2,
        )
        return ContextContract
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}. "
        f"Available lazy-loads: {sorted(_LAZY_CONTRACT_ATTR)}"
    )

__all__ = [
    # ── Taxonomy base classes ──────────────────────────────────────────────
    "ContractBase",
    "CapabilityContract",
    "OrchestrationContract",
    "GovernanceContract",
    "ContractRegistry",
    "PolicyViolation",
    "BasePlugin",
    "plugin",
    # ── State-machine types (L2 → L3 re-export, consumed by L4) ───────────
    "StateEnum",
    "Transition",
    "StateTransitionEvent",
    # ── Governance contracts ───────────────────────────────────────────────
    "BudgetContract",
    "BudgetExhausted",
    "BudgetInterrupt",
    "BudgetUsage",
    "SandboxContract",
    "SandboxPolicy",
    "SandboxViolation",
    "IsolationLevel",
    "EgressRule",
    "TBACContract",
    "TBACViolation",
    "LocalTBACPlugin",
    "TaskContext",
    "TaskType",
    "RoutingContract",
    # ── Capability contracts ───────────────────────────────────────────────
    "ToolContract",
    "PromptContract",
    "MemoryContract",
    "DummyMemoryStore",
    "SensorContract",
    "SensorEvent",
    "SessionContract",
    "SessionState",
    "InMemorySessionStore",
    "MessageContract",
    "RecorderContract",
    "ControlContract",
    "SharedContextContract",
    "LocalSharedContext",
    "TransportContract",
    "MessageType",
    "MessagePriority",
    "InMemoryTransport",
    "DelegationContract",
    "LocalAgentDelegate",
    "A2AAgentDelegate",
    # ── Orchestration contracts ────────────────────────────────────────────
    "WorkflowContract",
    # ── Evolution (L8) ─────────────────────────────────────────────────────
    "EvolutionContract",
    "EvolutionRecord",
    # ── Surface adapters (multi-surface) ──────────────────────────────────
    "SurfaceAdapter",
    "SurfaceEnvelope",
    # ── Other capability contracts ─────────────────────────────────────────
    "ModelAccessContract",
    "ModelCatalog",
    "Content",
    "ContentPart",
    "ContentPartType",
    "normalize_content",
    "content_to_api",
    "content_to_str",
    "estimate_content_tokens",
    "is_multimodal",
    "strip_non_text",
    "make_multimodal",
    "merge_content",
    "ModelSpec",
    "ContextContract",
    "ContextPart",
    "ContextPlacement",
    "ContextResolver",
    "CollectContextRequest",
    "DesignPatternContract",
    "DPState",
    "DPAction",
    "DPPhase",
    "DPViolation",
    "validate_dp_contract",
    # ── DPPhaseMachine — L1↔L3 bridge (phase automaton + liveness analysis) ─────
    "DPPhaseMachine",
    "ValidatedDP",
    "DPPhaseViolation",
    "GenericMealyMachine",
    "PhaseEdge",
    "accumulator_phase_machine",
    "react_phase_machine",
    "event_loop_phase_machine",
    "get_builtin_phase_machine",
    "check_dp_liveness",
    # ── DPBisimulation — Hopcroft-Karp bisimilarity + minimization ─────────
    "BisimulationResult",
    "is_bisimilar",
    "find_distinguishing_trace",
    "bisimulation_classes",
    "check_bisimulation",
    "minimize",
    # ── Shared state ──────────────────────────────────────────────────────
    "AgentState",
    # ── Mealy layer session state ─────────────────────────────────────────
    "ExecutionSession",
    "CallType",
    "PendingCall",
    "ExecutionSessionContract",
    "InMemoryExecutionStore",
    # ── Backward compat aliases ───────────────────────────────────────────
    "LLMContract",
    "LLMResponse",    # ── Factories ─────────────────────────────────────────────────────
    "DPFactory",
    "CMFactory",
    "PluginFactory",    # ── Observability contract (hook parity enforcement) ──────────────
    "ObservabilityPluginBase",
    "OBSERVABILITY_HOOKS",
    # ── Chat ──────────────────────────────────────────────────────────────
    "ChatContract",
    "ChatMessage",
    "ChatRoom",
]

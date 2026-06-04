"""Task-Based Access Control (TBAC) Contract.

TBAC provides fine-grained governance at the TASK boundary, not just tool level.

Context:
- MAS need rules INSIDE the system, not just at user boundaries
- Agents must respect rules like individuals (cannot produce results "at all cost")
- Need to verify BOTH results AND how agents reached them

TBAC enforces:
1. Task authorization: "This agent can perform this type of task"
2. Task-scoped permissions: "Within task X, agent can access resources Y"
3. Inter-agent communication rules: "Agent A can message Agent B only in context of task T"
4. Verification: Track task execution trail for compliance

Related Work:
- RBAC (Role-Based): Too coarse (admin/operator/viewer roles)
- ABAC (Attribute-Based): Complex policy language
- TBAC: Natural boundary for agent governance (task = unit of work)

Paper Reference: CAIS 2026 Section on "Governance Inside MAS"
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set

from mas.runtime.contracts.base import (  # noqa: F401
    BasePlugin,  # L3->L3
    GovernanceContract,
    PolicyViolation,
    Cardinality,
)


class TaskType(Enum):
    """Standard task types for TBAC policies."""
    READ_ONLY = "read_only"          # Data retrieval (safe)
    WRITE = "write"                  # State modification (requires approval)
    INCIDENT_RESPONSE = "incident"   # High-stakes operational task
    ANALYSIS = "analysis"            # Computation without side effects
    COMMUNICATION = "communication"  # Inter-agent messaging
    ADMIN = "admin"                 # System administration (restricted)


@dataclass
class TaskContext:
    """Task execution context for TBAC decisions.
    
    Fields:
        task_id: Unique task identifier
        task_type: Type of task (TaskType enum)
        agent_id: Agent executing the task
        initiator: Who requested the task (user ID or agent ID)
        trace_id: OpenTelemetry trace ID for observability
        group: Agent group (for group-scoped policies)
        allowed_tools: Tools permitted in this task scope
        allowed_agents: Agents this task can communicate with
        metadata: Additional context (e.g., data classification, risk level)
    """
    task_id: str
    task_type: TaskType
    agent_id: str
    initiator: str  # User ID or upstream agent ID
    trace_id: Optional[str] = None
    group: Optional[str] = None  # Agent group (e.g., "sre-team", "data-analysts")
    allowed_tools: Set[str] = field(default_factory=set)
    allowed_agents: Set[str] = field(default_factory=set)
    metadata: Dict[str, Any] = field(default_factory=dict)


class TBACContract(GovernanceContract, BasePlugin):
    """Task-Based Access Control contract.  Taxonomy: GovernanceContract.

    Registered as ``"tbac"`` in ContractRegistry (auto-registration via
    ``GovernanceContract.__init_subclass__``).

    Enforces TASK-SCOPED RBAC: which tools and peer-agents a given task
    context is allowed to invoke.  Orthogonal to the Petri net (which
    models state reachability) and to BudgetContract (economics).
    
    Implementations:
    - LocalTBACPlugin: In-memory policy enforcement
    - RedisTBACPlugin: Distributed policy store
    - ExternalTBACPlugin: External policy engine (OPA, Cedar)
    
    Hook Integration:
        TBAC plugs into multiple hooks:
        - pre_task_start: Authorize task BEFORE execution
        - pre_tool_call: Verify tool allowed in task scope
        - pre_agent_communication: Check inter-agent messaging rules
        - post_task_end: Audit task completion
    """

    contract_id = "tbac"
    cardinality = Cardinality.AT_MOST_ONE

    @abstractmethod
    def authorize_task(self, context: TaskContext) -> bool:
        """Authorize task execution.
        
        Args:
            context: Task context with agent, type, initiator
        
        Returns:
            True if task authorized, False otherwise
        
        Raises:
            TBACViolation: If task not authorized (with reason)
        
        Examples:
            # READ_ONLY tasks always allowed
            context = TaskContext(
                task_id="task-123",
                task_type=TaskType.READ_ONLY,
                agent_id="agent-L2",
                initiator="user-alice"
            )
            tbac.authorize_task(context)  # ✅ Allowed
            
            # ADMIN tasks require specific role
            context = TaskContext(
                task_id="task-456",
                task_type=TaskType.ADMIN,
                agent_id="agent-L2",  # Not admin agent
                initiator="user-bob"
            )
            tbac.authorize_task(context)  # ❌ TBACViolation
        """
        raise NotImplementedError
    
    @abstractmethod
    def check_tool_in_task(self, tool_name: str, context: TaskContext) -> bool:
        """Check if tool allowed in task scope.
        
        Args:
            tool_name: Tool to check
            context: Current task context
        
        Returns:
            True if tool allowed in this task
        
        Examples:
            # READ_ONLY task cannot use write tools
            context = TaskContext(
                task_id="task-123",
                task_type=TaskType.READ_ONLY,
                agent_id="agent-L2",
                initiator="user-alice",
                allowed_tools={"read_db", "search"}
            )
            tbac.check_tool_in_task("read_db", context)  # ✅ True
            tbac.check_tool_in_task("delete_db", context)  # ❌ False
        """
        raise NotImplementedError
    
    @abstractmethod
    def check_agent_communication(
        self, 
        sender: str, 
        receiver: str, 
        context: TaskContext
    ) -> bool:
        """Check if inter-agent communication allowed in task context.
        
        Args:
            sender: Sending agent ID
            receiver: Receiving agent ID (or group)
            context: Current task context
        
        Returns:
            True if communication allowed
        
        Examples:
            # Communication restricted to task-allowed agents
            context = TaskContext(
                task_id="task-123",
                task_type=TaskType.INCIDENT_RESPONSE,
                agent_id="agent-L1",
                initiator="user-alice",
                allowed_agents={"agent-L2", "agent-L3"}
            )
            tbac.check_agent_communication("agent-L1", "agent-L2", context)  # ✅ True
            tbac.check_agent_communication("agent-L1", "agent-external", context)  # ❌ False
        """
        raise NotImplementedError
    
    @abstractmethod
    def get_task_context(self, task_id: str) -> Optional[TaskContext]:
        """Retrieve task context by ID.
        
        Args:
            task_id: Task identifier
        
        Returns:
            TaskContext if found, None otherwise
        """
        raise NotImplementedError
    
    @abstractmethod
    def register_task(self, context: TaskContext) -> None:
        """Register new task for tracking.
        
        Args:
            context: Task context to register
        
        Examples:
            context = TaskContext(
                task_id="task-789",
                task_type=TaskType.ANALYSIS,
                agent_id="agent-L2",
                initiator="user-charlie",
                allowed_tools={"compute", "aggregate"},
                trace_id="trace-xyz"
            )
            tbac.register_task(context)
        """
        raise NotImplementedError
    
    @abstractmethod
    def unregister_task(self, task_id: str) -> None:
        """Unregister completed task.
        
        Args:
            task_id: Task identifier to unregister
        """
        raise NotImplementedError
    
    # Hook methods (called by runtime)
    
    def pre_task_start(self, context: TaskContext) -> None:
        """Hook called BEFORE task starts.
        
        Override to:
        - Validate task authorization
        - Register task context
        - Emit telemetry event
        
        Raises:
            TBACViolation: If task not authorized
        """
        if not self.authorize_task(context):
            raise TBACViolation(
                f"Task {context.task_id} not authorized for agent {context.agent_id}"
            )
        self.register_task(context)
    
    def post_task_end(self, context: TaskContext, success: bool) -> None:
        """Hook called AFTER task ends.
        
        Override to:
        - Audit task completion
        - Emit telemetry event
        - Cleanup task context
        """
        self.unregister_task(context.task_id)


class TBACViolation(Exception):
    """Raised when TBAC policy violated."""
    pass


class LocalTBACPlugin(TBACContract):
    """In-memory TBAC implementation for single-process agents.
    
    Policy Configuration:
        policies = {
            "agent-L1": {
                "allowed_task_types": [TaskType.READ_ONLY, TaskType.ANALYSIS],
                "allowed_tools": {"read_db", "search", "compute"},
                "allowed_agents": {"agent-L2"}
            },
            "agent-admin": {
                "allowed_task_types": [TaskType.ADMIN, TaskType.WRITE],
                "allowed_tools": {"*"},  # All tools
                "allowed_agents": {"*"}  # All agents
            }
        }
    """
    
    def __init__(self, policies: Optional[Dict[str, Dict[str, Any]]] = None):
        """Initialize LocalTBACPlugin.
        
        Args:
            policies: Agent-level policy configuration
        """
        super().__init__()
        self.policies = policies or {}
        self.active_tasks: Dict[str, TaskContext] = {}
    
    def authorize_task(self, context: TaskContext) -> bool:
        """Check if agent authorized for task type."""
        agent_policy = self.policies.get(context.agent_id, {})
        allowed_types = agent_policy.get("allowed_task_types", [])
        
        # Allow if explicitly permitted OR no policy defined (permissive default)
        if not allowed_types:
            return True
        
        return context.task_type in allowed_types
    
    def check_tool_in_task(self, tool_name: str, context: TaskContext) -> bool:
        """Check if tool allowed in task scope."""
        # First check task-specific allowlist
        if context.allowed_tools and tool_name not in context.allowed_tools:
            return False
        
        # Then check agent-level policy
        agent_policy = self.policies.get(context.agent_id, {})
        allowed_tools = agent_policy.get("allowed_tools", set())
        
        if "*" in allowed_tools:
            return True  # Wildcard permission
        
        return tool_name in allowed_tools if allowed_tools else True  # Permissive default
    
    def check_agent_communication(
        self, 
        sender: str, 
        receiver: str, 
        context: TaskContext
    ) -> bool:
        """Check if inter-agent communication allowed."""
        # First check task-specific allowlist
        if context.allowed_agents and receiver not in context.allowed_agents:
            return False
        
        # Then check agent-level policy
        agent_policy = self.policies.get(sender, {})
        allowed_agents = agent_policy.get("allowed_agents", set())
        
        if "*" in allowed_agents:
            return True  # Wildcard permission
        
        return receiver in allowed_agents if allowed_agents else True  # Permissive default
    
    def get_task_context(self, task_id: str) -> Optional[TaskContext]:
        """Retrieve task context."""
        return self.active_tasks.get(task_id)
    
    def register_task(self, context: TaskContext) -> None:
        """Register task."""
        self.active_tasks[context.task_id] = context
    
    def unregister_task(self, task_id: str) -> None:
        """Unregister task."""
        self.active_tasks.pop(task_id, None)

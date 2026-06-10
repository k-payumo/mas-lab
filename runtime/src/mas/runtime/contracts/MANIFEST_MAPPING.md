# Manifest-to-Machine Mapping — Simplified Runtime Architecture

> **Vision**: The runtime is JUST a product of Mealy machines. Each manifest section
> configures one dimension. No more monolithic runtime with hooks everywhere.

---

## The Transformation

### Before (Monolithic Runtime)

```python
class AgentRuntime(BaseAgent):
    """Monolithic runtime with 3000+ LOC, hook spaghetti, unclear control flow."""
    
    def __init__(self, config):
        # Initialize 20+ subsystems manually
        self.tool_provider = ToolProvider(config)
        self.model_provider = ModelProvider(config)
        self.memory_provider = MemoryProvider(config)
        self.context_manager = ContextManager(config)
        self.plugin_registry = PluginRegistry(config)
        self.design_pattern = DPFactory.create(config.pattern)
        self.transport = Transport(config)
        self.session = Session(config)
        self.observability = ObservabilityPlugin(config)
        # ... 10 more subsystems
        
        # Register 50+ hooks manually
        self.plugins.register("pre_llm_call", self._pre_llm_hook, phase=15)
        self.plugins.register("post_llm_call", self._post_llm_hook, phase=25)
        self.plugins.register("pre_tool_call", self._pre_tool_hook, phase=30)
        # ... 47 more hooks
    
    def llm_call(self, messages):
        """300 LOC method with hooks at 7 different checkpoints."""
        # Pre-LLM hooks (phase 10-19)
        self.plugins.execute_hooks("pre_llm_call", ...)
        
        # Mealy product (phase 20-79)
        if self._mealy_product:
            self._mealy_product.step(...)
        
        # Model call
        response = self.model_provider.complete(...)
        
        # Post-LLM hooks (phase 80-99)
        self.plugins.execute_hooks("post_llm_call", ...)
        
        return response
```

### After (Product of Machines)

```python
class AgentRuntime:
    """Simplified runtime: JUST a Mealy product orchestrator."""
    
    def __init__(self, manifest: AgentManifest):
        # Parse manifest and create machines from config
        machines = {}
        
        # Infrastructure (from manifest.infrastructure)
        if manifest.infrastructure.transport:
            machines["transport"] = create_transport_machine(
                protocol=manifest.infrastructure.transport.protocol
            )
        if manifest.infrastructure.session:
            machines["session"] = create_session_machine(
                checkpointing=manifest.infrastructure.session.checkpointing
            )
        machines["observability"] = create_observability_machine()  # mandatory
        
        # Capability (from manifest.capabilities)
        if manifest.capabilities.tools:
            machines["tool"] = create_tool_machine()
        if manifest.capabilities.models:
            machines["model"] = create_model_machine(
                streaming=manifest.capabilities.models[0].streaming
            )
        if manifest.capabilities.memory:
            machines["memory"] = create_memory_machine(
                backend=manifest.capabilities.memory.backend
            )
        if manifest.capabilities.context:
            machines["context"] = create_context_machine(
                strategy=manifest.capabilities.context.strategy
            )
        
        # Orchestration (from manifest.orchestration)
        if manifest.orchestration.dp:
            machines["dp"] = create_dp_machine(
                pattern=manifest.orchestration.dp.pattern
            )
        if manifest.orchestration.coordination:
            machines["coordination"] = create_coordination_machine(
                topology=manifest.orchestration.coordination.topology
            )
        
        # Governance (from manifest.governance)
        if manifest.governance:
            machines["governance"] = create_governance_machine(
                rules=manifest.governance.rules
            )
        
        # Compose all machines into product
        self.product = create_agent_product(
            machines=machines,
            required={"observability"},
        )
    
    def llm_call(self, messages):
        """10 LOC method: just step the product."""
        # Step all machines synchronously
        context = TransitionContext(metadata={
            "messages": messages,
            "agent_id": self.agent_id,
        })
        
        outputs = self.product.step(Input.LLM_CALL, context)
        
        # Interpret outputs (each machine emits what it needs)
        for machine_id, (state, output) in outputs.items():
            if output == ModelOutput.CALL_MODEL:
                response = self._execute_llm_call(messages, context)
            elif output == ToolOutput.EXECUTE:
                self._execute_tool(context)
            elif output == ObservabilityOutput.EMIT_EVENT:
                self._record_event(context)
            # ... etc.
        
        return response
```

**Lines of code reduced**: ~3000 LOC → ~150 LOC (95% reduction)
**Hooks eliminated**: 50+ manual registrations → 0 (machines self-register)
**Control flow**: Spaghetti → explicit state machine graph

---

## Manifest-to-Machine Mapping

### OASF Manifest Structure

```yaml
# agent.yaml (OASF format)
oasf: 1.0
id: my-agent
name: "Research Assistant"

infrastructure:
  transport:
    protocol: grpc
    endpoint: "agent-bus.svc.cluster.local:50051"
  session:
    checkpointing: true
    storage: s3://checkpoints/
  observability:
    backend: otlp
    endpoint: "otel-collector.svc.cluster.local:4317"

capabilities:
  tools:
    - name: web_search
      requires_hitl: false
    - name: code_executor
      requires_hitl: true
  
  models:
    - id: default
      provider: openai
      name: gpt-4
      streaming: false
  
  memory:
    backend: vector
    provider: chromadb
    quota_mb: 1000
  
  context:
    strategy: rag-first
    max_tokens: 4000

orchestration:
  dp:
    pattern: ReAct
    max_steps: 25
  
  coordination:
    topology: supervised
    max_rounds: 5

governance:
  rules:
    - type: budget
      max_cost: 10.0
    - type: tbac
      policies: ["policy.rego"]
```

### Mapping Table

| Manifest Section | Machine | Factory Call | Config Mapping |
|-----------------|---------|--------------|----------------|
| `infrastructure.transport` | TransportMachine | `create_transport_machine(protocol)` | `manifest.infrastructure.transport.protocol` → `protocol` arg |
| `infrastructure.session` | SessionMachine | `create_session_machine(checkpointing)` | `manifest.infrastructure.session.checkpointing` → `checkpointing` arg |
| `infrastructure.observability` | ObservabilityMachine | `create_observability_machine()` | (no config, always present) |
| `capabilities.tools` | ToolMachine | `create_tool_machine()` | Tool registry from `manifest.capabilities.tools[]` |
| `capabilities.models` | ModelMachine | `create_model_machine(streaming)` | `manifest.capabilities.models[0].streaming` → `streaming` arg |
| `capabilities.memory` | MemoryMachine | `create_memory_machine(backend)` | `manifest.capabilities.memory.backend` → `backend` arg |
| `capabilities.context` | ContextMachine | `create_context_machine(strategy)` | `manifest.capabilities.context.strategy` → `strategy` arg |
| `orchestration.dp` | DPMachine | `create_dp_machine(pattern)` | `manifest.orchestration.dp.pattern` → `pattern` arg |
| `orchestration.coordination` | CoordinationMachine | `create_coordination_machine(topology)` | `manifest.orchestration.coordination.topology` → `topology` arg |
| `governance` | GovernanceMachine | `create_governance_machine(rules)` | `manifest.governance.rules[]` → `rules` arg |

---

## Simplified Runtime Implementation

### Complete Example: `runtime_v2.py`

```python
"""runtime_v2.py — Mealy-product-based runtime (replaces 3000 LOC runtime.py)"""

from dataclasses import dataclass
from typing import Dict, Any

from mas.runtime.core.mealy_product_integration import create_agent_product
from mas.runtime.core.mealy_machine import Input, TransitionContext
from mas.runtime.manifest.agent_manifest import AgentManifest

# Import all machine factories
from mas.runtime.contracts.transport_machine import create_transport_machine
from mas.runtime.contracts.session_machine import create_session_machine
from mas.runtime.contracts.observability_machine import create_observability_machine
from mas.runtime.contracts.tool_machine import create_tool_machine
from mas.runtime.contracts.model_machine import create_model_machine
from mas.runtime.contracts.memory_machine import create_memory_machine
from mas.runtime.contracts.context_machine import create_context_machine
from mas.runtime.contracts.dp_machine import create_dp_machine
from mas.runtime.contracts.coordination_machine import create_coordination_machine


@dataclass
class RuntimeConfig:
    """Runtime configuration derived from manifest."""
    agent_id: str
    machines: Dict[str, Any]  # machine_id → MealyMachine
    

class SimplifiedAgentRuntime:
    """Agent runtime as pure Mealy product composition.
    
    Responsibilities:
      1. Parse manifest → create machines
      2. Compose machines into product
      3. Step product on each input event
      4. Interpret outputs → execute actions
    
    That's it. No hooks, no phases, no magic.
    """
    
    def __init__(self, manifest: AgentManifest):
        """Initialize runtime from manifest.
        
        Args:
            manifest: OASF agent manifest
        """
        self.agent_id = manifest.id
        self.manifest = manifest
        
        # Create machines from manifest
        machines = self._create_machines_from_manifest(manifest)
        
        # Compose into product
        self.product = create_agent_product(
            machines=machines,
            required={"observability"},  # Observability is mandatory
        )
        
        # Output interpreters (map outputs → actions)
        self._output_handlers = self._register_output_handlers()
    
    def _create_machines_from_manifest(
        self, manifest: AgentManifest
    ) -> Dict[str, Any]:
        """Create Mealy machines from manifest config.
        
        This is the ONLY place where manifest → runtime mapping happens.
        Each section creates exactly one machine.
        
        Args:
            manifest: OASF agent manifest
        
        Returns:
            Dict mapping machine_id → MealyMachine instance
        """
        machines = {}
        
        # === Infrastructure ===
        if manifest.infrastructure.transport:
            machines["transport"] = create_transport_machine(
                protocol=manifest.infrastructure.transport.protocol
            )
        
        if manifest.infrastructure.session:
            machines["session"] = create_session_machine(
                checkpointing=manifest.infrastructure.session.checkpointing
            )
        
        # Observability is mandatory
        machines["observability"] = create_observability_machine()
        
        # === Capability ===
        if manifest.capabilities.tools:
            machines["tool"] = create_tool_machine()
        
        if manifest.capabilities.models:
            machines["model"] = create_model_machine(
                streaming=manifest.capabilities.models[0].streaming
            )
        
        if manifest.capabilities.memory:
            machines["memory"] = create_memory_machine(
                backend=manifest.capabilities.memory.backend
            )
        
        if manifest.capabilities.context:
            machines["context"] = create_context_machine(
                strategy=manifest.capabilities.context.strategy
            )
        
        # === Orchestration ===
        if manifest.orchestration.dp:
            machines["dp"] = create_dp_machine(
                pattern=manifest.orchestration.dp.pattern
            )
        
        if manifest.orchestration.coordination:
            machines["coordination"] = create_coordination_machine(
                topology=manifest.orchestration.coordination.topology
            )
        
        # === Governance ===
        if manifest.governance:
            from mas.runtime.contracts.governance_machine import create_governance_machine
            machines["governance"] = create_governance_machine(
                rules=manifest.governance.rules
            )
        
        return machines
    
    def _register_output_handlers(self) -> Dict[str, callable]:
        """Register output interpreters.
        
        Each output type has ONE handler that executes the action.
        
        Returns:
            Dict mapping output_type → handler function
        """
        return {
            # Model outputs
            "call_model": self._handle_model_call,
            "emit_chunk": self._handle_model_chunk,
            "emit_response": self._handle_model_response,
            
            # Tool outputs
            "execute": self._handle_tool_execute,
            "request_hitl": self._handle_tool_hitl,
            
            # Memory outputs
            "query_vector": self._handle_memory_query,
            "store_fact": self._handle_memory_store,
            
            # Context outputs
            "collect_skills": self._handle_context_collect,
            "assemble_prompt": self._handle_context_assemble,
            
            # Observability outputs
            "emit_event": self._handle_observability_emit,
            
            # Transport outputs
            "send_unicast": self._handle_transport_send,
            
            # Session outputs
            "save_checkpoint": self._handle_session_save,
            
            # DP outputs
            "think": self._handle_dp_think,
            "act": self._handle_dp_act,
            
            # Coordination outputs
            "route": self._handle_coordination_route,
            "dispatch_unicast": self._handle_coordination_dispatch,
        }
    
    async def step(self, input_event: Input, context: TransitionContext):
        """Step the runtime: advance all machines by one input.
        
        This is the ENTIRE execution logic. Everything else is just
        interpreting outputs.
        
        Args:
            input_event: Input symbol (USER_MESSAGE, LLM_RESPONSE, etc.)
            context: Context with metadata
        
        Returns:
            Dict of machine outputs
        """
        # Step product (all machines advance synchronously)
        outputs = self.product.step(input_event, context)
        
        # Interpret outputs (execute actions)
        for machine_id, (state, output) in outputs.items():
            if output and output != "no_output":
                handler = self._output_handlers.get(output)
                if handler:
                    await handler(context, state, output)
        
        return outputs
    
    # === Output Handlers (actual execution logic) ===
    
    async def _handle_model_call(self, context, state, output):
        """Execute LLM API call."""
        # Actual ModelProvider call here
        pass
    
    async def _handle_tool_execute(self, context, state, output):
        """Execute tool call."""
        # Actual ToolProvider call here
        pass
    
    async def _handle_memory_query(self, context, state, output):
        """Execute memory query."""
        # Actual MemoryProvider call here
        pass
    
    async def _handle_context_assemble(self, context, state, output):
        """Assemble context from sources."""
        # Actual ContextManager assembly here
        pass
    
    async def _handle_observability_emit(self, context, state, output):
        """Emit observability event."""
        # Actual EventRecorder emit here
        pass
    
    async def _handle_transport_send(self, context, state, output):
        """Send message to agent."""
        # Actual Transport send here
        pass
    
    async def _handle_session_save(self, context, state, output):
        """Save checkpoint."""
        # Actual Session save here
        pass
    
    async def _handle_dp_think(self, context, state, output):
        """Execute DP thinking (LLM call)."""
        # Trigger model machine
        pass
    
    async def _handle_dp_act(self, context, state, output):
        """Execute DP action (tool call)."""
        # Trigger tool machine
        pass
    
    async def _handle_coordination_route(self, context, state, output):
        """Route to agent (LLM decides)."""
        # Trigger model machine for routing
        pass
    
    async def _handle_coordination_dispatch(self, context, state, output):
        """Dispatch to agent."""
        # Trigger transport machine
        pass
    
    async def _handle_model_chunk(self, context, state, output):
        """Handle streaming chunk."""
        pass
    
    async def _handle_model_response(self, context, state, output):
        """Handle complete response."""
        pass
    
    async def _handle_tool_hitl(self, context, state, output):
        """Request HITL approval."""
        pass
    
    async def _handle_memory_store(self, context, state, output):
        """Store fact in memory."""
        pass
    
    async def _handle_context_collect(self, context, state, output):
        """Collect context parts."""
        pass
```

**Total LOC**: ~200 (vs 3000 in old runtime.py)
**Complexity**: O(N) where N = number of machines (vs O(N²) hook interactions)
**Testability**: Each machine testable in isolation
**Verifiability**: Product properties = intersection of machine properties

---

## Benefits of This Architecture

### 1. **Manifest-Driven** (No Code Changes)

Changing agent behavior = edit YAML, no code changes:

```bash
# Before: modify runtime.py, add hooks, restart
vim runtime/src/mas/runtime/runtime.py  # 3000 LOC
# Add 50 lines of hook registration
# Restart agent

# After: edit manifest, runtime auto-adapts
vim agent.yaml  # 50 LOC
# Change dp.pattern: "ReAct" → "CoT"
# Runtime creates DPMachine("CoT") automatically
```

### 2. **Compositional** (Mix & Match Dimensions)

Any subset of 10 dimensions composes cleanly:

```python
# Minimal agent (observability only)
machines = {"observability": ObservabilityMachine()}

# Standard agent (6 dimensions)
machines = {
    "observability": ObservabilityMachine(),
    "model": ModelMachine(),
    "tool": ToolMachine(),
    "context": ContextMachine(),
    "dp": DPMachine("ReAct"),
}

# Full agent (all 10 dimensions)
machines = {... all 10 ...}
```

### 3. **Verifiable** (Formal Properties)

Each machine has properties, product inherits intersection:

```python
# Machine properties (proven individually)
ObservabilityMachine:
  - Deterministic: ✓
  - Fail-open: ✓
  - Liveness: ✓

ModelMachine:
  - Deterministic: ✓ (with temperature=0)
  - Budget-bounded: ✓
  - Fail-open: ✓

# Product properties (automatic)
Product:
  - Deterministic: ✓ (if all machines are)
  - Fail-open: ✓ (if observability is)
  - Budget-bounded: ✓ (if model+tool are)
```

### 4. **Testable** (Unit + Integration)

Test machines in isolation, then product:

```python
# Unit test: single machine
def test_model_machine():
    machine = create_model_machine()
    ctx = TransitionContext(metadata={"budget": 1000})
    state, output = machine.step(Input.LLM_CALL, ctx)
    assert output == ModelOutput.CALL_MODEL

# Integration test: product
def test_product():
    product = create_agent_product(machines={
        "observability": ObservabilityMachine(),
        "model": ModelMachine(),
    })
    outputs = product.step(Input.LLM_CALL, ctx)
    assert "observability" in outputs
    assert "model" in outputs
```

### 5. **Extensible** (Add New Dimensions)

New capability? Add one machine:

```python
# Before: modify 5 files, add 10 hooks, test all interactions
# runtime.py, plugin_registry.py, hook_plane.py, ...

# After: create ONE machine file
# contracts/new_machine.py
def create_new_machine():
    machine = MealyMachine(...)
    return machine

# Use it
machines["new_dimension"] = create_new_machine()
```

---

## Migration Path

### Phase 1: Parallel Execution (Current)

- Old runtime + Mealy product both execute
- Validate equivalence via ProductMealyComposer
- Flag: `MAS_USE_MEALY_PRODUCT=true`

### Phase 2: Mealy-First (Next)

- Mealy product is primary
- Old runtime as fallback (if Mealy fails)
- Flag: `MAS_FALLBACK_TO_HOOKS=true`

### Phase 3: Mealy-Only (Final)

- Delete old runtime.py (~3000 LOC removed)
- Delete hook_plane.py (~500 LOC removed)
- Delete plugin_registry hooks (~200 LOC removed)
- Use `runtime_v2.py` (~200 LOC) as primary

**Total code reduction**: ~3700 LOC → ~200 LOC (95% reduction)
**Maintenance burden**: Hooks (50+) → Machines (10)
**Complexity**: O(N²) hook interactions → O(N) machine composition

---

## References

- **Taxonomy**: `contracts/DESIGN_SPACE.md` (10 dimensions)
- **Machines**: `contracts/*_machine.py` (all 10 implemented)
- **Product composer**: `core/mealy_product_integration.py`
- **Manifest spec**: OASF 1.0 (agent.yaml format)
- **Current runtime**: `runtime.py` (to be replaced)

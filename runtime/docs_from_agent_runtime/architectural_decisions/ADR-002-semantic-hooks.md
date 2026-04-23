# Hook Architecture: Unified Semantic Ops

## Problem: Layer fragmentation
Currently hooks are fragmented by plugin implementation details (`pre_tool_call`, `pre_memory_store`, `pre_a2a_send`). This makes governance policies brittle and tied to specific plugins.

## Solution: Semantic Operation Layers
We abstract all operations into 3 fundamental categories based on what they affect:

1. **Intra-Agent (State)**
   - **Scope**: Modifies the agent's internal state (Memory, Beliefs, Learning).
   - **Governance**: Privacy, PII, Forgetting, Consistency.
   - **Hook**: `on_agent_state_update(context)`
   - **New Hook Name**: `on_intra_agent_communication` ? No, `on_state_update`.

2. **Agent-to-Infra (Action)**
   - **Scope**: Modifies the non-agent environment (Tools, APIs, Filesystem).
   - **Governance**: Safety, Resource limits, Side-effects.
   - **Hook**: `on_agent_action(context)`

3. **Inter-Agent (Communication)**
   - **Scope**: Interactions with other agents (Messages, Delegation, Consensus).
   - **Governance**: Collusion, Protocol compliance, Authorization.
   - **Hook**: `on_agent_communication(context)`

## Protocol Mapping (OSI Agent Model)

| Layer | Semantic Hook | Operations Covered |
|-------|---------------|-------------------|
| **L4 Transport** | `on_agent_communication` | A2A messages, Broadcasts, Signals |
| **L9 Capabilities** | `on_agent_action` | Tool calls, MCP, API requests |
| **L9 Memory / L8** | `on_agent_state_update` | Memory add/retrieve, Knowledge update |

## Implementation Plan

1. **Define Hooks**: Update `StandardHooks` enum in `mas.runtime/hooks.py`.
2. **Update Plugins**: 
   - `A2APlugin`: Emit `on_agent_communication`.
   - `MemoryPlugin`: Emit `on_agent_state_update`.
   - `SkillPlugin` / `ToolsPlugin`: Emit `on_agent_action`.
3. **Backward Compatibility**: Keep specific hooks but alias them or emit both?
   - Better to emit the semantic hook *in addition* or *instead*.
   - User said "single hook system for everything". 
   - Let's emit the semantic hook. Note: `pre_` and `post_` variants are needed for intervention vs observation.

### Revised Hook Definitions

```python
STANDARD_HOOKS = {
    # L4: Inter-Agent Communication
    "pre_outbound_message": HookDef(blocking=True),
    "post_outbound_message": HookDef(blocking=False),
    "pre_inbound_message": HookDef(blocking=True),
    "post_inbound_message": HookDef(blocking=False),

    # L9: Agent-Infra Action
    "pre_action_execution": HookDef(blocking=True),   # Tools, Skills
    "post_action_execution": HookDef(blocking=False),

    # L9/L8: Intra-Agent State
    "pre_state_update": HookDef(blocking=True),       # Memory, Beliefs
    "post_state_update": HookDef(blocking=False),
}
```

Wait, `pre_outbound_message` is clearer than `on_agent_communication(direction=out)`.
But "agent_communication" is the category.

Let's go with:
1. `pre_agent_communication` / `post_agent_communication` (context has direction)
2. `pre_agent_action` / `post_agent_action`
3. `pre_agent_state` / `post_agent_state`

The context will carry the specific details (protocol=slim, hook_type=memory_store, etc).

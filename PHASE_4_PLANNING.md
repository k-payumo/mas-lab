# Phase 4 Planning: Hook Deletion & Traffic Ramp

## Current State (End of Phase 2-3)

✅ Mealy product machine integrated into runtime.py  
✅ 3 machines: governance + observability + transformation  
✅ Feature flag working: `MAS_USE_MEALY_PRODUCT=true`  
✅ 37 unit tests passing, 0 failures  
✅ YAML agent configs + CLI testing (proper MAS approach)  
✅ .env dotenv issue fixed  

---

## Phase 4 Objectives

### Primary Goal
**Delete classic HookPlane (L2) entirely. Make Mealy product the mandatory L2 state machine.**

### Secondary Goals
1. Implement traffic ramp for gradual rollout (10% → 50% → 100%)
2. Collect metrics baseline for canary validation
3. Migrate all hook-dependent plugins to Mealy equivalents
4. Comprehensive integration testing with real agents

---

## Phase 4 Checklist

### Step 1: Audit Hook Dependencies

**File**: `audit_hooks.py` (need to create)

```bash
# Find all execute_hooks() calls
grep -r "execute_hooks" runtime/src/mas/runtime/ --include="*.py"

# Find all plugin hook methods (on_*, execute_hook, etc.)
grep -r "def on_" library-*/src/ --include="*.py"
```

**Expected Findings**:
- List of plugins that depend on hooks
- List of hook phases that still exist
- Plugins that can't be easily converted to Mealy

**Deliverable**: `HOOK_DEPENDENCY_AUDIT.md`

### Step 2: Create Mealy Equivalents for All Hook Consumers

For each plugin that hooks into L5, create a Mealy machine replacement:

**Example** (hypothetical):
```python
# Hook-based plugin
class SecurityPlugin:
    def on_pre_llm_call(self, hook_data):
        # Check authorization
        pass

# Mealy equivalent
def create_security_machine() -> MealyMachine:
    # Same logic as hook, but as Mealy transitions
    pass
```

**Action Items**:
1. List all hook-consuming plugins
2. For each, create Mealy equivalent
3. Add to product machine
4. Write tests

### Step 3: Implement Traffic Ramp

**File**: `runtime/src/mas/runtime/core/traffic_ramp.py` (new)

```python
def should_use_mealy_for_request(agent_id: str, ramp_percentage: int = 100) -> bool:
    """Deterministic traffic ramp based on agent_id hash."""
    import hashlib
    hash_val = int(hashlib.md5(agent_id.encode()).hexdigest(), 16)
    return (hash_val % 100) < ramp_percentage
```

**Usage in runtime.py**:
```python
from mas.runtime.core.traffic_ramp import should_use_mealy_for_request

# In llm_call():
if self._mealy_product and should_use_mealy_for_request(
    self.agent_id,
    ramp_percentage=int(os.environ.get("MEALY_TRAFFIC_RAMP", "100"))
):
    self._mealy_product.step(...)
```

**Deployment stages**:
1. Start at 0% (nobody uses Mealy yet, except those who opt-in)
2. Increment to 10% (`MEALY_TRAFFIC_RAMP=10`)
3. Monitor: error rates, latency, agent behavior
4. Increment to 50% if stable
5. Increment to 100% (full rollout)

### Step 4: Metrics Baseline Collection

**Infrastructure needed**:
1. Prometheus scrape targets for:
   - LLM call latency (per agent)
   - Agent error rates
   - Hook execution time
   - Mealy transition time

2. OpenTelemetry export (already in place?)
   - Traces for pre_llm_call, post_llm_call
   - Metrics for each machine transition

**Baseline values to capture**:
- Latency with hooks only (100% baseline)
- Latency with Mealy at 10% (traffic ramp start)
- Expected deviation: ±5%

**File**: `TRAFFIC_RAMP_METRICS.md`

### Step 5: Delete HookPlane Code

**Files to delete**:
- `runtime/src/mas/runtime/core/hook_plane.py` (if exists)
- All hook dispatch logic in `runtime.py`
- Hook-related tests (that only test hooks, not agents)

**Files to keep**:
- `plugin_adapter.py` (bridge if needed during transition)
- Tests for Mealy machines
- Tests for agents (YAML-based)

**Safe deletion strategy**:
1. Remove hook dispatch from `llm_call()`
2. Remove `execute_hooks()` calls (one by one, testing each)
3. Remove hook infrastructure classes
4. Delete related tests
5. Verify no regressions in agent tests

### Step 6: Comprehensive Integration Testing

**Test scenarios** (beyond simple_qa_agent):

1. **Multi-agent orchestration**
   ```yaml
   # agents/orchestrator.yaml
   kind: Agent
   orchestration:
     - call: governance_agent
       input: user_request
     - call: main_agent
       input: governance_approval
     - call: auditor_agent
       input: agent_response
   ```

2. **Tool usage** (with Mealy guards)
   ```bash
   MAS_USE_MEALY_PRODUCT=true mas-runtime run agents/tool_agent.yaml
   ```

3. **Error scenarios**
   ```bash
   # Ensure fail-open works even without Mealy
   MEALY_TRAFFIC_RAMP=100 mas-runtime run agents/error_agent.yaml
   ```

4. **Performance regression test**
   ```bash
   # Measure latency before + after Mealy deletion
   ```

### Step 7: Documentation Updates

Update all docs to reflect hook deletion:

- `docs/architecture.md` — Remove HookPlane, elevate Mealy L2
- `docs/runtime-architecture.md` — Update hook flow diagrams
- `tutorials/tutorial-mealy.md` — New tutorial (how to extend Mealy machines)
- `CHANGELOG.md` — Document breaking change (hooks removed)

**Release notes** (future release):

```markdown
## v2.0.0 — Mealy State Machine Architecture

**BREAKING CHANGE**: Classic HookPlane system has been removed.

All L5 event processing now goes through the Mealy product machine
(governance + observability + transformation). Plugins must be updated
to use Mealy equivalents or be removed.

See `docs/mealy-migration-guide.md` for updating your custom plugins.
```

---

## Phase 4 Success Criteria

- ✅ Zero hook references remaining in runtime code
- ✅ All plugins updated to use Mealy (or removed)
- ✅ 50+ integration tests passing (agent orchestration scenarios)
- ✅ Traffic ramp complete: 10% → 50% → 100%
- ✅ Metrics show ≤5% latency deviation vs hooks
- ✅ Production rollout successful
- ✅ Documentation updated and released

---

## Estimated Effort

| Task | Effort | Duration |
|------|--------|----------|
| Audit hook dependencies | 2-4h | 1 day |
| Create Mealy equivalents (per plugin) | 4-8h each | N × 1 day |
| Traffic ramp infrastructure | 4-6h | 1 day |
| Metrics baseline + testing | 8-12h | 1-2 days |
| Hook deletion + testing | 12-16h | 2 days |
| Documentation | 4-6h | 1 day |
| **Total** | **40-60h** | **~1 week** |

Assumes ~3-5 plugins need Mealy equivalents.

---

## Risk Mitigation

**Risk**: Deleting hooks breaks plugins  
**Mitigation**: Audit first, create equivalents before deletion

**Risk**: Mealy performance degrades at scale  
**Mitigation**: Traffic ramp + metrics baseline before 100% rollout

**Risk**: Customers depend on hook interface  
**Mitigation**: Deprecation warning in v1.9.x release before v2.0.0

---

## Next Session Checklist

Before starting Phase 4:
- [ ] Confirm Mealy machines working (37 tests passing)
- [ ] Test `MAS_USE_MEALY_PRODUCT=true` with real agents
- [ ] Review this checklist with stakeholders
- [ ] Prioritize plugin Mealy conversions
- [ ] Plan traffic ramp rollout schedule
- [ ] Set up metrics baselines (Prometheus + OTEL)

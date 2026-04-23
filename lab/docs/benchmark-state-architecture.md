# Benchmark State Architecture

> Internal state machine, locking protocol, and resume logic for `mas-lab benchmark run`.
> Read when debugging a stuck or stale benchmark, or when extending the runner.

---

## Overview

Robust state management for benchmark execution with:
- **Granular scenario tracking** (todo/running/stale/completed/failed)
- **PID-based locking** to prevent concurrent execution
- **Stale detection** when processes die
- **Resume priority** (stale scenarios first)

### Scenario States

```
TODO → RUNNING → COMPLETED
   ↓       ↓          
   ↓    STALE ----→ (resume as RUNNING)
   ↓       ↓          
   └───→ FAILED
```

- **TODO**: Not yet started
- **RUNNING**: Currently executing (with PID)
- **STALE**: Was running but process died (PID no longer exists)
- **COMPLETED**: Successfully finished
- **FAILED**: Failed with error

### Lock Mechanism

**Lock file format** (`.benchmark.lock`):
```
PID: 12345
HOSTNAME: myhost
TIMESTAMP: 2026-02-18T15:30:00
```

**Lock lifetime**:
- Created when benchmark starts
- Released when benchmark completes/fails/interrupted
- Auto-detected as stale if PID doesn't exist

**Concurrent execution prevention**:
```python
with BenchmarkLock(run_dir) as lock:
    # Safe to execute benchmark
    ...
# Lock automatically released
```

### Stale Detection

On resume, system checks all RUNNING scenarios:
```python
state.detect_stale()  # Returns count of stale scenarios
```

For each RUNNING scenario:
1. Check if `process_pid` exists via `psutil.Process(pid)`
2. If process doesn't exist → mark as STALE
3. If process exists → keep as RUNNING

### Resume Priority

When resuming, scenarios are executed in priority order:
```python
pending = state.pending_scenarios  # Returns: stale + todo
```

**Priority**:
1. **STALE** scenarios (recover interrupted work)
2. **TODO** scenarios (continue with new work)

**Rationale**: STALE scenarios were already started (setup done, partial results), so prioritize recovery.

### Usage Example

**Start new benchmark**:
```python
# Acquire lock
lock = BenchmarkLock(run_dir)
lock.acquire()  # Raises if locked by another process

# Create state
state = EnhancedBenchmarkState.create_new(benchmark_id, scenario_ids)

# Execute
for scenario_id in state.pending_scenarios:
    state.mark_started(scenario_id, os.getpid())
    result = execute_scenario(scenario_id)
    state.mark_completed(scenario_id, result)
    state.to_json(run_dir / "state.json")

# Release lock
lock.release()
```

**Resume interrupted benchmark**:
```python
# Load state
state = EnhancedBenchmarkState.from_json(run_dir / "state.json")

# Auto-detect stale scenarios
stale_count = state.detect_stale()  # Called automatically on load
logger.info(f"Found {stale_count} stale, {len(state.todo_scenarios)} todo")

# Acquire lock (will remove stale lock if PID doesn't exist)
lock = BenchmarkLock(run_dir)
lock.acquire()  # Safe to force if stale

# Resume execution (prioritizes stale)
for scenario_id in state.pending_scenarios:  # stale first!
    state.mark_started(scenario_id, os.getpid())
    result = execute_scenario(scenario_id)
    state.mark_completed(scenario_id, result)
    state.to_json(run_dir / "state.json")

# Release lock
lock.release()
```

### State Persistence

State is saved to `state.json` after each scenario completes:
```json
{
  "benchmark_id": "uuid...",
  "total_scenarios": 180,
  "scenarios": {
    "cot_balanced/local/001/run1": {
      "scenario_id": "cot_balanced/local/001/run1",
      "state": "completed",
      "success": true,
      "tokens_input": 1234,
      "tokens_output": 567,
      "started_at": "2026-02-18T15:30:00",
      "completed_at": "2026-02-18T15:30:05",
      "process_pid": 12345
    },
    "cot_balanced/local/001/run2": {
      "scenario_id": "cot_balanced/local/001/run2",
      "state": "stale",
      "started_at": "2026-02-18T15:30:10",
      "process_pid": 12399  # Process no longer exists
    }
  }
}
```

### API Reference

**`EnhancedBenchmarkState`**:
- `create_new(benchmark_id, scenario_ids)` - Initialize with all TODO
- `from_json(path)` - Load and auto-detect stale
- `to_json(path)` - Save current state
- `detect_stale()` - Mark RUNNING scenarios with dead PIDs as STALE
- `mark_started(scenario_id, pid)` - TODO/STALE → RUNNING
- `mark_completed(scenario_id, result)` - RUNNING → COMPLETED/FAILED
- `pending_scenarios` - List of stale + todo (prioritized)
- `get_summary()` - Counts per state

**`BenchmarkLock`**:
- `acquire(force=False)` - Acquire lock (raises if locked by active process)
- `release()` - Release lock
- `is_locked(check_alive=True)` - Check if locked
- `read_lock()` - Get lock info (PID, hostname, timestamp)
- Context manager: `with BenchmarkLock(run_dir): ...`

### Error Handling

**Concurrent execution attempt**:
```python
try:
    lock.acquire()
except RuntimeError as e:
    logger.error(f"Benchmark is locked: {e}")
    # Show user which PID/host is running it
```

**Stale lock**:
```python
lock.acquire()  # Automatically removes stale lock
```

**Force break lock**:
```bash
mas-lab benchmark run experiment.yaml --force-lock
```
```python
lock.acquire(force=True)  # Breaks even active locks
```

### Dependencies

- `psutil>=5.9.0` - Process detection for stale checking

### Migration from Old State

Old `BenchmarkState` (simple pending/completed lists) is maintained for backward compatibility with legacy properties:
- `state.pending` → `state.pending_scenarios`
- `state.completed` → Dict of completed/failed scenarios

New code should use `EnhancedBenchmarkState` directly.

---

## Related

- [benchmark.md](benchmark.md) — user-facing benchmark guide (run, lifecycle, CLI)
- [stateful_benchmark_management.md](stateful_benchmark_management.md) — high-level management guide


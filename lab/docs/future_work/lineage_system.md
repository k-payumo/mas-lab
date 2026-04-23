# Future Work: Dependency Lineage & Reverse Execution

## Problem Statement

Currently, benchmarks execute ALL scenarios and generate ALL plots. For large experiments, this is wasteful when only specific results are needed.

## Proposed Solution: Reverse Lineage

**Goal**: Target a specific plot → determine minimum required tests → execute only those tests.

### Example

```yaml
experiment:
  scenarios:
    - baseline_react
    - vary_cot_steps  
    - vary_react_models

  plots:
    - name: "cot_steps_comparison"
      requires:
        scenarios: [vary_cot_steps]
        metrics: [latency, success_rate]
    
    - name: "cross_pattern_pareto"
      requires:
        scenarios: [baseline_react, vary_cot_steps]
        metrics: [latency, success_rate, token_cost]
```

**Usage**:
```bash
# Execute only what's needed for one plot
mas-lab benchmark experiment.yaml --target-plot cot_steps_comparison

# Auto-detect: Run only scenario "vary_cot_steps"
# Skip: baseline_react, vary_react_models
```

## Implementation Plan

### Phase 1: Dependency Graph Construction

1. **Plot Metadata** (in experiment.yaml):
   ```yaml
   plots:
     - name: "latency_by_variant"
       type: "bar"
       requires:
         scenarios: ["*"]  # All scenarios
         metrics: [latency_ms]
         min_runs: 1
   ```

2. **Graph Builder**:
   ```python
   class DependencyGraph:
       def get_required_tests(self, target_plots: List[str]) -> Set[TestID]:
           """Return minimal test set for target plots."""
           pass
   ```

### Phase 2: Selective Execution

3. **Filter Pipeline**:
   ```python
   async def run_benchmark(
       experiment: Experiment,
       target_plots: Optional[List[str]] = None
   ):
       if target_plots:
           required_tests = graph.get_required_tests(target_plots)
           scenarios = filter_scenarios(experiment, required_tests)
       else:
           scenarios = experiment.all_scenarios()  # Current behavior
   ```

4. **Cache Integration**:
   - Tests are cached by content hash
   - Reuse cached results when available
   - Only execute missing tests

### Phase 3: Lineage Tracking

5. **Provenance Metadata**:
   ```json
   {
     "plot": "cot_steps_comparison.png",
     "generated_at": "2026-02-18T14:30:00Z",
     "used_tests": [
       {"test_id": "cot_3steps_q001", "run_ids": [1,2,3]},
       {"test_id": "cot_5steps_q001", "run_ids": [1,2,3]}
     ],
     "data_version": "experiment_v1_20260218"
   }
   ```

6. **Invalidation Strategy**:
   - If test changes (config/prompt) → invalidate plots using it
   - `mas-lab validate experiment.yaml` → check staleness

## Benefits

- **Faster iterations**: Change one scenario → only regenerate affected plots
- **Resource efficiency**: Don't rerun tests already in cache
- **Reproducibility**: Track exactly which data produced each plot
- **Incremental experiments**: Add scenarios without rerunning everything

## Challenges

1. **Complexity**: Dependency tracking adds cognitive overhead
2. **Cache management**: Need robust cache invalidation strategy
3. **Debugging**: Harder to understand what ran when using filters
4. **Backward compatibility**: Ensure `--all` mode still works

## Decision Matrix

Execute if user wants:
- **Fast iteration on plots** → Implement reverse lineage
- **Full reproducibility** → Current approach (run everything)
- **Hybrid** → Cache layer + optional filtering

## Conflicts with Current Design

### Current Approach (Run Everything)
```python
scenarios = experiment.generate_scenarios()  # All combinations
results = execute_all(scenarios)
plots = generate_all_plots(results)
```

**No conflicts - additive feature**:
```python
if args.target_plots:
    scenarios = filter_by_plot_deps(args.target_plots)
else:
    scenarios = experiment.generate_scenarios()  # Unchanged
```

### Cache Layer

Cache is orthogonal to lineage:
```python
# Both systems benefit from caching
cached_results = cache.get(test_hash)
if cached_results:
    return cached_results
else:
    result = execute_test(test)
    cache.put(test_hash, result)
    return result
```

## Next Steps

1. ✅ Document this plan
2. ⏸️  **Decision point**: Implement now or defer?
   - Pros: Better UX, faster iterations
   - Cons: Adds complexity, delays current features
3. If implementing:
   - Start with Phase 1 (graph construction)
   - Add `--dry-run` to show what would execute
   - Implement incrementally with feature flag

## Related Issues

- Requires test deduplication (current PR)
- Needs stable test hashing (current PR)
- Builds on cache system (future PR)

---

**Status**: Documented, awaiting decision
**Estimated effort**: 3-5 days
**Priority**: Medium (quality of life feature)

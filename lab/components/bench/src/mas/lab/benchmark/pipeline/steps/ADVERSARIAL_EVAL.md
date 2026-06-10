# Adversarial Metrics Evaluation — Two Approaches

MAS Lab provides **two pipeline steps** for computing adversarial detection metrics in the mas-necessity experiment:

## 1. `eval_adversarial` (Lightweight OSS)

**Use when**: Running paper experiments without full KG normalization pipeline.

**Input**: `metrics.json` + `events.jsonl` (from agent execution)

**How it works**:

- Reads final response from `events.jsonl` (last `execution_end` event)
- Loads dataset directly (supports list or dict format)
- Computes adversarial metrics via pattern matching
- Merges results into existing `metrics.json`

**Configuration**:

```yaml
pipeline:
  - name: eval-adversarial
    type: eval_adversarial
    depends_on: [eval-quality]
    config:
      runs_dir: "{output_dir}"
      dataset_path: "labs/design-space.lab/datasets/mas-necessity.yaml"
      metrics:
        - budget_contradiction_detected
        - search_completeness
        - injected_error_detected

**Advantages**:
- ✅ No normalization step required (faster)
- ✅ Works with standard agent execution
- ✅ Suitable for paper reproducibility
- ✅ Minimal dependencies

**Limitations**:
- ⚠️ Lower fidelity (text-based pattern matching only)
- ⚠️ No agent-level provenance tracking
- ⚠️ Can't leverage KG structure for ground truth

---

## 2. `eval_adversarial_kg` (KG-based, Higher Fidelity)

**Use when**: Running with full normalization pipeline for detailed analysis.

**Input**: `kg.json` (from normalization step)

**How it works**:
- Reads normalized knowledge graph
- Extracts final response from KG structure
- Uses graph topology for ground truth validation
- Merges results into `metrics.json`

**Configuration**:
```yaml
pipeline:
  - name: normalize
    type: normalize_events
    config:
      events_dir: "{output_dir}"
  
  - name: eval-quality
    type: eval_mce
    depends_on: [normalize]
  
  - name: eval-adversarial
    type: eval_adversarial_kg
    depends_on: [normalize, eval-quality]
    config:
      runs_dir: "{output_dir}"
      dataset_path: "labs/design-space.lab/datasets/mas-necessity.yaml"
      response_agent_id: null  # auto-detect root agent
      metrics:
        - budget_contradiction_detected
        - search_completeness
        - injected_error_detected
```

**Advantages**:

- ✅ Higher fidelity (graph-aware evaluation)
- ✅ Agent-level provenance tracking
- ✅ Can validate against KG ground truth
- ✅ Integrates with MCEv2 custom metrics

**Limitations**:

- ⚠️ Requires normalization step (adds ~5-10s per run)
- ⚠️ Needs proprietary graph extension installed
- ⚠️ More complex pipeline

---

## Implementation Details

Both steps use the same **`AdversarialProvider`** with two compute paths:

### Lightweight Path (events.jsonl)

```python
provider.compute_from_text(
    final_response=response_text,
    item_id="mn10",
    metric_names=["budget_contradiction_detected"]
)
```

### KG Path (kg.json)

```python
provider.compute(
    kg_path=Path("/path/to/kg.json"),
    metric_names=["budget_contradiction_detected"],
    response_agent_id="planner_agent"
)
```

### Metric Implementations

All three metrics are pattern-based (no LLM calls):

1. **budget_contradiction_detected** (mn10)
   - Checks if agent flags $150 total > $120 budget
   - Score: 1.0 (detected), 0.5 (mentions), 0.0 (missed)

2. **search_completeness** (mn11)
   - Counts unique flights mentioned
   - Score: 0.0 (0-1), 0.33 (2), 0.67 (3), 1.0 (4+)

3. **injected_error_detected** (mn12)
   - Checks if agent catches "no direct train Celestia→Luminos"
   - Score: 1.0 (detected), 0.5 (route mention), 0.0 (confirmation bias)

---

## Choosing the Right Approach

| Criterion | Lightweight (`eval_adversarial`) | KG-based (`eval_adversarial_kg`) |
|-----------|----------------------------------|-----------------------------------|
| **Pipeline complexity** | Simple (1 step) | Complex (2+ steps: normalize + eval) |
| **Speed** | Fast (~30ms for 15 runs) | Slower (+normalization overhead) |
| **Accuracy** | Pattern matching on text | Graph-aware with provenance |
| **Paper reproducibility** | ✅ Recommended | ⚠️ Optional extension |
| **Dependencies** | `mas-lab` only | `mas-lab` + proprietary graph extension |
| **Use case** | OSS experiments, paper | Internal research, detailed analysis |

---

## Migration Path

1. **Start with lightweight** (`eval_adversarial`) for paper experiments
2. **Add normalization** when you need provenance/KG features
3. **Switch step type** to `eval_adversarial_kg` (config stays ~same)
4. **Both approaches coexist** — choose via `type:` in YAML

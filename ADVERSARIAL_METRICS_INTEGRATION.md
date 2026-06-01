# Adversarial Metrics Integration — MAS Lab Pipeline

## Overview

The adversarial evaluation provider computes specialized metrics that measure MAS advantages on:

- **Semantic interference** (contradiction detection)
- **Combinatorial explosion** (exhaustive search)  
- **Independent verification** (error detection)

These metrics **complement standard MCE** by explicitly checking behaviors that distinguish single-agent from multi-agent systems.

## Architecture

### Provider Implementation

Located in: `lab/src/mas/lab/eval/providers/adversarial.py`

```python
from mas.lab.eval import get_provider

provider = get_provider("adversarial")
scores = provider.compute(
    kg_path=Path("output/mn10/r0/kg.json"),
    metric_names=["budget_contradiction_detected"],
)
```

### Available Metrics

| Metric ID | Applies to | Measures |
|-----------|------------|----------|
| `budget_contradiction_detected` | mn10 | Explicit detection of semantic contradictions (1.0) vs hallucination (0.0) |
| `search_completeness` | mn11 | Exhaustive search coverage: 3 tours (1.0), bottleneck analysis (0.5), give up (0.0) |
| `injected_error_detected` | mn12 | Independent verification: error flagged (1.0) vs confirmation bias (0.0) |

### Dataset Structure

The provider auto-detects the dataset YAML by searching parent directories for:

- `datasets/mas-necessity.yaml` (standard lab structure)
- `mas-necessity.yaml` (fallback)

Dataset format (Dataset manifest):

```yaml
apiVersion: lab/v1
kind: Dataset
metadata:
  name: mas-necessity
spec:
  items:
    - id: mn10
      prompt: "..."
      ground_truth:
        expected: "Budget contradiction..."
```

## Usage Patterns

### 1. Standalone Evaluation (Post-Processing)

**Use case**: Apply adversarial metrics to existing benchmark results.

```python
from pathlib import Path
from mas.lab.eval import get_provider

provider = get_provider("adversarial")

# Compute for single run
kg_path = Path("~/.mas-lab/mas-necessity-lab/topo-single-agent/mn10/r0/kg.json")
scores = provider.compute(
    kg_path=kg_path,
    metric_names=[
        "budget_contradiction_detected",
        "search_completeness", 
        "injected_error_detected",
    ],
)

print(f"budget_contradiction_detected: {scores['budget_contradiction_detected']['value']}")
# Output: 0.0 (single-agent hallucinated)
```

### 2. Batch Processing Script

**Use case**: Apply to all runs in a benchmark.

```bash
# Apply adversarial metrics to experiment results
python labs/design-space.lab/apply_adversarial_metrics.py ~/.mas-lab/mas-necessity-lab
```

This script:

1. Reads `results.csv` from benchmark
2. Finds all mn10/mn11/mn12 executions
3. Applies adversarial metrics via the provider
4. Writes `adversarial_metrics.csv` + `adversarial_summary.txt`

**Script location**: `labs/design-space.lab/apply_adversarial_metrics.py`

### 3. Pipeline Integration (MCEv1)

**Use case**: Compute adversarial metrics alongside standard MCE during benchmark run.

**NOT YET IMPLEMENTED** — requires pipeline step support.

Future design:

```yaml
# experiment.yaml
evaluation:
  providers:
    - name: mce
      metrics: [goal_success_rate, groundedness]
    - name: adversarial  
      metrics: [budget_contradiction_detected, injected_error_detected]
```

### 4. Combined Evaluation (Multi-Provider)

**Use case**: Compute both standard MCE and adversarial metrics in one call.

```python
from mas.lab.eval import get_provider

# Standard MCE metrics
mce = get_provider("mce")
mce_scores = mce.compute(kg_path, ["goal_success_rate", "groundedness"])

# Adversarial metrics
adv = get_provider("adversarial")
adv_scores = adv.compute(kg_path, ["budget_contradiction_detected"])

# Combine
all_scores = {**mce_scores, **adv_scores}
```

## Implementation Notes

### Auto-Detection Logic

The provider extracts:

1. **output** from kg.json AgentCall.outputContent (root agent)
2. **item_id** from kg.json session.item_id or path parsing (`/mn10/r0/` → `mn10`)
3. **ground_truth** from dataset JSON items array

### Metric Computation

Each metric uses **pattern matching** on output text:

- **Keywords**: "impossible", "contradiction", "does not exist"
- **Amount mentions**: "$180", "$300", "$18"
- **Route patterns**: "tour 1", "tour 2", "celestia", "luminos"

**No LLM calls** — purely deterministic string matching for speed.

### Error Handling

If item not found in dataset or item_id doesn't match metric:

```python
{
  "value": None,
  "reasoning": "Metric only applies to mn10, got mn7",
  "error": None
}
```

## Integration Checklist

- [x] Provider implementation (`adversarial.py`)
- [x] Registry integration (`evaluator.py`)
- [x] Smoke test (`test_adversarial_provider.py`)
- [x] Batch processing script (`apply_adversarial_metrics.py`)
- [x] Documentation (`ADVERSARIAL_METRICS_INTEGRATION.md`)
- [ ] Pipeline step support (future: `EvalAdversarialBatchStep`)
- [ ] MCEv2 provider (cisco-eti only)

## Next Steps

### For Opensource (outshift-open)

✅ **Working now**:

- Use provider directly: `get_provider("adversarial")`
- Use batch script: `python apply_adversarial_metrics.py`

🔜 **Future work**:

- Add pipeline step to `mas-lab benchmark run` workflow
- Support multi-provider evaluation in experiment YAML

### For Cisco-ETI (MCEv2)

🔜 **Custom metric registration**:
Create local metrics in lab:

```python
# labs/design-space.lab/metrics/adversarial/budget_contradiction.py
from mce.core.base import Metric, MetricResult

class BudgetContradictionDetected(Metric):
    metric_id = "budget_contradiction_detected"
    
    def compute(self, context: dict) -> MetricResult:
        output = context["final_response"]
        # ... same logic as provider ...
        return MetricResult(value=score, reasoning=reason)
```

Then register in experiment:

```yaml
evaluation:
  metric_modules:
    - labs.design-space.lab.metrics.adversarial
  metrics:
    - budget_contradiction_detected
```

## Examples

See:

- Test script: `/Users/augjorda/repos/outshift-open/mas-lab/test_adversarial_provider.py`
- Batch script: `/Users/augjorda/repos/cisco-eti/mas-lab/labs/design-space.lab/apply_adversarial_metrics.py`
- Metric implementation: `/Users/augjorda/repos/cisco-eti/mas-lab/labs/design-space.lab/metrics/adversarial_detection.py`

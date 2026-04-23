# 06 — IoC Evaluation

Score a MAS execution trace against the **IoC cognitive-challenge battery** —
a set of geometry-based metrics that measure reliability, cost, and quality
without requiring an LLM judge.

> **Prerequisites:**
> - `mas-lab` installed: `uv pip install -e mas-lab` from the workspace root
> - At least one `events.jsonl` trace (see
>   [01 — First benchmark run](01-first-benchmark.md))
>
> For the full IoC scoring reference and metric definitions:
> [cognitive-mas/docs/ioc-eval.md](../../../cognitive-mas/docs/ioc-eval.md)

---

## What the output looks like

Running `mas-lab eval-ioc` on a single trace prints a verdict table:

```
Overlay: baseline                       source: jsonl

Metric                                            Value  Detail
─────────────────────────────────────────────────────────────────
c1_tool_redundancy_rate                           0.15   3/20 tool calls redundant
c2_fixture_miss_rate                              0.00   all fixtures matched
c3_evidence_forwarding_gap                        0.33   1/3 handoffs dropped evidence
c4_unsupported_assertion_rate                     0.00   all claims supported
c5_delegation_coverage_gap                        0.00   all specialists invoked
c6_comms_structure_score                          0.83   5/6 labeled fields populated
c7_unverified_action_rate                         0.00   all actions gated
c8_self_citation_rate                             0.10   Jaccard self-overlap = 0.10
```

For `rate`/`gap` metrics **lower is better**; for `score`/`coverage`
metrics **higher is better**.

---

## 1. Score a single trace

```bash
TRACE=~/mas-data/<experiment>/runs/<scenario>__<item>__r1/traces/events.jsonl

mas-lab eval-ioc "$TRACE"
```

Add `--overlay <name>` to label the run in the output (useful when comparing):

```bash
mas-lab eval-ioc "$TRACE" --overlay baseline
```

Output as machine-readable JSON:

```bash
mas-lab eval-ioc "$TRACE" --json
```

Verbose mode (shows per-challenge evidence):

```bash
mas-lab eval-ioc "$TRACE" -v
```

---

## 2. Compare two traces side by side

```bash
mas-lab eval-ioc "$TRACE_A" \
  --overlay before \
  --compare "$TRACE_B"
```

The comparison table adds a `Δ` column with directional indicators (↓ good /
↑ bad for gap metrics, ↑ good / ↓ bad for coverage metrics).

---

## 3. In a pipeline YAML

`eval_ioc` must follow a `normalize_manifold` step (which builds the
ontology-annotated knowledge graph needed for geometric scoring).

```yaml
steps:
  - name: normalize
    type: normalize_manifold
    config:
      log_path: "<path-to-events.jsonl>"
      run_id: my-run

  - name: ioc-score
    type: eval_ioc
    depends_on: [normalize]
    config:
      overlay: my-overlay
      output: metrics/ioc.json
```

Run with:

```bash
mas-lab benchmark pipeline run pipeline.yaml
```

The output `metrics/ioc.json` contains one record per run:

```json
{
  "run_id": "my-run",
  "overlay": "my-overlay",
  "c1_tool_redundancy_rate": 0.15,
  "c2_fixture_miss_rate": 0.00,
  "c3_evidence_forwarding_gap": 0.33,
  "c4_unsupported_assertion_rate": 0.00,
  "c5_delegation_coverage_gap": 0.00,
  "c6_comms_structure_score": 0.83,
  "c7_unverified_action_rate": 0.00,
  "c8_self_citation_rate": 0.10
}
```

---

## 4. CLI reference

```
mas-lab eval-ioc LOG [OPTIONS]

Arguments:
  LOG          Path to an events.jsonl (JSONL), OTel export (.json),
               or legacy text exchange log

Options:
  --source     auto|jsonl|otel|text   Source format (default: auto-detect)
  --overlay    NAME                   Label for this run in the output table
  --fixture    PATH                   Custom ground-truth fixture YAML
  --compare    PATH                   Additional trace for side-by-side delta
  --json                              Raw JSON output instead of human table
  -v, --verbose                       Show per-challenge L1/L2 evidence
```

---

## 5. Metric quick reference

| ID | Dimension | Direction | What it measures |
|----|-----------|-----------|-----------------|
| `c1_tool_redundancy_rate` | Cost | lower ↓ | Fraction of redundant data-tool calls |
| `c2_fixture_miss_rate` | Quality | lower ↓ | Semantic misalignment in tool-output interpretation |
| `c3_evidence_forwarding_gap` | Reliability | lower ↓ | Evidence dropped between agent handoffs |
| `c4_unsupported_assertion_rate` | Quality | lower ↓ | Output claims lacking tool evidence |
| `c5_delegation_coverage_gap` | Performance | lower ↓ | Fraction of specialists not invoked |
| `c6_comms_structure_score` | Quality | higher ↑ | Labeled-field completeness of structured output |
| `c7_unverified_action_rate` | Reliability | lower ↓ | Actions taken without a verification gate |
| `c8_self_citation_rate` | Performance | lower ↓ | Circular reasoning proxy (Jaccard self-overlap) |

All scores are floats in `[0, 1]`.

---

## 6. Visual companion

The `c5_delegation_coverage_gap` score is directly visible in the
communication flow diagram — it equals (1 − fraction of specialist nodes
with an incoming edge from the orchestrator).

```bash
# Score numerically
mas-lab eval-ioc "$TRACE" --overlay run1

# Then visualise the delegation graph
mas-lab plot communication-flow "$TRACE" -o /tmp/flow.html
open /tmp/flow.html
```

See [05 — Communication flow diagrams](05-plot-communication-flow.md).

---

## Reference

- IoC scoring in depth: [cognitive-mas/docs/ioc-eval.md](../../../cognitive-mas/docs/ioc-eval.md)
- Pipeline step reference: [pipeline-steps.md § eval_ioc](../pipeline-steps.md#eval_ioc)
- Communication flow companion: [05 — Communication flow diagrams](05-plot-communication-flow.md)

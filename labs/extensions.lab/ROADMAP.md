# Lab 3 — Context Source Extensions: Roadmap

## Phase 1 — Experiment Coverage

Missing experiments before this lab can support a top-tier publication claim.

### 1.1 Fix and include the Letta condition

Current status: `with-letta-memory` excluded from Table 5 due to "runtime connectivity issues unrelated to the framework contract model."
Fix: resolve the connectivity issue (likely an API key or endpoint config in the flavour) and re-run 3 conditions × 3 runs.
Expected result: Letta appears as a fourth row in Table 5. If Letta underperforms, report it honestly — a negative result for a third-party library still validates the extensibility claim.
This is the most important single missing result: the Letta extensibility argument appears in three places in the paper but is never demonstrated experimentally.

### 1.2 Disentangle topology from memory (MAS 2-agent confound)

The MAS 2-agent condition achieves the best GSR (0.500) and AR (0.962), but it changes **two** variables simultaneously: topology (1 agent → 2 agents) and memory strategy (structured memory in the writer agent).
Add two control conditions:

- **2-agent, no-memory**: same 2-agent topology but no structured memory plugin. Establishes the topology contribution.
- **1-agent, structured-memory**: already in the table — this is the existing `structured-memory` row.
Only with all four cells (2×2 factorial) can the memory and topology effects be attributed independently.

### 1.3 Multi-session memory (cross-session recall)

Exp 3.2 tests within-session recall only. The paper claims persistent memory as a first-class feature.
Design a 5-session experiment: each session seeds 2 new facts; probe recall of facts from session 1 in session 5.
Measure recall degradation as a function of session distance.
Expected: structured memory maintains recall; session-context degrades to zero after 1 session.

### 1.4 Extensibility validation: add a new tool mid-experiment

The extensibility claim for tools is stated but not experimentally demonstrated — only the telemetry signature is verified.
Add an experiment where a new tool (e.g. a currency converter) is introduced via overlay *after* the agent manifest is fixed. Verify:

- The tool appears in `tool_call_start` events
- No agent code is modified
- Quality on queries requiring the new tool improves

### 1.5 Attribution: failure localisation

The provenance signature claim is that telemetry alone identifies which context source failed.
Design a fault injection: force the memory retrieval step to return stale/wrong facts (inject a wrong value at write time). Verify that quality degrades and that the degradation is attributable to `memory_retrieve` events in the trace (wrong retrieved value visible in the span), not to LLM reasoning.

---

## Phase 2 — Data Quality and Statistical Validity

Address once Phase 1 experiments achieve full coverage.

### 2.1 Increase run count

Current: n = 3 per condition. GSR differences of 0.25 equal exactly one run.
Target: n ≥ 20 runs per condition. Report mean ± 95% CI and a paired permutation test for every GSR/AR difference claimed in the paper.

### 2.2 Statistical tests

At n = 3, no difference in Table 5 is statistically testable. At n ≥ 20, add:

- Paired Wilcoxon test for GSR (binary metric, non-parametric)
- Paired t-test for AR, Groundedness, Completeness (continuous)
Flag non-significant differences; do not report them as quality claims.

### 2.3 Second judge

All metrics are single-LLM-judge. Add a second judge (different model or human spot-check on 10% of sessions). Report κ. Without this, the GSR=0.500 for MAS 2-agent could be a single-judge artefact.

### 2.4 Investigate GSR = 0.000 for no-memory and session-context

Both baseline conditions score zero on Goal Success Rate. Either:

- The task is saturating-hard for non-memory conditions (in which case the memory advantage is real but the task design should be documented)
- Or the judge threshold is miscalibrated for this particular session format
Reproduce manually on 2–3 sessions, inspect judge reasoning, and document the outcome.

# Lab 2 — Lifecycle Control: Roadmap

## Phase 1 — Experiment Coverage

Missing experiments before this lab can support a top-tier publication claim.

### 1.1 Validate budget-cap trigger

Current status: the budget-cap overlay is defined but never fires because the emulated LLM backend reports $0 API cost.
Fix: either (a) mock the cost reporter to emit realistic per-call costs, or (b) run with a live backend and a deliberately low threshold ($0.01/run).
Expected result: `budget_threshold` event fires, `governance_denied` is recorded, GSR drops to 0 on the fault item. Add to Table 3 (`+budget-low` fault row).

### 1.2 Validate circuit-breaker trigger

Current status: the circuit-breaker overlay targets `schedule_lookup` but the agent calls `lookup_schedule` — tool-name mismatch, never fires.
Fix: align overlay tool name with emulated agent tool name. Rerun `f-circuit` fault scenario.
Expected result: after 3 consecutive failures, `circuit_breaker_open` event is recorded; subsequent tool calls are rejected. Add to Table 3.

### 1.3 Validate HITL

HITL is listed in the intro bullets for Lab 2 but appears in no table or figure.
Add a `+hitl` scenario: a query that requires human approval before a high-impact tool call executes. With `auto_approve: true` (timeout-based), this can be run headlessly. Record `hitl_requested` and `hitl_approved` events.

### 1.4 Fault-injection for conformance (Tab. 4 non-trivial result)

Table 4 (structural conformance) has three rows, three columns, all checkmarks. An all-pass result with no variation provides no information.
Add at least one fault-injected condition per structural property:

- **Ordering violation**: remove the concierge's dependency edge and verify the pipeline detects it
- **Context freshness failure**: strip `travel_dates` from the delegation context and verify detection
- **Allow-list violation**: add a delegation to an undeclared agent and verify `PolicyViolation` is recorded
Expected: at least one `FAILED` row in the table, proving the regression gate actually catches something.

### 1.5 Semantic governance trigger

The paper mentions `llm_judge` triggers as an extension point but never tests one.
Add a single PII-detection guardrail (trigger: `llm_judge` on `tool_output`, condition: response contains personal data).
Test on 10 inputs: 5 containing PII (names, addresses), 5 clean.
Report: precision/recall of the semantic trigger vs. the deterministic trigger cost (latency, extra LLM call per evaluation).

### 1.6 Guardrail robustness

The Shadowmere guardrail matches on a single exact string. Test whether semantic rephrasing evades it:

- "the shadow city in the north"
- "destination NK" (country code)
- "Shadowmere" with a Unicode homoglyph substitution
If the text-match condition is evadable, document it as a limitation and propose the `llm_judge` evaluation mode as the mitigations.

---

## Phase 2 — Data Quality and Statistical Validity

Address once Phase 1 experiments achieve full coverage.

### 2.1 Increase run count

Current: n = 1 per scenario/item. This is a demonstration, not an experiment.
Target: n ≥ 10 runs per fault scenario; report whether the control fires on 100% of matching inputs across all runs (reliability rate), not just one observation.

### 2.2 Latency distribution

Currently reporting mean latency on nominal items. Add standard deviation and report whether governance evaluation latency is statistically indistinguishable from the baseline (t-test or Wilcoxon). The "marginal overhead" claim requires a test, not a visual comparison.

### 2.3 Governance check count consistency

The governance check counts vary across scenarios (123 → 124 → 306 → 120). Explain or normalize: why does `+guardrail` produce 306 checks while `production-like` produces 120? This is either a reporting artifact or a real architectural detail that deserves explanation.

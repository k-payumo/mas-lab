# Lab 2 — Lifecycle Control: Results

**Status (2026-06-02):** 1 of 6 phase-1 experiments executed end-to-end (the
bit-exactness sub-experiment, ROADMAP.md §1.3 stand-in for "lifecycle-level
reproducibility"). The 5 governance trigger experiments require either a
working live-cost reporter, a curated PII dataset, or an HITL harness — all
out of scope for an autonomous benchmark run.

Numbers below come from
`~/.mas-lab/labs/bit-exactness/bit-exactness/`. The pipeline is in
[`02-bit-exactness/experiment.yaml`](02-bit-exactness/experiment.yaml).

---

## Lab 2 / 5.A — Bit-exactness across replicate runs

**90 executions** (5 topologies × 5 patterns isn't covered here — 02-bit-exactness
uses 3 topologies × 5 patterns × 6 items, but with `n_runs = 3` the per-cell
trace-diff is 3-pairs). All runs succeeded; the new `trace_diff` step compares
each run's `events.jsonl` to its replicate pairs and computes three reliability
metrics.

| Topology         | byte_identical | event_count_match | event_kind_match |
|------------------|---------------:|------------------:|-----------------:|
| linear-pipeline  |         0.000  |             0.667 |            0.667 |
| single-agent     |         0.000  |             0.233 |            0.233 |
| supervised       |         0.000  |             0.267 |            0.267 |

**Reading.**

1. **Bytes are never identical** across replicate runs. This is expected and
   important: LLM stochasticity (nondeterminism in `azure/gpt-4o-mini`
   sampling) propagates into every downstream trace, so any reproducibility
   claim phrased as "bit-identical traces" is *empirically false* on a live
   judge backend. The mas-lab content-addressed cache is what enables
   *replay-level* reproducibility, not run-level bit-exactness.
2. **Linear pipelines reproduce ~67 % of event sequences** at the kind level;
   single-agent and supervised reproduce ~25 %. The gap is structural: a fixed
   pipeline has fewer decision points where the LLM can deviate.
3. `event_count_match == event_kind_match` to three decimal places across all
   30 cells. When the count agrees, the kind sequence agrees — i.e. when two
   runs emit the same number of events they emit *the same kinds in the same
   order*. The variance is entirely in whether the LLM decides to call one
   extra tool, not in which tool it picks.

Outputs:

- `results/trace-diff.csv` (270 rows: 30 (scenario,item) × 3 metrics)
- `results/figure-bit-exactness.png` (bar chart per topology × metric)

---

## ROADMAP status

| §    | Experiment                              | Status              | Blocker |
|------|-----------------------------------------|---------------------|---------|
| 1.1  | Budget-cap trigger validation           | **Not started**     | Needs a live cost reporter mock; the emulated backend returns $0. |
| 1.2  | Circuit-breaker trigger validation      | **Not started**     | Requires fixing the `schedule_lookup` vs `lookup_schedule` overlay/agent mismatch noted in ROADMAP. |
| 1.3  | HITL trigger                            | **Not started**     | Needs an `auto_approve` harness step + dedicated dataset. |
| 1.4  | Fault-injection for conformance         | **Not started**     | Needs three negative-test overlays (ordering / freshness / allow-list violations). |
| 1.5  | Semantic governance (PII llm_judge)     | **Not started**     | Needs a 10-item PII vs clean dataset. |
| 1.6  | Guardrail robustness (homoglyph / rephrase) | **Not started** | Needs adversarial-input dataset. |
| 2.1  | n ≥ 10 per scenario                     | **Partial**         | Bit-exactness already at n=3; flipping `n_runs` re-runs deterministically. |
| 2.2  | Latency distribution (t-test)           | **Not started**     | Needs a `paired_test` step (not yet implemented). |
| 5.A  | Bit-exactness (this report)             | **DONE**            | — |

The bit-exactness pipeline (`02-bit-exactness/experiment.yaml`) is fully
reproducible via `mas-lab benchmark run`. The other phase-1 experiments are
each a 1–2-hour scaffold + 30-minute run away — the harness exists, only
configurations are missing.

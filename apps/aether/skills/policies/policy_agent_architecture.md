# Policy: Verifiable Agent Architecture

**Category**: Agent Design
**Type**: Policy
**Source**: agent-contributions-5scenarios/all-verification-analysis.md

## Principals
1.  **Intent != Outcome**: Validating stated intent (Reachability) is necessary but insufficient.
2.  **Side-Effect Mandatory**: Every change verification MUST include checks for unintended consequences (Differential Analysis).
3.  **Hybrid Verification**: Combine **Static Baselines** (Reliable, fast, intent-focused) with **Agentic Exploration** (Adaptive, slow, side-effect focused).
4.  **Cost of Recall**: In production, False Negatives (Missed Bugs) are infinitely more costly than False Positives (Spurious Tests).

## Standards
*   **Static Layer**: 100% Intent Coverage, <10s Exec. Catches regression.
*   **Agent Layer**: 85%+ Side-Effect Coverage, <60s Exec. Catches novel failure modes.
*   **Metric**: "Bug Detection Rate" is the primary KPI, superseding execution speed.

## Application
*   **Routine Changes**: Use Static Baseline.
*   **Complex/Novel Changes**: Trigger Agentic Layer for side-effect analysis.

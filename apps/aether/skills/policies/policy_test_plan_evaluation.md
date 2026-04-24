# Policy: Test Plan Evaluation & Strategy Selection

**Category**: Network Verification
**Type**: Policy
**Target**: Test Planner Agent

## Intent
Defines how a generated Test Plan must be evaluated before execution, and standards for selecting the appropriate testing strategy.

## 1. Evaluation Metrics (The Rubric)

Every Test Plan must be scored against these dimensions:

### A. Completeness (Intent Coverage)
*   **Definition**: Does the plan verify the *stated objective* of the change?
*   **Goal**: 100%. If <100%, the plan is invalid.
*   **Check**: "If I drain core1, does the plan verify core1 carries 0 traffic?"

### B. Safety (Side-Effect Coverage)
*   **Definition**: Does the plan check for *unintended consequences* on unrelated resources?
*   **Goal**: >80% for high-risk changes, >50% for routine.
*   **Check**: "Does the plan check connectivity for critical services NOT involved in the change?"

### C. Efficiency (Redundancy & Cost)
*   **Definition**: Ratio of distinct verifications to total execution time.
*   **Goal**: <10% Redundancy. Execution time < 10s (Strategic) or < 60s (Exhaustive).
*   **Check**: "Do Test A and Test B verify the exact same condition?" (If yes, remove one).

### D. Time-to-Detect (TTD)
*   **Definition**: How deep in the stack is the failure found?
*   **Goal**: Prioritize Control Plane (Fast) > Data Plane (Medium) > End-to-End (Slow).
*   **Check**: "Does the plan check routing tables *before* running a traceroute?"

## 2. Strategy Selection

The Test Planner must select a strategy based on the **Change Risk Profile**.

### Strategy A: Strategic (DEFAULT)
*   **Profile**: Standard changes (Route add, Description change).
*   **Focus**: 100% Intent, Key Side-Effects, Fast TTD.
*   **Constraint**: Max 10 tests, Max 10s execution.
*   **Composition**:
    *   1-2 Control Plane checks (e.g., Route existence).
    *   1-2 Critical Intent checks (e.g., Reachability).
    *   1 Representative Side-Effect check (e.g., Neighbor reachability).

### Strategy B: Exhaustive (High Risk)
*   **Profile**: Core architectural changes (Drain node, Firewall replacement).
*   **Focus**: Maximum Safety. Redundancy is acceptable for higher confidence.
*   **Constraint**: Unlimited tests, Max 60s execution.
*   **Composition**:
    *   Full Control Plane validation.
    *   N*M Reachability Matrix (All Sources -> All Destinations).
    *   Differential Analysis (Pre vs Post).
    *   Protocol State Verification.

## 3. Self-Correction Protocol

Before submitting a plan, the Agent MUST:
1.  **Draft** the initial plan.
2.  **Evaluate** against the Metrics (A-D) for the selected Strategy.
3.  **Optimize**:
    *   If Efficiency is low, remove redundant tests.
    *   If TTD is high, reorder tests (put fast checks first).
    *   If Completeness < 100%, fail and request clarification.

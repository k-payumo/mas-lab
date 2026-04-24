# Skill: Evaluate Test Plan (Strategic vs Exhaustive)

**Category**: Network Verification / Model Evaluation
**Type**: Template
**Language**: Python / Logic
**Source**: policy_test_plan_evaluation.md

## Intent
Evaluates a proposed Network Test Plan against key metrics (Completeness, Redundancy, Efficiency, TTD) to determine its fitness for execution. This skill should be used by the **Test Planner** to self-assess its own output.

## Context
When the Test Planner generates a `TestPlan`, it must call this skill to validate it before submission. It supports **Strategic** (Default) and **Exhaustive** strategies.

## Inputs
*   `test_plan`: (List[Test]) The proposed list of tests.
*   `strategy`: (Enum: "STRATEGIC", "EXHAUSTIVE") The target strategy.
*   `change_type`: (String) e.g., "Add Route", "Drain Node".

## Logic (Pseudo-code)

Function: `test_plan_evaluation.evaluate_test_plan`

The evaluation logic follows the standard metrics for network verification tasks.
See `src/aether_mas/skills/test_plan_evaluation.py`.
    

(See python implementation for remaining logic)



## Template Usage (Prompt)

You are the Test Evaluator. Given the planned tests:
1.  **Check Completeness**: Does the plan verify the core objective?
2.  **Check Strategy**:
    *   **Strategic**: Ensure execution time is minimal (<10s). Focus on Control Plane checks first.
    *   **Exhaustive**: Ensure comprehensive safety. Allow redundancy (e.g., verifying from multiple sources).
3.  **Calculate Metrics**: Estimate Redundancy and Efficiency.
4.  **Audit**: If the plan fails constraints, list specific improvements (e.g., "Remove Test 3 (Redundant)").

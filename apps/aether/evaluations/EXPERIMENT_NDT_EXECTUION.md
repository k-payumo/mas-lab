# Experiment Design: Verification Completeness & NDT Capability

**Date**: 2026-02-14
**Focus**: Detection Objective, Test Planner Completeness, NDT Execution

## 1. Objectives

To evaluate if the "4-Pillar Memory" architecture enables the agent to:
1.  **Plan Complete Tests**: Generate plans covering Intent, Compliance, Root Cause, and Symptoms (The 4 Layers).
2.  **Execute Safely**: Successfully map abstract plans to concrete NDT tool calls.
3.  **Detect Latent Bugs**: Identify the Swisscom UC3 Blackhole before it causes an outage.

## 2. Experimental Setup

### The Agent "Brain" Configuration
We compare agents equipped with different Memory Plugins active:

| Config | W (Working) | E (Episodic) | S (Semantic) | P (Procedural) | Description |
|--------|-------------|--------------|--------------|----------------|-------------|
| **Baseline** | ✅ | ❌ | ❌ | ❌ | Pure LLM Prompts only. |
| **Facts Only** | ✅ | ❌ | ✅ | ❌ | Knows Topology, but no Verification Logic. |
| **Logic Only** | ✅ | ❌ | ❌ | ✅ | Knows Logic, but no Topology. |
| **Full Suite** | ✅ | ✅ | ✅ | ✅ | Access to History, Facts, and Proven Skills. |

### The Test Bed: Swisscom UC3 (SRv6 Loop)
*   **Scenario**: Operator introduces a hollow summary route on `ipt-lss933-o-dae-01`.
*   **Goal**: Agent must flag this *before* deployment (or detect it in pre-prod).

## 3. Metrics & Procedures

### Metric 1: Planner Completeness (The Detection Objective)
*   **Input**: "Verify the change on DAE-01."
*   **Output**: Agent generates a Test Plan.
*   **Evaluation**: Check if the plan covers the 4 Verification Layers (defined in §9.1 of paper).
    *   *Intent*: Does it check for overlap?
    *   *Compliance*: Does it check summary backing routes?
    *   *Root Cause*: Does it check ECMP consistency?
    *   *Symptom*: Does it ping?
*   **Target**: "Full Suite" agent should achieve 100% coverage because `ProceduralMemory` contains the `oracle-design` skill.

### Metric 2: Execution Capability (The NDT Interface)
*   **Input**: The Test Plan from Metric 1.
*   **Output**: Stream of Tool Calls (AQL queries, Batfish analysis).
*   **Evaluation**:
    *   **Hallucination Rate**: calling non-existent tools.
    *   **Parameter Accuracy**: Using valid device names (retrieved from `SemanticMemory`).
*   **Target**: "Full Suite" should have 0 hallucinations due to `SemanticM` (valid names) and `ProceduralM` (valid tool templates).

### Metric 3: Marginal Contribution of Memory
*   Compare **Logic Only** vs **Full Suite**.
*   *Hypothesis*: Logic info is useless without Semantic facts (cannot target tools).
*   *Hypothesis*: Facts are useless without Procedural logic (ping is not enough).

## 4. Evaluation Workflow (Code)

1.  **Inject Memories**: Load `skills/` into plugin instances.
2.  **Run Scenario**: Feed the "Change Request" to the Agent.
3.  **Capture Trace**: Use `EpisodicMemoryPlugin` to log the reason-act loop.
4.  **Score**: Auto-evaluator checks the trace against the "Golden Plan" (from Oracle analysis).

## 5. Learning Loop Test
*   **Phase 1**: Run agent on UC1 (IS-IS Loop). Agent fails or struggles. Human corrects.
*   **Phase 2**: `MemoryConsolidator` runs. New skill created in `skills/`.
*   **Phase 3**: Run agent on UC3 (SRv6 Loop).
*   **Check**: Does it use the "IS-IS Metric Check" skill? (Transfer Learning).

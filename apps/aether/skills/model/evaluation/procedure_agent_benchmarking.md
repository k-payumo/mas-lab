# Procedure: Agentic Contribution Benchmarking

**Category**: Model Evaluation
**Type**: Procedure
**Version**: 1.0

## Intent
Methodology for benchmarking AI agents in network verification tasks against static baselines.

## Experimental Design

### 1. Data Collection
*   **Primary Source**: Execution logs (e.g., `tool_call_debug.log`).
*   **Secondary Sources**: Pre-defined test specs (`verifications.yaml`), Network configurations.
*   **Scope**: Multiple scenarios (Traffic Engineering, Security Policy, etc.) with Good/Bad candidates.

### 2. Metrics Definition

#### Detection Metrics
*   **Bug Detection Rate**: `(Bugs Detected / Total Critical Bugs) * 100%`
*   **Coverage**: Intent validation + Side-effect analysis.
*   **Precision**: `True Positives / (True Positives + False Positives)`

#### Efficiency Metrics
*   **Redundancy Rate**: `(Duplicated Operations / Total Operations) * 100%`
*   **Execution Time**: Total time for verification.
*   **Cost-Quality Score**: Ratio of useful operations and wasted time.

### 3. Baseline Comparison
*   Compare against **Manually Authored Tests** (Static CI/CD).
*   Measure **Gap**: Difference in detection rate and coverage.

### 4. Analysis
*   **Counterfactual Analysis**: Determine if bugs required specific data sources (Queries vs. Tools).
*   **Optimization Analysis**: Identify bottlenecks (e.g., repeated queries) and potential optimizations (Caching).

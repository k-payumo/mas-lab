# Procedure: Designing Network Verification Oracles

**Category**: Network Verification
**Type**: Procedure
**Version**: 1.0

## Intent
This procedure outlines the systematic methodology for designing network verification oracles (tests) to ensure comprehensive bug detection and minimal redundancy.

## Methodology Overview

The design process consists of four stages:

1.  **Exhaustive Generation**: Brainstorm all possible tests.
2.  **Redundancy Analysis**: Identify and remove duplicate or subset tests.
3.  **Dimensional Orthogonalization**: Group tests by measuring dimensions.
4.  **Coverage-Efficiency Optimization**: Select the minimal set for target coverage.

## Stage 1: Exhaustive Test Generation

Generate tests across three categories:

### Category A: Structural Validation (Control Plane State)
*   **Hollow Summary Detection**: Check if summary has backing routes in L1 table.
*   **ECMP Consistency Check**: Verify all ECMP next-hops can reach destination.
*   **Route Aggregation Conflict**: Check summary next-hop vs specific route next-hops.
*   **IS-IS Level Boundary Leak**: Verify no unexpected routes cross L1/L2 boundary.
*   **Summary Advertisement Correctness**: Verify summary only advertised to correct level.

### Category B: Differential Analysis (Before/After Comparison)
*   **Routing Table Differential**: List all routing changes.
*   **Reachability Matrix Differential**: Compare reachability for all (src, dst) pairs.
*   **ECMP Path Analysis**: Test each ECMP path explicitly.
*   **Traffic Impact Quantification**: Quantify packet loss for critical prefixes.

### Category C: Operational Validation (Intent & Business Impact)
*   **Critical Prefix Preservation**: Verify existing metros preserve connectivity.
*   **New Metro Traffic Routing**: Verify new metros route correctly.
*   **SRv6 Locator Reachability**: Verify all SRv6 locators reachable.
*   **Intent Constraint Validation**: Validate operational intent preserved.

## Stage 2: Redundancy Analysis

Analyze test pairs using three criteria:
1.  **Detection Overlap**: Do both tests detect the same bug? (Duplicate, Subset, Complementary)
2.  **Diagnostic Value**: Does each test provide unique diagnostic info? (Unique, Redundant, Additive)
3.  **Applicability**: Is the test applicable?

## Stage 3: Dimensional Orthogonalization

Map tests to orthogonal dimensions:
*   **D1: Structural (Control Plane)**
*   **D2: Data Plane**
*   **D3: Differential**
*   **D4: Operational Intent**
*   **D5: Protocol Invariants**
*   **D6: ECMP-Specific**
*   **D7: Critical Resources**
*   **D8: Informational**
*   **D9: Performance**
*   **D10: Resilience**

## Stage 4: Coverage-Efficiency Optimization

Select tests to maximize coverage while minimizing execution time.
*   **Goal**: 100% Bug Detection, <10s Execution Time.

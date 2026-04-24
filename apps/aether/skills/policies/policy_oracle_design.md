# Policy: Network Oracle Design

**Category**: Network Verification
**Type**: Policy
**Source**: swisscom-uc3-summarization-blackhole/oracle-impact-analysis.md

## Principals
1.  **Prioritize Fast Failure**: Tests that detect root causes (e.g., control plane checks) should run before symptom checks (e.g., reachability).
2.  **Explicit > Implicit**: Prefer explicit state validation (ECMP Consistency) over inferred failures (Packet Loss).
3.  **Optimization Target**: Aim for **95% effective coverage** with **<10s execution**. The last 5% of coverage often costs 2-3x in execution time.
4.  **Orthogonality**: Avoid redundant tests unless they provide distinct diagnostic value or increase confidence significantly.

## Standards
*   **Minimal Oracle**: Reactive, high latency (Wait for packet loss).
*   **Optimized Oracle**: Proactive, low latency (<2s detection), root cause focused. **(RECOMMENDED)**
*   **Comprehensive Oracle**: Redundant, high latency (Pedagogical/Research only).

## Application
When designing a test plan for a network change:
1.  Start with **Control Plane** checks (T1, T2).
2.  Add **Data Plane** sampling (T3).
3.  Only add **Exhaustive Path Analysis** (T2.3, T3.4) if critical resources are involved or ambiguity exists.

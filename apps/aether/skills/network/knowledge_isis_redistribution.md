# Knowledge: IS-IS Redistribution Loops

**Category**: Network Protocols
**Type**: Semantic Knowledge
**Source**: Experiment swisscom-uc1-isis-loop

## Definition
A routing loop caused by **bidirectional redistribution** with incorrect metric types between two IS-IS domains (e.g., CORE and AGGREGATION).

## Mechanism
1.  **Metric-Type Internal**: When redistribution uses `metric-type internal`, routes are imported with metrics indistinguishable from native routes.
2.  **Bidirectional Flow**:
    *   **CORE -> AGGREGATION**: Redistributed.
    *   **AGGREGATION -> CORE**: Re-redistributed back into CORE appearing as better or equal cost paths.
3.  **Result**: Traffic bounces between the redistribution routers (DAE), never reaching the destination.

## Key Indicators
*   **Topology**: Presence of "Distribution Aggregation" (DAE) routers participating in two domains.
*   **Configuration**: `redistribute isis <process> level-2 metric-type internal`.
*   **Observability**: High CPU on DAE routers, loop detected messages, traceroute bouncing between DAEs.

## Mitigation
*   **Route Tagging**: Applying tags during redistribution to prevent re-import.
*   **Metric Type External**: Using `metric-type external` to differentiate redistributed routes.

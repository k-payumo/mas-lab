# IS-IS Redistribution & Loop Prevention

**Domain**: Network/Routing/IS-IS
**Type**: Declarative Knowledge (Invariants)
**Tags**: isis, redistribution, loops, metric-type, route-leaking

## Core Concepts

### Bidirectional Redistribution Risks
Redistributing routes between two routing domains (e.g., Level-1 <-> Level-2, or Process A <-> Process B) creates a risk of routing loops if not managed correctly.
- **Risk**: A route from Domain A is redistributed to B, then re-advertised back to A.
- **Result**: If the re-advertised route has a better (lower) metric than the original, traffic loops between the redistribution points.

### Metric Types in IS-IS
IS-IS supports different metric styles which affect route preference:
- **Internal**: Standard interface costs. Highest preference.
- **External**: Used for redistributed routes. Lower preference than Internal.
- **The Loop Mechanism**: If you redistribute as `metric-type internal`, the redistributed route competes directly with native routes. If the cost is lower, it wins, potentially causing a loop.

### Prevention Strategies

1.  **Metric-Type Manipulation**:
    *   Always redistribute as `metric-type external` when moving between domains of equal trust.
    *   This ensures "Native Internal" > "Redistributed External".

2.  **Route Tagging (The Gold Standard)**:
    *   **Tag** routes when they leave Domain A (e.g., `tag 100`).
    *   **Block** routes with `tag 100` when entering Domain A (or re-entering from B).
    *   *Rule*: `distribute-list route-policy DENY_TAG_100 in`.

## Troubleshooting Workflow

1.  **Identify Loop**: Traceroute shows hopping between two routers (e.g., A -> B -> A).
2.  **Check Route Origin**: Look at the routing table entry for the looped prefix.
    *   Is it `i L2` (Internal) or `i L2 ext` (External)?
    *   Who is the neighbor advertising it?
3.  **Inspect Configuration**:
    *   Look for `redistribute isis X level-2 metric-type internal`.
    *   Check for missing Route Policies (`route-policy`) or Tagging.

# Procedure: Adaptive Verification Strategy

**Domain**: Verification/Methodology
**Type**: Procedural Knowledge (Process)
**Tags**: testing, adaptive, query-first, side-effects

## The "Query → Parameterize → Verify" Pattern
Unlike static CI/CD which runs fixed tests, an Adaptive Agent must discover *what* to test before proving it works.

### Phase 1: Discovery (The Data Layer)
*Goal*: Understand the blast radius of the change.
*Action*: Use Graph Queries (AQL) or Show commands.
*Examples*:
- "Which devices are affected by the config change?"
- "What are the neighbors of the drained router?"
- "Which ACLs reference the modified object group?"

### Phase 2: Hypothesis Generation
*Goal*: Formulate specific test cases based on discovery.
*Logic*:
- IF `router_drain` THEN `verify_traffic_shift(neighbors)`.
- IF `acl_change` THEN `verify_policy_equivalence(src, dst)`.
- IF `mtu_change` THEN `verify_ospf_adjacency(interface)`.

### Phase 3: Execution (The Compute Layer)
*Goal*: Prove or disprove the hypothesis using specialized tools.
*Action*: Run the parameterized verification tool.
*Note*: Tools are expensive (time/compute). Only run what Phase 2 identified.

## Side-Effect Analysis
Static tests often miss side-effects because they only assert Positive Intent ("Does X work?").
Adaptive Verification must assert Negative Intent ("Did Y break?").

**Strategy**:
1.  **Topology-Dependent Tests**: If a link is touched, check *all* protocols on that link, not just the one changed.
2.  **State-Based Tests**: Diff the routing table before/after. If a route changed that *wasn't* supposed to, it's a side-effect.

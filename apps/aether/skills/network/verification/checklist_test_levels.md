# Checklist: Network Test Plan Levels

**Category**: Network Verification
**Type**: Checklist
**Version**: 1.0

## Intent
Ensure that network verification plans cover all necessary layers of the network stack and types of changes.

## Level 1: Control Plane / Configuration Values
*   [ ] **Routing State**: Verify routing table entries (e.g., summary routes, specific routes).
*   [ ] **Protocol Invariants**: Check for protocol-specific consistency (e.g., IS-IS level boundaries).
*   [ ] **Configuration Syntax**: Validate configuration lines.
*   [ ] **Change Tracking**: List added/removed/modified routes.
*   [ ] **Fast Detection**: Tests should execute in < 2s.

## Level 2: Data Plane Structures (Single Node Isolation)
*   [ ] **FIB State**: specific forwarding table entries.
*   [ ] **Next-Hop Resolution**: Verify next-hops are resolvable.
*   [ ] **ECMP Mechanics**: Check ECMP hashing and next-hop validity validation on single nodes.
*   [ ] **Forwarding Impact**: Verify implicit forwarding behavior.

## Level 3: End-to-End Behavior
*   [ ] **Reachability Matrix**: Validate (src, dst) pair reachability.
*   [ ] **Multi-hop Paths**: Verify complete paths across the network.
*   [ ] **Intent Validation**: Check business-level requirements (e.g., "Metro A can reach Metro B").
*   [ ] **Differential Analysis**: Compare reachability before and after changes.
*   [ ] **Latent Failures**: Detect issues only visible during packet forwarding.

## Change Visibility
*   [ ] **Visible Changes**: Check for immediately observable state changes (routing tables, config).
*   [ ] **Latent Changes**: Check for issues only observable via traffic simulation or differential analysis.

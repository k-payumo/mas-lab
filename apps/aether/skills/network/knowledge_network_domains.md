# Knowledge: Network Domains (TITAN, CORE, AGGREGATION)

**Category**: Network Architecture
**Type**: Semantic Knowledge
**Source**: Swisscom Use Case 1

## Definition
A common three-tier network architecture using distinct IS-IS domains to segregate routing.

### 1. TITAN (Backbone)
*   **Role**: Backbone network interconnecting metro core infrastructure.
*   **Protocol**: IS-IS Level 2.
*   **Routers**: CME (Core Metro Edge).
*   **Scope**: Provides inter-region connectivity.

### 2. CORE (Metro Core)
*   **Role**: Metro core routing between distribution points.
*   **Protocol**: IS-IS Level 2.
*   **Routers**: DAE (Distribution Aggregation Edge) - Dual Role.
*   **Scope**: Connects TITAN to AGGREGATION.

### 3. AGGREGATION (Metro Edge)
*   **Role**: Metro aggregation layer.
*   **Protocol**: IS-IS Level 2.
*   **Routers**: DAE (connecting to Core), DES (Distribution Edge Switches).
*   **Scope**: Connects access layer to core.

## Relationships
*   **Redistribution Points**: DAE routers sit at the boundary of CORE and AGGREGATION.
*   **Risk**: Improper redistribution configuration on DAE routers creates routing loops.

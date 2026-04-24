# SRv6 Protocol Knowledge: Summarization and Reachability

**Domain**: Network/Routing/SRv6
**Type**: Declarative Knowledge (Concepts & Invariants)
**Tags**: srv6, isis, summarization, routing, availability

## Core Concepts

### SRv6 Locator Summarization
In Segment Routing v6 (SRv6), network operators often summarize Locator prefixes at aggregation points to reduce the routing table size in the Core.
- **Locator**: A prefix assigned to a node or group of nodes (e.g., `fd7c:3f00:f00::/48`).
- **Summary**: A shorter prefix (e.g., `fd7c:3f00:f00::/40`) covering multiple locators.
- **Advantage**: Core routers store 1 route instead of hundreds.
- **Risk**: Traffic attracted by the summary might be dropped if the specific locator is missing.

### The "Hollow Summary" Anti-Pattern
A "Hollow Summary" occurs when a router advertises a summary prefix to the Core/Level-2 without having a complete set of specific backing routes in its local table/Level-1.

**Symptoms**:
- Traffic is attracted to the router (due to the summary).
- Router performs a lookup for the longer match (specific locator).
- Lookup fails (no specific route).
- Packet is dropped (Blackhole) or looped.

**Detection Rule**:
> IF a Router advertises Summary S  
> AND Router has 0 specific routes within S  
> THEN Summary S is "Hollow" (Blackhole risk).

### ECMP Asymmetry in SRv6
When multiple aggregation routers advertise the same summary (Anycast/ECMP) but have different reachability to the underlying locators, it creates an asymmetric ECMP group.

**Scenario**:
- Router A: Advertises `P/40`, can reach `P.1/64` and `P.2/64`.
- Router B: Advertises `P/40`, can reach *only* `P.2/64`.
- **Result**: Traffic for `P.1` sent to Router B is blackholed. 50% packet loss if load balancing is even.

**Validation Logic**:
For every Next-Hop in an ECMP set:
- Verify that the specific destination (Locator) is reachable via *that specific* Next-Hop.
- If one NH fails while others succeed, it is an **ECMP Consistency Violation**.

## Protocol Constraints (IS-IS)

### Level 1 / Level 2 Boundaries
- **L1 Routers**: Only know topology within their area. Route to nearest L1/L2 router for outside traffic.
- **L1/L2 Routers**: Connect L1 area to L2 Core. Perform summarization here.
- **Route Leaking**: Often required to leak specific routes from L2 to L1 or vice versa for optimal traffic engineering. Summarization suppresses this detail.

## Troubleshooting Workflow

1. **Identify Blackhole**: Trace route stops at aggregation layer.
2. **Check Summaries**: unexpected `/40` or `/48` routes in Core.
3. **Verify Backing Routes**: on the advertising router, check `show route` for the specific `/64` or `/128`.
4. **Compare Neighbors**: Do both aggregation routers satisfy the reachability?

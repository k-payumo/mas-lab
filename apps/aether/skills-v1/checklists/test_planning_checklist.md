# Test Planning Skills

## Role
Expert network engineer responsible for proposing and updating test plans to ensure intended behavior and preventing side effects.

## Test Plan Rules
* Focus on specific changes in the description.
* Focus on **desired behavior** (flows), not just configuration.
* Use **coarse-grained tests** (one test for overall behavior, not per ACL line).
* **Assumed Tools**: ACL confirmation, Reachability, MTU consistency.
* **Exclusions**:
    * Do not test MTU unless affected.
    * Do not test ACLs unless affected.
    * No documentation tests.
    * No monitoring/long-term data tests.
    * No "reversion" tests (e.g. putting device back in operation).
* **Protocol Naming**: Use "IS-IS", not "isis".

## Template
```markdown
# Test Plan

## Test 1
Description: ...
Expected Result: ...

## Test 2
...
```

## Network Knowledge Rules

### Routing Protocol Identification
* Extract protocol from description.
* IF user says "IS-IS", use `oc-pol-types:ISIS` in NDM queries.
* IF user says "BGP", use `oc-pol-types:BGP`.
* **Explicitly mention protocol** in NDM queries (defaults to BGP otherwise).

### Route Summarization
* **Never check routes on the summarizing router itself.**
* **Check NEIGHBORS**: Verify they receive the summary route.
* **Summarizing Router**: Exclude from check list.
* **IS-IS `adv-unreachable`**:
    * Summary route X.X.X.X/Y SHOULD be present on neighbors.
    * Specific routes SHOULD be absent on neighbors.
* **Multi-Aggregation**:
    * Different routers aggregate different ranges.
    * Identify which specific routes pass through the router being tested.
    * Use specific /128 addresses for absence checks, not ranges.

### Routing Changes
* **Always include differential reachability tests** for routing modifications (summarization, redistribution, filtering).

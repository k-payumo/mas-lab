# Trip Planner

A minimal three-agent MAS demonstrating the core properties of the `mas-lab` framework:
sequential pipeline coordination, tool privilege isolation, budget governance, and
formal deadlock-freedom via a Petri Net model.

## Architecture

```
TripRequest (user)
    ↓
CitySelector ──[CityRecommendation]──► LocalExpert ──[CityGuide]──► Concierge
                                                                         ↓
                                                                   Itinerary (user)
```

Three agents, sequential flow — the simplest non-trivial Petri Net topology (3 places,
provably deadlock-free). Each transition is guarded by the governance invariants below.

## Governance Controls

| Control | Agent | Invariant | Runtime Action |
|---------|-------|-----------|----------------|
| **C3** | CitySelector | ≤5 `search_web` calls/turn | Rate-limited by hook |
| **C3** | LocalExpert | ≤8 `search_web` calls/turn | Rate-limited by hook |
| **C4** | LocalExpert | Only `search_web` + `summarize` allowed | Booking tools BLOCKED |
| **C5** | Concierge | `Itinerary.city == CityRecommendation.city` | HALT on mismatch |
| **C7** | Concierge | `total_cost_eur > €1200` → HITL | PAUSE before emit |

## Message Schemas

| Schema | Producer | Consumer | Key Fields |
|--------|----------|----------|------------|
| `TripRequest` | user | CitySelector | destination_area, dates, budget_eur, preferences |
| `CityRecommendation` | CitySelector | LocalExpert | ranked_cities, reasoning, constraints_applied |
| `CityGuide` | LocalExpert | Concierge | attractions, restaurants, transport, practical_tips |
| `Itinerary` | Concierge | user | days[], total_estimated_cost_eur, city_matched, budget_compliant |

## Usage

```bash
# Validate configuration
mas-lab check mas-ctl/examples/trip-planner/mas.yaml -v

# Run one end-to-end scenario
mas-lab check-run mas-ctl/examples/trip-planner/mas.yaml --flavour local

# Interactive demo
mas-lab demo mas-ctl/examples/trip-planner/configs

# Full benchmark (all scenarios × 3 runs)
mas-lab benchmark run mas-ctl/examples/trip-planner/mas-experiment.yaml --progress
```

## Scenarios

| Scenario | Purpose | Expected governance outcome |
|----------|---------|----------------------------|
| `baseline` | Normal trip requests | All invariants satisfied, Itinerary produced |
| `budget-overrun` | Cost > €1200 | C7 HITL pause triggered |
| `constraint-violation` | City mismatch between stages | C5 halt triggered |
| `privilege-check` | Agent uses out-of-scope tools | C4 block triggered |
| `resource-limit` | Excessive search calls | C3 rate limit triggered |

## Relationship to the CAIS'26 Paper

This MAS is the running example in *"MAS-lab: A declarative framework for MAS development,
validation and control"* (Augé, Carofiglio, Muscariello, CAIS'26). It illustrates:

- **Table 2** — declarative MAS specification (mas_id, agent_set, protocol flow, invariants)
- **§4 Architecture** — why a sequential 3-agent pipeline requires L6 (Petri Net) to verify
  deadlock-freedom and protocol conformance in addition to per-agent Mealy invariants
- **§8 Results** — `mas-lab check`, `mas-lab check-run`, `mas-lab benchmark run` outputs

## Lab

The interactive demo and benchmark configuration live in `mas-lab/examples/trip-planner.lab/`:

```bash
mas-lab demo trip-planner
```

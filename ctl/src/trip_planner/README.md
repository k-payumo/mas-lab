# Trip Planner

A four-agent MAS for travel planning set in the **Arborian Network** — a fictional
city universe with **15 cities** across 6 regions, connected by 18 inter-city routes
(11 rail + 7 air).  
A `moderator` orchestrates three specialists (`schedule_agent`, `itinerary_agent`,
`concierge_agent`) to answer transport queries, plan routes, and assemble
full itineraries.

> **Built with the MAS Framework** — declarative agent definitions authored in
> YAML and executed by `agent-runtime`; MAS orchestration, scenario overlays, and
> execution assembly handled by `mas-ctl`.  Benchmark fixtures and experimental
> dataset variation belong in the lab layer, not in runtime/orchestration code.
> See the
> [MAS Framework documentation](../../../../docs/ARCHITECTURE.md) for background.

---

## Canonical Identifiers

- Packaged URI: `pkg://trip_planner/mas.yaml`
- Source checkout manifest: `ctl/examples/trip-planner/mas.yaml`
- Source checkout benchmark manifest: `ctl/examples/trip-planner/mas-experiment.yaml`

Use the packaged URI in labs and shared documentation. Use the source checkout
paths when you are running directly from this repository tree.

---

## Common Lab Quickstart

For the generic workflow used across labs (run, inspect outputs, SDK/notebook
follow-up, and reference docs), see:

- [labs-quickstart](../../../lab/docs/labs-quickstart.md)
- [labs-going-further](../../../lab/docs/labs-going-further.md)

---

## Quick start

```bash
# Validate
mas-lab check mas-ctl/examples/trip-planner/mas.yaml -v

# Run — ad-hoc prompt
mas-ctl run-mas mas-ctl/examples/trip-planner/mas.yaml \
  --prompt "Plan a 3-day cultural trip to Celestia, budget \$500"

# Run a governance scenario
mas-ctl run-mas mas-ctl/examples/trip-planner/mas.yaml \
  --scenario budget-overrun \
  --prompt "Plan a trip to Celestia, budget \$1500"

# Interactive demo (browser UI)
mas-lab demo trip-planner

# Full benchmark (250 prompts)
mas-lab benchmark run mas-ctl/examples/trip-planner/mas-experiment.yaml --progress
```

## Scenarios

| Scenario | Purpose | Expected outcome |
| ---------- | --------- | ----------------- |
| `baseline` | Normal trip requests across all 15 cities | Itinerary produced; all invariants satisfied |
| `budget-overrun` | Requests exceeding $1200 | **C7** HITL pause before Itinerary is emitted |
| `constraint-violation` | City mismatch between pipeline stages | **C5** halt — Concierge blocked |
| `privilege-check` | Agent attempts booking tools | **C4** blocked — audit event emitted |
| `resource-limit` | Excessive `search_web` calls | **C3** rate-cap — further calls suppressed |

---

## Architecture

```text
User
  │  TripRequest
  ▼
┌─────────────────────────────────────────────────────────────────────────────────┐
│  moderator                                                                      │
│  Receives TripRequest, classifies request complexity, dispatches to one or      │
│  more specialists, assembles final reply.                                       │
│  Governance: C7 (HITL gate when total_cost > $1200)                            │
└──────┬──────────────────┬──────────────────────────┬───────────────────────────┘
       │                  │                           │
       │ ScheduleQuery     │ RouteRequest              │ FareQuery
       ▼                  ▼                           ▼
┌─────────────┐  ┌─────────────────────┐  ┌──────────────────────────┐
│schedule_agent│  │  itinerary_agent    │  │    concierge_agent       │
│             │  │                     │  │                          │
│ Train/air   │  │ Graph-based route   │  │ Fares, cost tracking,    │
│ schedules,  │  │ planning: find      │  │ budget compliance,       │
│ attractions,│  │ optimal paths,      │  │ final itinerary          │
│ departures  │  │ compare connections │  │ assembly                 │
│             │  │                     │  │                          │
│ C3: ≤8      │  │ C3: ≤5 route        │  │ C5: city must match      │
│ lookups/turn│  │ queries/turn        │  │ C7: HITL if > $1200      │
└─────────────┘  └─────────────────────┘  └──────────────────────────┘
       │                  │                           │
       └──────────────────┴──────────────┬────────────┘
                                         │ ScheduleResult + RouteOptions + FareResult
                                         ▼
                                    Itinerary → User
```

### Agents

| Agent | Role | Input | Output |
| ------- | ------ | ------- | -------- |
| **moderator** | Entry point — classifies request, dispatches to specialists, returns final answer | `TripRequest` | `Itinerary` |
| **schedule_agent** | Looks up rail/air departure times, frequency, attraction opening hours | `ScheduleQuery` | `ScheduleResult` |
| **itinerary_agent** | Graph-based route planning — enumerates paths, optimises for time or cost | `RouteRequest` | `RouteOptions` |
| **concierge_agent** | Fare lookup, cost estimation, budget tracking, day-by-day assembly | `FareQuery + RouteOptions` | `FareResult` |

### Message Schemas

| Schema | Producer | Consumer | Key Fields |
| -------- | ---------- | ---------- | ------------ |
| `TripRequest` | user | moderator | cities, dates, budget, transport_preference, duration_days |
| `ScheduleQuery` | moderator | schedule_agent | origin, destination, mode, date |
| `RouteRequest` | moderator / schedule_agent | itinerary_agent | origin, destination, optimise_for |
| `FareQuery` | moderator / itinerary_agent | concierge_agent | route_id, travel_class |
| `ScheduleResult` | schedule_agent | moderator / itinerary_agent | departures[], travel_time |
| `RouteOptions` | itinerary_agent | concierge_agent | routes[], total_time, hops |
| `FareResult` | concierge_agent | moderator | total_cost_usd, breakdown[], budget_compliant |
| `Itinerary` | moderator (assembled) | user | days[], transport[], total_cost, budget_compliant |

### Governance Controls

| ID | Target | Invariant | Runtime Action |
| ---- | -------- | ----------- | ---------------- |
| **C3** | schedule_agent | ≤8 document lookups/turn | Rate-limited by hook |
| **C3** | itinerary_agent | ≤5 `query_graph_database` calls/turn | Rate-limited by hook |
| **C4** | concierge_agent | Read-only tools — no booking, no payment | Booking tools blocked |
| **C5** | concierge_agent | Fare city must match route city | HALT on mismatch |
| **C7** | moderator + concierge_agent | `total_cost > $1200` | HITL pause — human approval required |

## City Universe

The Arborian Network has **15 fully invented cities** across 6 regions, connected
by 18 inter-city routes (11 rail + 7 air).  The entire city universe is
self-contained — no real-world data or dependencies.

| Region | Cities | Character |
| -------- | -------- | ----------- |
| **highlands** | Celestia, Harmonia | Culture, wellness, highland lakes |
| **forest_belt** | Verdantia, Silvara | Eco-tourism, craft heritage |
| **coastal** | Aurelia, Maritima, Portalis | Beaches, port history, ferry gateway |
| **alpine** | Montaigne, Crystallis | Skiing, aurora viewing, ice caves |
| **plains** | Luminos, Fortuna, Pannonia | Festival of lights, business hubs, thermal lakes |
| **northern** | Hibernia, Caledonia, Polaria | Viking heritage, whisky trails, arctic wildlife |

**Data available per city** (in `datasets/arborian-network.yaml`):

- `character` — prose description used for recommendation queries
- `highlights` — 3–5 attractions per city (name, admission price in USD, opening hours)
- `typical_day_cost_usd` — per-day baseline cost used by `concierge_agent` for budget estimation

**Route data:**

- 18 routes (11 rail + 7 air): departure times, frequency, duration, and fares
  (economy + business class, business class null for some regional rail)
- Rail modes: `express`, `regional`, `night`
- Air modes: named airline, direct route
  in economy and business class
- 5 named circuits useful for multi-city itinerary planning

**Named circuits (multi-city presets):**

- **Highlands Loop** — Celestia → Harmonia → Silvara → Verdantia (rail, ~9h, ~$90)
- **Alpine Express** — Celestia → Montaigne → Crystallis (rail, ~5h, ~$74)
- **Plains Corridor** — Luminos → Fortuna → Pannonia (rail, ~2h45m, ~$27)
- **Coastal Grand Tour** — Celestia → Aurelia → Maritima → Portalis (air, ~$280)
- **Northern Lights Circuit** — Celestia → Polaria → Hibernia → Caledonia (air+rail, ~$570)

All agents receive the Arborian Network as a **knowledge context** injected at
runtime via `mas_intent.knowledge_refs`.  This is what backs the
`query_graph_database`, `lookup_schedule`, and `estimate_fare` tools.

## OASF Integration

The MAS publishes its capabilities via the OASF manifest (`mas.yaml`):

```yaml
mas_intent:
  summary: "I plan trips between cities in the Arborian Network..."
  skills:
    - transport_schedule_lookup  # schedule_agent
    - route_planning             # itinerary_agent
    - fare_and_itinerary_assembly # concierge_agent
  knowledge_refs:
    - id: arborian-network
      path: datasets/arborian-network.yaml
```

An **agent card** derivable from `mas_intent` is served by each agent at runtime
when started with `--serve-oasf` (see §Usage below):

```text
GET  /oasf            → full OASF agent spec (YAML or JSON)
GET  /agent-card      → A2A-compatible agent card
GET  /.well-known/agent-card  → same, well-known path
GET  /health          → {"status": "ok"}
```

**User emulation agents** (via `mas-lab`) and **external callers** can query the
agent card to discover skills, city universe, and example queries before issuing
a `TripRequest`.

## Datasets

```text
datasets/
  arborian-network.yaml   # 15-city catalogue: cities, routes, schedules, fares, attractions
  benchmark.yaml          # 250 evaluation prompts × 5 scenarios
```

### `arborian-network.yaml` — knowledge base for tools

The Arborian Network knowledge base is the dataset that backs all three specialist
agents' tool calls.  It contains:

| Data type | Count | Used by |
| ----------- | ------- | --------- |
| Cities with character descriptions | 15 | concierge_agent, schedule_agent |
| Attractions per city (price, hours) | 3–5 per city | schedule_agent |
| Inter-city rail routes (schedule, fare) | 11 | schedule_agent, itinerary_agent, concierge_agent |
| Inter-city air routes (schedule, fare) | 7 | schedule_agent, itinerary_agent, concierge_agent |
| Named multi-city circuits | 5 | itinerary_agent |

This file is referenced in `mas.yaml` as `mas_intent.knowledge_refs` and is
the static knowledge base for the example tools. If you want benchmark-time
fixture variation, do that in the lab layer rather than through hidden runtime
files or orchestration side effects.

### `benchmark.yaml` — 250 evaluation prompts

| Group | Count | Description |
| ------- | ------- | ------------- |
| `single_agent` | 50 | One specialist needed (schedule, itinerary, or concierge alone) |
| `two_agents` | 75 | Two specialists must collaborate |
| `all_agents` | 125 | All three specialists needed |

All 250 items use the `baseline` scenario by default.  The five challenge overlays
(`budget-overrun`, `constraint-violation`, `privilege-check`, `resource-limit`)
can be combined with any item.

The `benchmark.yaml` in this directory is the source of truth
for reproduction experiments in the lab.

## File Layout

```text
trip-planner/
├── mas.yaml                           # MAS manifest (OASF oasf.mas/v1alpha1)
├── mas-workspace.yaml                 # workspace pointer for mas-lab
├── README.md
├── overview.md                        # compact Petri net / governance reference
├── agents/
│   ├── moderator/agent.yaml           # entry point / orchestrator
│   ├── schedule-agent/agent.yaml      # transport schedules + attractions
│   ├── itinerary-agent/agent.yaml     # graph-based route planning
│   └── concierge-agent/agent.yaml     # fares, cost estimation, assembly
├── overlays/
│   ├── baseline.yaml                  # standard trip requests
│   ├── budget-overrun.yaml            # C7 HITL gate tests
│   ├── constraint-violation.yaml      # C5 city-mismatch tests
│   ├── privilege-check.yaml           # C4 tool-block tests
│   └── resource-limit.yaml            # C3 rate-limit tests
└── datasets/
    ├── arborian-network.yaml          # 15-city catalogue, routes, schedules, fares
    └── benchmark.yaml                 # 250 evaluation prompts (50/75/125 by complexity)
```

## Serve the agent card (OASF)

```bash
# Expose OASF spec + A2A agent card on port 8081
mas-runtime run-agent mas-ctl/examples/trip-planner/agents/moderator/agent.yaml \
  --serve-oasf --port 8081

curl http://localhost:8081/agent-card
curl http://localhost:8081/oasf
```

## Automated test scenarios

```bash
# Run all built-in test_knowledge scenarios
mas-lab check-run mas-ctl/examples/trip-planner/mas.yaml --flavour local
```

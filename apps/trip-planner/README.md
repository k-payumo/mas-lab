# Trip Planner — App

The Trip Planner app demonstrates multi-agent collaboration using the MAS
framework.  It consists of a moderator agent and three specialist agents
(schedule, itinerary, concierge) coordinated via dynamic delegation.

## Quick links

- [labs-quickstart](../../lab/docs/labs-quickstart.md)
- [labs-going-further](../../lab/docs/labs-going-further.md)

## Usage

Run the trip planner interactively:

```bash
mas-runtime run apps/trip-planner/mas-workspace.yaml
```

## Structure

```
apps/trip-planner/
  flavours/          # LLM provider flavours (local, outshift, …)
  infra/             # Infrastructure config
  tools/             # Shared tool YAML definitions
  mas-workspace.yaml # Top-level workspace manifest
```

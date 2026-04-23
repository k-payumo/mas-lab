# Tutorial 2 — Slide Deck Advice

Recommended structure for an accompanying slide deck (~20 min presentation).

1. **Slide 1: "From one agent to many"** — Show the progression from Tutorial 1's single agent to a 4-agent system. The key question: *when* do you need multiple agents?
2. **Slide 2: Delegation graph** — Clean diagram of moderator → 3 specialists. Highlight that edges are *declared*, not coded.
3. **Slide 3: MAS manifest vs. agent manifest** — Side-by-side comparison. Show the structural similarity (`apiVersion`, `kind`, `metadata`, `spec`). The MAS is an agent of agents.
4. **Slide 4: Workflow types** — `llm-routed` (moderator decides) vs. `sequential` (pipeline) vs. `parallel`. Show the LLM-routed workflow is *not* a DAG — it's a ReAct loop over delegation.
5. **Slide 5: Flavour decoupling** — Same mas.yaml, plugged into local/mock/cloud flavours. Draw the analogy to Kubernetes: manifest (desired state) + runtime (actual execution).
6. **Slide 6: Live demo** — Run `mas-lab demo trip-planner`, show the web UI with delegation arrows and agent messages. Screenshot or screen recording.
7. **Slide 7: Event stream** — 4-5 lines of events.jsonl showing delegation lifecycle. This is the bridge to Tutorial 3.
8. **Slide 8: Teaser** — "Observability tells you *what happened*. But can you see *why* the moderator chose schedule_agent first? That's Tutorial 3."

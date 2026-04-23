# Tutorial 1 — Slide Deck Advice

Recommended structure for an accompanying slide deck (~20 min presentation).

1. **Slide 1-2: Motivation** — "Why declarative agents?" Show the manifest as the single source of truth vs. imperative agent code in other frameworks (LangChain, CrewAI).
2. **Slide 3: Minimal manifest** — The 3-field spec. Highlight what defaults buy you (ReAct, gpt-4o, sliding-window context).
3. **Slide 4: Tool declaration pattern** — The `kind: Tool` YAML with `impl` pointing to Python. Show the separation of concerns: spec (for the LLM) vs. impl (for the runtime).
4. **Slide 5: Live demo** — The ReAct loop in action (think → act → observe → answer). Screenshot or GIF of the interactive session.
5. **Slide 6: Progressive enrichment** — Diagram showing the agent gaining capabilities as you add tools → skills → memory. Each addition is one YAML change.
6. **Slide 7: Agentic memory** — The "Apple" example: Run 1 corrects the ambiguity, Run 2 resolves it from memory in a single turn. Contrast with RAG (always retrieves) and hardcoded memory (always stores).
7. **Slide 8: CLI vs API** — Same manifest, same agent, two modes. `--serve-oasf` turns any agent into a service.
8. **Slide 9: Teaser** — "But what happens when you need *multiple* agents working together?"

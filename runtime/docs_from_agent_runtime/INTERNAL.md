# Agent Runtime Documentation — Internal Reference

## Docs Remaining in mas-framework (Internal Only)

These documents are internal to MAS Framework development and research. They are NOT exported to outshift-open.

### Architecture & Design Decisions

| File | Lines | Purpose | Audience |
|------|-------|---------|----------|
| [architectural-decisions.md](architectural-decisions.md) | 534 | ADR hub — why we made design choices, tradeoffs | Framework contributors, architects |
| [architectural_decisions/ADR-002-semantic-hooks.md](architectural_decisions/ADR-002-semantic-hooks.md) | 73 | Semantic hook architecture proposal | Framework contributors |

### Implementation Reference (Internal)

| File | Lines | Purpose | Audience |
|------|-------|---------|----------|
| [context-segmentation.md](context-segmentation.md) | 1,035 | **Deep implementation spec** — context layering, workspace assembly, retrieval strategies, overflow handling, compaction | Framework implementers |
| [dev/memory-context-reference.md](dev/memory-context-reference.md) | 496 | **Architecture reference** — memory layer decomposition (L1-L3), persistence backends, workspace abstraction | Framework contributors |
| [dev/contracts/](dev/contracts/) | 16 files | **Internal contract deep-dives** — execution control, observability, governance, messaging, OpenClaw preset requirements | Framework contributors |

### Theoretical Foundation

| File | Lines | Purpose | Audience |
|------|-------|---------|----------|
| [theoretical-contribution.md](theoretical-contribution.md) | 463 | Research contribution — HAL analogy, governance as contracts, framework-agnostic design | Paper reviewers, researchers |

---

## Docs Migrated to outshift-open (User-Facing)

The following were moved to outshift-open/mas-lab/runtime/docs/ for public consumption:

- `index.md` — Documentation hub
- `tutorials/` (7 files) — Learning path: hello-agent → tools → memory → patterns → flavours → custom-plugin
- `plugin-and-tool-authoring.md` — Plugin authoring guide
- `design-patterns.md` — CoT, ReAct, Reflection patterns with examples
- `plugin-flavours.md` — Dev vs prod configuration
- `plugin-hooks.md` — Hook reference (35 hooks)
- `architecture-instrumentation.md` — LangChain/LangGraph/AutoGen integration
- `contracts-reference.md` — Contract taxonomy
- `hook-architecture.md` — Hook execution model
- `naming-standards.md` — Naming conventions
- `instrumentation/` — Integration middleware patterns

---

## Why This Split?

**Internal docs (stay in mas-framework)**:

- Historical decision context
- Implementation details not needed by users
- Research & theoretical foundations
- Deep architecture requiring framework contributor knowledge
- Project-internal references

**User docs (moved to outshift-open)**:

- Getting started guides
- API reference & contracts
- Integration patterns
- Tutorials & examples
- Best practices & standards

This split keeps mas-framework lean for contributors while providing comprehensive public documentation in outshift-open.

---

## For Framework Contributors

If you need to understand:

- **Why a design decision was made** → See `architectural-decisions.md`
- **How context assembly works internally** → See `context-segmentation.md` + `dev/memory-context-reference.md`
- **How contracts fit together** → See `dev/contracts/` (15 deep-dive files)
- **Theoretical foundations** → See `theoretical-contribution.md`

These documents are intentionally NOT public to avoid overwhelming users with implementation complexity.

---

**Last updated**: 2026-04-23  
**Maintained by**: MAS Framework team

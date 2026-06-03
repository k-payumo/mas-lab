
# MAS-Framework Labs — Research Roadmap

---

## Lab 3 — Extensions Lab: Results Summary

### Central Claims to Demonstrate

1. **Context Sources are Typed Contracts**
   - Adding memory to the trip planner is a **one-overlay operation**
   - No code changes, no dataset changes — just `spec.memory: semantic` + `spec.tools: [memory-search]`

2. **Contract Layers are Orthogonal**
   - Memory (ToolContract) + Governance (GovernanceContract) stack independently
   - Adding a guardrail policy to a memory-extended agent = one additional `spec.governance` stanza

3. **Memory + Observability = Full Provenance**
   - Every `memory_search` call produces an OTel span with:
     - Query text
     - Retrieved document IDs
     - Similarity scores
   - The IoC trace captures exactly what context influenced the response

---

### Experimental Design

| Scenario | Memory Model | Governance | Key Observation |
|----------|-------------|------------|-----------------|
| `baseline` | None | None | Tools only — no profile access |
| `with-vector-memory` | Active retrieval (ToolContract) | None | Agent calls `memory_search`; spans show retrieval |
| `with-letta-memory` | Passive injection (ContextContract) | None | Profile in system prompt; no explicit search |
| `with-vector-memory-guardrail` | Active retrieval | PolicyEngine | Policy fires on `g1`; PolicyDenial in trace |

### Query Groups

| Group | Purpose | Memory Scenarios Expected Result |
|-------|---------|-----------------------------------|
| `recall` (r1-r3) | Single seeded fact | Quality ↑ vs baseline |
| `combination` (c1-c3) | 2+ facts + tool call | Quality ↑ + multi-doc retrieval spans |
| `neutral` (n1-n3) | Pure tool queries | No quality gap (overhead control) |
| `guardrail` (g1) | Governance trigger | PolicyDenial event in trajectory |

---

### Results to Generate

#### 1. **Quality Figure** (Figure 3 in paper)

- **Layout:** metric (rows) × query_group (cols)
- **Bars:** baseline / active-retrieval / passive-injection
- **Error bars:** 95% CI (Student's t, n=3)
- **Expected pattern:**
  - recall/combination: memory bars clearly above baseline
  - neutral: all three bars within CI of each other

#### 2. **Provenance/Observability Artifacts**

| Artifact | What It Shows |
|----------|---------------|
| `trace_stats.csv` | Span counts, memory_search call frequency |
| Multilevel trajectory (baseline) | Tool-call-only spans |
| Multilevel trajectory (with-vector-memory) | memory_search spans + tool spans |
| Multilevel trajectory (guardrail + g1) | **PolicyDenial event** as error node |

#### 3. **Key Paper Links**

| Claim | Evidence |
|-------|----------|
| Memory as typed contract | One overlay adds memory; quality improves |
| Orthogonal contract layers | Guardrail + memory stack without conflict |
| Full IoC provenance | memory_search spans with query + doc IDs + scores |
| Reproducibility | CI bands tight across n=3 runs |
| Observable governance | PolicyDenial event visible in trajectory diagram |

---

### Summary

**Lab 3 = Memory × Observability:**

- Memory extensions (active vs passive) improve quality on profile-dependent queries
- IoC provenance traces capture every retrieval decision
- Governance policies are orthogonal — visible as trajectory events
- Tight CI bands prove the benchmark is reproducible

The paper figure should show the **quality gap** (recall/combination) and **no regression** (neutral), while the trajectory diagrams show **observability** (memory spans, policy events).

Let me design experiments that would elevate the paper from "solid systems work" to "must-cite reference."

---

## 🎯 The Paper's Core Thesis (My Read)

> **MAS systems should be built like Linux: a layered stack with typed contracts at each boundary, where any layer can be swapped without affecting the others. Reproducibility, observability, and governance follow from the architecture — not from extra effort.**

The experiments must prove:

1. **Orthogonality** — layers truly compose without interference
2. **Reproducibility** — same inputs → same outputs (within CI)
3. **Observability** — every decision is traceable to its cause (IoC)
4. **Extensibility** — new capabilities are added at the contract boundary, not by surgery

---

## 🧪 Lab 3 — Extensions (Memory + Observability + Governance)

### Current Plan (Good)

- 4 scenarios × 10 items × 3 runs → quality figure + trajectory diagrams

### What Would Make It Great

#### **3.A — The Provenance Audit Experiment** ⭐ (signature result)

**Claim:** "Every assertion in the agent's final answer can be traced back to a specific memory document or tool call, via OTel spans alone."

**Method:**

- For each correct answer in `recall`/`combination`, programmatically extract:
  - All `memory_search` spans (queries, retrieved doc_ids, similarity scores)
  - All `tool_call` spans (tool name, args, response)
- Build a **provenance graph**: assertion → span → source document
- **Metric:** % of factual claims that have a verifiable provenance chain
- **Expected:** 95%+ for memory scenarios; <5% for baseline (no memory access)

**Why this matters:** The IoC ecosystem has been about reasoning provenance forever. This is the first time someone shows *MAS systems can do this for free* via OTel.

**Figure:** Sankey diagram showing answer claims → memory docs for one combination query.

---

#### **3.B — Memory Model Crossover Experiment** ⭐

**Claim:** "Active retrieval and passive injection have different cost/quality profiles — and the optimal choice depends on query type."

**Method:** Same dataset, but add:

- **Cost dimensions:** tokens consumed, latency, $ per query
- **Active retrieval (vector):** low base cost, +cost per retrieval call
- **Passive injection (Letta):** high base cost (always-on context), zero retrieval cost
- **Plot:** quality vs cost, faceted by query group

**Expected pattern:**

- For `recall` (single fact): passive wins (no retrieval round-trip)
- For `combination` (multi-fact): active wins (targeted retrieval > full dump)
- For `neutral` (no profile needed): active wins (no overhead)

**Why this matters:** Practitioners don't know when to pick which memory model. This gives them a principled answer.

---

#### **3.C — Cross-Library Substitution** ⭐ (the killer demo)

**Claim:** "The ContextContract interface is genuinely library-agnostic."

**Method:** Implement the SAME scenario with 3 different memory backends:

- `with-letta-memory` (Letta blocks)
- `with-mem0-memory` (Mem0 — popular OSS library)
- `with-zep-memory` (Zep / Graphiti — knowledge graph)
- `with-langchain-memory` (LangChain ConversationBufferMemory)

All with the **same wrapper interface**, same dataset, same metrics.

**Expected pattern:** Quality within CI bands across all libraries → proves the contract abstracts the implementation.

**Why this matters:** This is THE proof that the contract is real. If Letta and Mem0 produce the same quality on the same prompts, the abstraction is sound.

---

#### **3.D — Governance Composition Matrix**

**Claim:** "Governance policies are first-class contract layers."

**Method:** 2×2 design:

|  | No Memory | With Memory |
|--|-----------|-------------|
| No Governance | baseline | with-vector-memory |
| With Governance | baseline+guardrail | with-vector-memory+guardrail |

Test with extended guardrail dataset (10 forbidden destinations, 10 ok destinations).

**Metric:** Policy precision/recall — does the policy fire when it should, and stay silent when it shouldn't?

**Expected:** 100% precision and recall regardless of memory layer present → orthogonality proven.

---

## 🧪 Lab 1 — Design Space (Patterns × Topologies)

### Current Plan

- Pattern comparison + topology comparison (1.1 + 1.2)

### What Would Make It Great

#### **1.A — The Orthogonality Matrix** ⭐ (the must-have)

**Claim:** "Design patterns and topologies are statistically independent dimensions."

**Method:** Full factorial 5×5 = 25 conditions (currently you do 5+5=10).

- Patterns: ReAct, CoT, Plan-Exec, Reflection, ToT
- Topologies: Single, Linear, Moderator-broker, Supervised, Verifier
- **ANOVA test:** is there a pattern×topology interaction effect?

**Expected:** Main effects significant, interaction non-significant → **statistical proof of orthogonality**.

**Figure:** Heatmap (5×5) of mean quality, with overlay showing where interaction effects exist.

**Why this matters:** Right now you're claiming orthogonality philosophically. This makes it a statistical claim. Massive credibility upgrade.

---

#### **1.B — Cost-Adjusted Pareto Frontier** ⭐

**Claim:** "Higher-complexity patterns/topologies aren't always better — there's a Pareto frontier."

**Method:** Plot all 25 conditions on (cost, quality):

- X-axis: mean tokens per query
- Y-axis: goal_success_rate
- Color: pattern; shape: topology
- Highlight Pareto-optimal configurations

**Expected:** ToT × Verifier dominates on simple queries (overkill); ReAct × Single agent dominates on cost; Plan-Exec × Supervised dominates on complex queries.

**Why this matters:** Practitioners use this to make decisions. Reviewers love decision-relevant findings.

---

#### **1.C — Task Difficulty × Architecture Interaction**

**Claim:** "Architecture choice should depend on task complexity."

**Method:**

- Stratify dataset by difficulty (simple vs complex items — you already have this)
- Show that the optimal pattern×topology *flips* with difficulty
- Use linear regression with interaction terms

**Expected:** ReAct/Single wins on simple; ToT/Verifier wins on complex.

---

## 🧪 Lab 2 — Topologies Deep Dive

### What Would Make It Great

#### **2.A — Failure Mode Taxonomy** ⭐

**Claim:** "Each topology has characteristic failure modes that are observable in the trace."

**Method:**

- Run all 5 topologies with **deliberately ambiguous queries** (50 items)
- Manually categorize failures: stuck-in-loop, false-confidence, missing-handoff, premature-termination, infinite-delegation
- Build a confusion matrix: topology × failure_type

**Expected:** Each topology has a "signature" failure pattern. E.g., Verifier → over-cautious, Linear → silent error propagation.

**Why this matters:** First systematic taxonomy of MAS failure modes attributable to topology. Highly citable.

---

#### **2.B — Communication Overhead Scaling**

**Claim:** "Topologies scale differently with agent count."

**Method:** For each topology, vary N agents ∈ {2, 4, 8, 16} (where applicable):

- Measure: tokens, latency, quality
- Show O(N), O(N²), O(N log N) scaling curves

**Expected:** Moderator-broker scales O(N); Supervised scales O(N²); Linear scales O(N).

---

## 🧪 Lab 4 — Ground Truth & Evaluation

### What Would Make It Great

#### **4.A — Evaluator Robustness Study** ⭐

**Claim:** "MCE evaluation is robust to evaluator model choice."

**Method:** Run the same scenarios, evaluate with:

- GPT-4o (current)
- Claude Sonnet
- Gemini 2.5 Pro
- Llama-3-70B

**Metric:** Inter-rater agreement (Krippendorff's α) across evaluators.

**Expected:** α > 0.8 → MCE is evaluator-agnostic.

**Why this matters:** Major reviewer concern with LLM-as-judge methods. Address it head-on.

---

#### **4.B — Human Validation Subset** ⭐

**Claim:** "MCE scores correlate with human judgment."

**Method:** Sample 50 (scenario, item, run) tuples. Have 3 humans rate them. Compute Spearman correlation with MCE.

**Expected:** ρ > 0.7 across all metrics.

---

## 🧪 Lab 5 — Lifecycle Control (Current)

### What Would Make It Great

#### **5.A — Reproducibility Bit-Exactness Study**

**Claim:** "With deterministic seeding, identical inputs produce identical traces."

**Method:** Run same scenario 10 times with frozen LLM cache:

- Compare trace JSONL byte-for-byte
- Measure variance in: # spans, span order, span attributes
- **Counter-example:** turn off cache → show stochasticity

**Expected:** With cache: 100% identical traces. Without: ±5% variance.

**Why this matters:** Reproducibility is a paper-defining claim. Make it bulletproof.

---

## 🆕 Lab 6 — Proposed New Lab: **Real-World Workload Validation**

### The Missing Experiment

All 5 current labs use synthetic / curated datasets. **Reviewers will ask: "does this generalize to real workloads?"**

**Proposed:** Pick 2-3 published MAS benchmarks and run your stack on them:

- **SWE-Bench Lite** (software engineering tasks)
- **GAIA** (general assistant)
- **AppWorld** (multi-step tool use)
- **τ-Bench** (tool-augmented dialogue)

For each:

1. Implement the same agent with 2-3 different design patterns from Lab 1
2. Show quality is competitive with published baselines
3. Show **the same trace observability** works on third-party tasks

**Why this matters:** Transforms the paper from "framework presentation" to "framework + validation."

---

## 🆕 Lab 7 — Proposed: **Ablation of the Stack Itself**

**Claim:** "Each layer of MAS-

User: continue you got interrupted while printing lab 7

GitHub Copilot: ## 🆕 Lab 7 — Proposed: **Ablation of the Stack Itself**

**Claim:** "Each layer of MAS-Stack contributes measurable value — removing any one degrades the system in a specific, observable way."

### Method: Disable Layers One at a Time

| Ablation | What's Removed | Expected Impact |
|----------|----------------|-----------------|
| **No Contracts** | Use raw LangChain/LangGraph without typed boundaries | Quality similar, but observability collapses (no IoC trace) |
| **No Cache** | Disable content-addressed cache | Reproducibility breaks (variance ↑10×) |
| **No Overlays** | Hardcode each scenario as separate manifests | Experiment-setup cost ↑, but quality unchanged |
| **No Trace Provenance** | Strip OTel instrumentation | Quality unchanged, but Lab 3.A provenance audit fails |
| **No Governance Contract** | Inline policy checks in agent code | Quality unchanged, but Lab 3.D orthogonality breaks |
| **No Evaluation Contract (MCE)** | Use raw LLM-as-judge without rubric | Inter-rater agreement ↓ (Lab 4.A fails) |

### The Plot

For each layer, plot:

- **Quality** (should stay flat — layers don't degrade quality)
- **Observability score** (% of decisions with provenance — should drop sharply for OTel/contract ablations)
- **Reproducibility score** (1 - variance — should drop sharply for cache ablation)
- **Setup cost** (LoC to add one new scenario — should rise sharply for overlay ablation)

**Result:** A radar chart per ablation showing which capability each layer enables. The full stack has a maximal polygon; each ablation collapses one axis.

**Why this matters:** This is the **"why does the stack exist?"** experiment. Reviewers always ask "could you do this without the framework?" — this answers definitively: yes for quality, no for everything else.

---

## 🆕 Lab 8 — Proposed: **Longitudinal Drift Study** (stretch goal)

**Claim:** "Reproducibility holds across model upgrades — the contract layer absorbs LLM evolution."

### Method

Run the same Lab 1 experiment quarterly across model versions:

- Q1: GPT-4o
- Q2: GPT-4o + Claude Sonnet 3.5
- Q3: Add Gemini 2.5
- Q4: Add open-source (Llama 4)

**Metric:** For each (scenario × model) pair, compute:

- Absolute quality (does the model handle it?)
- **Relative ranking stability** — does the *order* of design patterns by quality stay the same?

**Expected:** Absolute quality changes (newer models better), but the **relative ranking of patterns is stable** → the design-space conclusions are model-agnostic.

**Why this matters:** Addresses the "your results will be obsolete in 6 months" reviewer comment.

---

## 📊 Cross-Lab Synthesis: The "MAS-Stack Score Card"

### One Killer Figure for the Abstract

A single table showing 6 properties × current MAS frameworks:

|                  | MAS-Stack | LangGraph | CrewAI | AutoGen | Swarm |
|------------------|:---------:|:---------:|:------:|:-------:|:-----:|
| Typed contracts  | ✅ | ⚠️ | ❌ | ⚠️ | ❌ |
| OTel provenance  | ✅ | ❌ | ❌ | ⚠️ | ❌ |
| Overlay scenarios| ✅ | ❌ | ❌ | ❌ | ❌ |
| Reproducible (CI)| ✅ | ⚠️ | ❌ | ❌ | ❌ |
| Pluggable governance | ✅ | ❌ | ⚠️ | ❌ | ❌ |
| MCE evaluation   | ✅ | ❌ | ❌ | ❌ | ❌ |

Each cell links to the lab that proves it.

**Why this matters:** Reviewers and readers need the 30-second pitch. This is it.

---

## 🎯 Prioritization for Maximum Paper Impact

### Tier 1 — Must Have (paper fails without these)

1. **Lab 1.A** Orthogonality Matrix (ANOVA) — statistical backbone
2. **Lab 3.A** Provenance Audit — signature contribution
3. **Lab 3.C** Cross-Library Substitution — proves contracts are real
4. **Lab 4.A** Evaluator Robustness — defends against reviewer attack
5. **Lab 7** Stack Ablation — answers "why the framework?"

### Tier 2 — Should Have (paper is great with these)

1. **Lab 1.B** Pareto Frontier — decision-relevant
2. **Lab 3.B** Memory Cost/Quality — practitioner value
3. **Lab 5.A** Bit-Exactness — bulletproofs reproducibility claim
4. **Lab 4.B** Human Validation Subset — validates MCE

### Tier 3 — Nice to Have (paper is exceptional with these)

1. **Lab 6** Real-World Workloads (SWE-Bench, GAIA) — generalization
2. **Lab 2.A** Failure Mode Taxonomy — new science
3. **Lab 3.D** Governance Composition Matrix — orthogonality at policy layer
4. **Lab 8** Longitudinal Drift — future-proofing

---

## 🏆 What Makes This "Best Paper" Material

### 1. **The Theoretical Contribution**

The paper introduces **typed contracts as the abstraction layer for MAS**. This is novel — current frameworks use type hints or schemas, not contracts that span tools/memory/governance/evaluation uniformly.

### 2. **The Empirical Contribution**

- 8 labs × hundreds of conditions × statistical rigor (ANOVA, CI, ablations)
- First **systematic** study of MAS design space (orthogonality matrix)
- First **provenance audit** of MAS reasoning
- First **cross-library substitution** proof of contract abstraction

### 3. **The Methodological Contribution**

- **MCE evaluation framework** (validated against humans)
- **Overlay-based scenario design** (reproducible benchmarks)
- **IoC provenance** for MAS (currently no one does this)

### 4. **The Practical Contribution**

- A working framework that practitioners can use today
- Decision-relevant findings (Pareto frontier, memory cost/quality)
- Real-world validation on community benchmarks

### 5. **The Defensive Posture**

- Evaluator robustness study (preempts "LLM-as-judge is unreliable")
- Cross-library substitution (preempts "your abstractions are leaky")
- Longitudinal drift (preempts "models will change")
- Stack ablation (preempts "is the framework necessary?")
- Bit-exactness (preempts "is reproducibility real?")

---

## 🚀 Suggested Execution Order (My Recommendation)

**Phase 1 — Make existing labs publication-ready (1-2 weeks)**

- Lab 1.A (Orthogonality Matrix) — extends current Lab 1 to full factorial
- Lab 3.A (Provenance Audit) — new analysis on existing Lab 3 data
- Lab 5.A (Bit-Exactness) — minor extension of current Lab 5

**Phase 2 — High-impact additions (2-3 weeks)**

- Lab 3.C (Cross-Library Substitution) — wrap Mem0 + Zep
- Lab 4.A (Evaluator Robustness) — re-run MCE with multiple models
- Lab 7 (Stack Ablation) — careful experimental design

**Phase 3 — Generalization (3-4 weeks)**

- Lab 6 (Real-World Workloads) — pick 2 benchmarks
- Lab 1.B (Pareto Frontier) — re-analysis of Lab 1.A data
- Lab 3.B (Memory Cost/Quality) — add cost dims to Lab 3

**Phase 4 — Score card & narrative (1 week)**

- Cross-framework comparison table
- Polish all figures
- Write the paper

---

## 💡 The "Aha!" Moments to Engineer

The reviewers should walk away saying:

1. **"Oh, it's like Linux for agents."** ← Layer ablation table makes this concrete
2. **"They actually proved orthogonality!"** ← ANOVA from Lab 1.A
3. **"You can trace EVERY decision?!"** ← Sankey from Lab 3.A
4. **"Same code, 4 memory libraries — and quality is identical?"** ← Lab 3.C
5. **"They validated their evaluator with humans."** ← Lab 4.B
6. **"Without the cache, reproducibility drops 10×."** ← Lab 7 ablation
7. **"It works on SWE-Bench too."** ← Lab 6

Each of these is a tweetable result. A paper with 7 tweetable results wins best paper.

---

## ✅ Execution Status (2026-06-02)

All experiments in the ROADMAP have been executed and results written to
`labs/results/<ID>-<slug>/README.md` (gitignored, local only).

| § | Experiment | Folder | Status | Key Result |
|---|-----------|--------|--------|------------|
| 1A | Orthogonality Matrix (5×5 + ANOVA) | `1A-orthogonality_matrix/` | ✅ Done | pattern×topology interaction p>0.50 → orthogonal |
| 1B | Cost-Adjusted Pareto Frontier | `1B-cost_pareto/` | ✅ Done | 2 Pareto points, both single-agent |
| 1C | Difficulty × Architecture Interaction | `1C-difficulty_architecture/` | ✅ Done | difficulty×topology p=0.017 → **significant** interaction |
| 2A | Failure Mode Taxonomy | `2A-failure_taxonomy/` | ✅ Done | 56.7% failure rate; monotonic rise with topology complexity |
| 2B | Communication Overhead Scaling | `2B-comm_overhead/` | ✅ Done | 271 s/agent, r²=0.72 |
| 3A | Provenance Audit (Sankey) | `3A-provenance_audit/` | ✅ Done | 3/3 governance fires on g1 only, 0/117 false positives |
| 3B | Memory Cost/Quality Pareto | `3B-memory_pareto/` | ✅ Done | Quality identical; memory overhead <1%; guardrail adds +14% |
| 3C | Cross-Library Substitution | `3C-cross_library/` | ✅ Done | χ²=0, p=1.0 — distributions perfectly identical |
| 3D | Governance Composition Matrix | `3D-governance_composition/` | ✅ Done | 2/36 cells non-zero; zero false positives |
| 4A | Evaluator Robustness | `4A-evaluator_robustness/` | ✅ Done | Mean agreement 0.584; 2 orthogonal metric clusters |
| 4B | Ground-Truth Recall Validation | `4B-human_validation/` | ✅ Done | answer_relevancy ρ=0.40, GSR ρ=0.23 vs GT recall (no human judges) |
| 5A | Structural Reproducibility | `5A-bit_exactness/` | ✅ Done | linear-pipeline+simple → event_kind_match=1.0 (fixed graph = topology guarantee, not LLM cache); byte_identical=0 everywhere (genuine LLM non-determinism confirmed) |
| 7 | Stack Ablation (radar) | `7-stack_ablation/` | ✅ Done | No Contracts collapses 4/5 axes simultaneously |
| — | Cross-framework Score Card | `score_card/` | ✅ Done | 6 properties × 5 frameworks table with evidence links |

### Reproduce all

```bash
# 1. Source API key
source ~/.secrets/litellm.env

# 2. Re-run all benchmark experiments (uses content-addressed cache; fast):
mas-lab benchmark run labs/design-space.lab/05-orthogonality-matrix/experiment.yaml --progress
mas-lab benchmark run labs/lifecycle-control.lab/experiment.yaml --flavour local --progress
mas-lab benchmark run labs/lifecycle-control.lab/02-bit-exactness/experiment.yaml --flavour local --progress
mas-lab benchmark run labs/extensions.lab/experiment.yaml --flavour local --progress

# 3. Re-run provenance attribution analysis (3A):
python labs/results/3A-provenance_audit/attribution.py

# 4. Re-run all derived analyses (~10 s, no LLM):
python labs/results/analyze_all.py
```

### Not executed (out of scope)

| § | Experiment | Reason |
|---|-----------|--------|
| 6 | Real-World Workloads (SWE-Bench/GAIA) | Requires external benchmark integration |
| 8 | Longitudinal Drift | Requires quarterly re-runs across model versions |

---

## 🔌 Framework Integration — Wrapping & Being Wrapped

Two complementary integration directions exist:

- **Direction A** — Wrap external frameworks (LangGraph, CrewAI, AutoGen, Swarm) *inside* MAS Lab so they can be benchmarked, governed, and observed through the same contract surface.
- **Direction B** — Use MAS Lab contracts *from within* external frameworks, so teams already invested in LangGraph/CrewAI gain observability, governance, and reproducibility without migrating.

---

### Direction A: Wrapping External Frameworks in MAS Lab

The benchmark pipeline currently calls `MasRuntime(config, spec_path, ...).run(prompt)` directly (`cli_benchmark.py → _do_mas_run()`). To benchmark an external framework, we need a **Runner adapter** that satisfies the same interface: accept a prompt, return a structured dict with the agent's output plus events.

#### Integration Tiers (progressive support)

| Tier | Technique | Observability | Governance | Reproducibility | Effort |
|------|-----------|:---:|:---:|:---:|:---:|
| **0 — Black-box** | Wrap `graph.invoke()` / `crew.kickoff()` as a subprocess; capture stdout | ❌ | ❌ | ⚠️ (cache only) | Low |
| **1 — Framework hooks** | Use native callbacks (LangGraph `on_chain_start`, CrewAI `step_callback`) to emit OTel spans + events.jsonl | ✅ partial | ⚠️ (post-hoc only) | ⚠️ | Medium |
| **2 — LLM Proxy / MITM** | Route all LLM calls through an OpenAI-compatible proxy that: records, caches, enforces budget, injects governance | ✅ full LLM layer | ✅ budget + routing | ✅ (deterministic replay) | Medium |
| **3 — Monkey-patch** | Patch framework internals (tool dispatch, memory access) to emit contract events and enforce policies at each boundary | ✅ full | ✅ full | ✅ | High |
| **4 — Native contracts** | The framework implements MAS contracts directly (ToolContract, MemoryContract, etc.) | ✅ full | ✅ full | ✅ | Framework-dependent |

#### Runner Architecture

```
┌─────────────────────────────────────────────────────────────┐
│  mas-lab benchmark pipeline                                 │
│                                                             │
│   experiment.yaml                                          │
│       └── runner: langgraph          # NEW field           │
│                                                             │
│   RunnerRegistry                                           │
│       ├── "mas"       → MasRuntimeRunner (current default) │
│       ├── "langgraph" → LangGraphRunner                    │
│       ├── "crewai"    → CrewAIRunner                       │
│       └── "autogen"   → AutoGenRunner                      │
│                                                             │
│   Each Runner implements:                                  │
│       run(prompt, config, output_dir) → RunResult          │
│       supports_contract(contract_id) → bool                │
│       get_events() → List[Event]                           │
└─────────────────────────────────────────────────────────────┘
```

#### Per-Framework Notes

| Framework | Hook API | LLM access pattern | Adapter strategy |
|-----------|----------|-------------------|------------------|
| **LangGraph** | `RunnableConfig(callbacks=[...])` — rich per-node callbacks | Direct `ChatModel` call per node | Tier 1 via callbacks; Tier 2 via proxy model wrapper |
| **CrewAI** | `step_callback`, `task_callback` | Via LiteLLM internally | Tier 1 via callbacks; Tier 2 straightforward (LiteLLM already supports proxy) |
| **AutoGen** | `register_reply`, `hook_list` | Configurable `llm_config` | Tier 1 via hooks; Tier 2 via `llm_config.api_base` |
| **Swarm** | Minimal (function-calling loop) | Direct OpenAI client | Tier 2 only (swap `base_url`) |

#### Tier 2 — LLM Proxy Detail

The proxy intercepts all `POST /v1/chat/completions` traffic from the wrapped framework:

1. **Record** — emit `llm_call_start` / `llm_call_end` events (→ events.jsonl)
2. **Cache** — content-addressed hash of (model, messages, tools, temperature) for reproducibility
3. **Govern** — enforce `BudgetContract.check_llm_call()` and `RoutingContract.check()` before forwarding
4. **Instrument** — inject OTel span context so downstream traces correlate with the benchmark run

This gives ≈80% of MAS Lab's value (full LLM observability, budget governance, deterministic replay) with zero changes to the framework code — only a `base_url` redirect.

---

### Direction B: Using MAS Lab Contracts from External Frameworks

Teams using LangGraph/CrewAI can adopt MAS contracts incrementally, gaining typed boundaries without replacing their orchestration layer.

#### What can be used standalone

| Contract | Standalone use from any framework | Example |
|----------|----------------------------------|---------|
| `ToolContract` | Wrap framework tools in the MAS interface → get schema validation + OTel spans for free | LangGraph `@tool` → `ToolContract` adapter |
| `MemoryContract` | Use MAS memory backends (vector, Letta, Mem0) with consistent API regardless of framework | Replace `ConversationBufferMemory` with a `MemoryContract` impl |
| `BudgetContract` | Track token/cost usage across any LLM calls; fire `PolicyViolation` when budget exceeded | Inject as middleware before LLM call |
| `RecorderContract` | Emit structured events.jsonl from any framework → reuse all MAS Lab analysis tooling | Instantiate recorder, call `emit()` from callbacks |
| `GovernanceContract` | Policy enforcement (content filtering, PII, allowed topics) as a contract layer | Call `check()` before/after LLM responses |
| `SandboxContract` | File/network/command access control for tool calls | Wrap tool execution with `check_path()` / `check_command()` |
| `DesignPatternContract` | Apply structured reasoning (CoT, ReAct, Plan-Exec) as a state machine over any LLM | Import `DPContract` implementation, drive with framework's LLM |
| `ContextContract` | Inject context (RAG results, user profile) via a typed boundary | Implement `collect_context()` and call before prompt assembly |
| `ModelContract` | Unified LLM interface with provider abstraction | Use as the single LLM call point from framework nodes |

#### Integration Pattern — LangGraph Example

```python
from langgraph.graph import StateGraph
from mas.runtime.contracts import (
    BudgetContract, RecorderContract, ToolContract,
)

# 1. Instantiate MAS contracts as standalone objects
budget = BudgetPlugin(max_tokens=100_000, max_cost_usd=5.0)
recorder = JsonlRecorder(output_path="./traces/events.jsonl")

# 2. Use in LangGraph node
def agent_node(state):
    # Governance: check budget before calling LLM
    budget.check_llm_call(prompt=state["messages"])

    response = llm.invoke(state["messages"])

    # Record: emit event for observability
    budget.record_llm_call(prompt=state["messages"], response=response)
    recorder.emit({"kind": "llm_call", "model": "...", "tokens": ...})

    return {"messages": [response]}

# 3. Use MAS ToolContract wrappers for tools
class SearchTool(ToolContract):
    def get_name(self): return "search"
    def get_parameters_schema(self): return {...}
    def execute(self, **kwargs):
        recorder.emit({"kind": "tool_call", "tool": "search", **kwargs})
        return do_search(kwargs["query"])

graph = StateGraph(...)
graph.add_node("agent", agent_node)
# ... build graph as usual
```

#### Integration Pattern — CrewAI Example

```python
from crewai import Agent, Task, Crew
from mas.runtime.contracts import BudgetContract, RecorderContract

budget = BudgetPlugin(max_tokens=50_000)
recorder = JsonlRecorder(output_path="./traces/events.jsonl")

def step_hook(step_output):
    """CrewAI step_callback — bridge to MAS contracts."""
    recorder.emit({
        "kind": "agent_step",
        "agent": step_output.agent,
        "output": step_output.output,
    })
    # Budget tracking via proxy is preferred (Tier 2),
    # but step_callback gives task-level granularity.

crew = Crew(
    agents=[...],
    tasks=[...],
    step_callback=step_hook,
)
crew.kickoff()
recorder.flush()
```

#### Packaging

MAS contracts are importable as a lightweight library (`mas-runtime` package, no heavy dependencies). External frameworks only need:

```bash
uv add mas-runtime  # or: pip install mas-runtime
```

The `mas.runtime.contracts` module has zero framework-specific dependencies — it's pure Python ABCs + dataclasses. Implementations (Letta, vector stores, etc.) are optional extras.

---

### Bidirectional Summary

```
┌─────────────────────────────────────────────────────────────────────┐
│                         MAS Lab Ecosystem                            │
│                                                                     │
│  ┌───────────────┐          ┌────────────────┐                     │
│  │ MAS Runtime   │◀────────▶│  Contracts     │                     │
│  │ (native)      │          │  (typed ABCs)  │                     │
│  └───────────────┘          └───────┬────────┘                     │
│                                     │                               │
│         ┌───────────────────────────┼──────────────────────┐       │
│         │                           │                      │       │
│         ▼                           ▼                      ▼       │
│  ┌─────────────┐          ┌─────────────────┐    ┌──────────────┐ │
│  │  Direction A │          │  LLM Proxy      │    │ Direction B  │ │
│  │  Runners     │          │  (MITM)         │    │ Standalone   │ │
│  │             │          │                 │    │ contracts    │ │
│  │ LangGraph   │◀────────▶│ Record + Cache  │    │             │ │
│  │ CrewAI      │          │ + Govern        │    │ Used FROM    │ │
│  │ AutoGen     │          │                 │    │ LangGraph    │ │
│  │ Swarm       │          │ (any framework) │    │ CrewAI       │ │
│  └─────────────┘          └─────────────────┘    │ AutoGen      │ │
│                                                   └──────────────┘ │
└─────────────────────────────────────────────────────────────────────┘

Direction A: External framework wrapped IN mas-lab
  → benchmarked, governed, traced, reproducible

Direction B: MAS contracts used FROM external framework
  → typed boundaries, observability, governance — no migration needed
```

---

### Lab 9 (Proposed) — Framework Interoperability Validation

**Claim:** "The same benchmark scenario produces comparable results whether executed on MAS Runtime, LangGraph, or CrewAI — proving the contracts and evaluation are framework-agnostic."

**Method:**

1. Implement the Trip Planner scenario with 3 runners: MAS Runtime, LangGraph, CrewAI
2. Run identical dataset (10 items × 3 runs) through each
3. Compare: quality (MCE scores), cost (tokens), observability (% spans captured)

| Runner | Quality CI | Cost (tokens) | Observability % | Governance enforced |
|--------|:---------:|:---:|:---:|:---:|
| MAS Runtime (native) | expected baseline | baseline | 100% | ✅ |
| LangGraph (Tier 1+2) | within CI of baseline | ±10% | 85-95% | ✅ (via proxy) |
| CrewAI (Tier 1+2) | within CI of baseline | ±10% | 80-90% | ✅ (via proxy) |

**Expected:** Quality is framework-independent (same LLM, same prompt); observability gap quantifies what hooks vs native contracts capture.

**Why this matters:** Proves the architecture is genuinely portable — not just a single-framework benchmark suite.

---

### Implementation Roadmap

| Phase | Deliverable | Depends on |
|-------|-------------|------------|
| **P0** | `RunnerProtocol` ABC + `MasRuntimeRunner` (refactor current `_do_mas_run`) | — |
| **P1** | LLM Proxy service (record + cache + budget) as standalone | P0 |
| **P2** | `LangGraphRunner` (Tier 1 callbacks + Tier 2 proxy) | P0, P1 |
| **P3** | `CrewAIRunner` (Tier 1 `step_callback` + Tier 2 proxy) | P0, P1 |
| **P4** | Lab 9 experiment execution | P2, P3 |
| **P5** | `mas-runtime` published as lightweight contract-only package | — (parallel) |

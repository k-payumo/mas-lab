# Context Segmentation — Design Note

## The Problem

Before this design, every plugin mutated `messages[]` independently inside its own
`on_pre_llm_call` hook.  The result was:

- **Fragile ordering** — whoever registered last "won".
- **No budget control** — impossible to evict non-critical sections when the context
  window was full.
- **No observability** — the assembled prompt was a single opaque string; no way to
  know which plugin contributed which bytes.
- **A2A incompatibility** — A2A `Task.message.parts` is a typed list; a monolithic
  string cannot round-trip through it without loss.

---

## Solution: Separate Contribution from Assembly

### Two-phase pipeline

```text
on_collect_context()           on_pre_llm_call()
   plugin A → [ContextPart]  ─┐
   plugin B → [ContextPart]  ─┤→ ContextAssemblerPlugin → messages[]  → LLM
   plugin C → [ContextPart]  ─┘
```

1. **Contribution** — each `ContextContract` plugin returns typed `ContextPart`
   objects from `on_collect_context()`.  It never touches `messages[]`.
2. **Control** — `pre_context_assembly` / `post_context_assembly` form the
  canonical chokepoint for verifying, blocking, or annotating prompt insertion.
3. **Assembly** — `ContextAssemblerPlugin` (and only it) collects all parts,
  sorts them, applies budget eviction if needed, and writes `messages[]` once.

---

## ContextPart Fields

| Field | Type | Purpose |
| --- | --- | --- |
| `content` | `str` | The text to inject |
| `placement` | `ContextPlacement` | Where in the final prompt (see taxonomy below) |
| `priority` | `int` | Ordering within a placement band; lower = earlier |
| `source` | `str` | Plugin name that contributed this part (e.g. `"memory"`) |
| `section_id` | `str` | Stable ID for deduplication (e.g. `"skills/sre-skills"`) |
| `role` | `str` | Semantic provenance — **distinct from `placement`** (see below) |
| `token_estimate` | `int \| None` | Estimated token cost; used by eviction strategies |
| `pinned` | `bool` | `True` → never evicted by budget strategy |
| `expires_after_turns` | `int \| None` | Auto-drops after N conversation turns |
| `metadata` | `dict` | Arbitrary plugin-specific metadata |
| `provenance` | `dict` | Structured path metadata: semantic role, mechanism, trigger, actor, source type/id |

> **Schema gap — C4/C8 staleness metrics**: There is currently no `created_at`
> field recording when a segment's underlying fact was originally retrieved
> (the timestamp of the `tool_call_end` that produced it).  Without this,
> the `s6_staleness_token_fraction` metric cannot be computed from the segment
> map alone.  It has to be cross-referenced from `tool_call_end` events using
> the `section_id` as a join key.  **TODO**: add `created_at: float | None`
> to `ContextPart` and populate it in `ContextPart.tool_result()` factory.
> When present, the `context_assembled` event will carry staleness annotations
> per segment, enabling direct C4 and C8 measurement.

### `role` vs `placement` vs `source`

- **`placement`** — *where* the text appears in the rendered prompt
  (`system_header`, `system_tools`, `user_append`, …).
- **`source`** — *which plugin* created the part (`"skills"`, `"memory"`, …).
- **`role`** — *why* the content exists semantically; used for IoC analysis,
  coverage metrics, and observability.

Canonical role values:

| Role | Meaning |
| --- | --- |
| `"instruction"` | Rules, procedures, design-pattern directives |
| `"shared_context"` | Agent directory, capability registry |
| `"memory"` | Recalled episodic or semantic memories |
| `"tool_result"` | Injected output from a prior tool invocation |
| `"assertion"` | Verified facts (e.g. from a fact-checker tool) |
| `"specialist_output"` | Output forwarded from a sub-agent |
| `"ontology"` | Vocabulary / alignment hints |

Falls back to `source` when empty.

### `role` vs mechanism vs trigger

`role` is not enough for interpretability.

The runtime also tracks:

- `provenance.mechanism` — how the segment entered the context
- `provenance.trigger` — what decided that this happened
- `provenance.actor` — who exercised that decision

Examples:

- role=`memory`, mechanism=`memory_read`, trigger=`runtime_default`
- role=`tool_result`, mechanism=`tool_result_injection`, trigger=`llm_tool_call`
- role=`shared_context`, mechanism=`runtime_injection`, trigger=`dp_intent`

This decouples the semantic meaning of a segment from the path that produced it.

### Factory methods with default roles

```python
ContextPart.agents(content, ...)   # role="shared_context"  placement=SYSTEM_AGENTS
ContextPart.tools(content, ...)    # role="instruction"      placement=SYSTEM_TOOLS
ContextPart.memory(content, ...)   # role="memory"           placement=SYSTEM_MEMORY
ContextPart.system(content, ...)   # role must be set explicitly by caller
```

`kwargs.setdefault("role", ...)` is used so callers can always override.

---

## Placement Taxonomy

Rendered top → bottom inside the system message:

```text
SYSTEM_HEADER    priority  0-9    identity, role, date context
SYSTEM_PATTERN   priority 10-19   design-pattern / reasoning style
SYSTEM_AGENTS    priority 20-29   sub-agent directory
SYSTEM_TOOLS     priority 30-39   external tool directory
SYSTEM_SKILLS    priority 40-49   skills summary
SYSTEM_ONTOLOGY  priority 50-59   vocabulary / alignment hints
SYSTEM_BODY      priority 60-99   any other system content
SYSTEM_MEMORY    priority 100+    injected memories
─── system message boundary ───
USER_PREPEND                       injected before the last user turn
USER_APPEND                        injected after the last user turn
ASSISTANT                          rare; injected assistant-role messages
```

---

## ContextAssemblerPlugin

```python
ContextAssemblerPlugin(
    token_budget=None,          # int → enables MaxTokenStrategy eviction
    strategy=None,              # ContextStrategy subclass
    conversation_strategy=None, # ConversationStrategy subclass
    always_reassemble=False,    # skip idempotence marker
    emit_segments=True,         # see Observability section below
)
```

The assembler registers on `on_pre_llm_call`.  It:

1. Applies the `ConversationStrategy` to trim/summarise conversation history.
2. Calls `registry.collect_results("collect_context")` to gather all parts.
3. Sorts by placement band + priority.
4. Applies `ContextStrategy` (budget eviction) if configured.
5. If `emit_segments=True`, stores the ordered segment map in
   `hook_data["_context_segments"]`.
6. Injects the assembled `system` message and any `user_prepend/append` parts
   into `data["messages"]`.

The `<!-- ctx-assembled -->` marker prevents double-injection when the hook
fires twice in a single turn (idempotent).

---

## Observability Split

The key constraint: **the LLM must receive plain flat text**; only the JSONL
trace should carry the structured segment map.

This is solved by plugin registration order in `hook_data`:

```text
on_pre_llm_call hook chain (registration order):

  1. ContextAssemblerPlugin   → writes _context_segments into hook_data
                              → writes flat messages[] into data["messages"]
  2. ObservabilityPlugin      → pops _context_segments, emits context_assembled event
                              → then emits llm_call_start with flat messages
  3. ioa_observe (OTel)       → reads data["messages"] only → never sees the key
```

`_context_segments` is **popped** by `ObservabilityPlugin`, so it never
reaches the LLM call dispatcher.

### `context_assembled` JSONL event

```json
{
  "kind":         "context_assembled",
  "agent_id":     "sre",
  "timestamp":    1234567890.123,
  "total_tokens": 847,
  "segments": [
    {
      "role":       "instruction",
      "source":     "skills",
      "section_id": "skills/sre-skills",
      "placement":  "system_skills",
      "priority":   40,
      "tokens":     312,
      "pinned":     true,
      "content":    "## Agent Skills & Procedures\n..."
    },
    ...
  ]
}
```

Emitted **before** `llm_call_start` in the trace, so each LLM call in the JSONL
is preceded by the full segment map that produced it.

The `Kind.CONTEXT_ASSEMBLED = "context_assembled"` constant is the single source
of truth in `mas.lab.evaluation.manifold`.

### OTel behaviour

OTel (`ioa_observe_plugin`) reads only `data["messages"]` → it receives the
plain assembled text.  No changes were needed to the OTel layer.

---

## ProcessingCall Telemetry — Automatic Classification (§3.20.3)

Every `on_pre_llm_call` that goes through the `ObservabilityPlugin` produces one
or more **`processing_call_start` / `processing_call_end`** event pairs in the
JSONL trace.  Each pair carries a `processing_type` field that classifies *which
context transformation occurred*.

### Plugin developer contract: **do nothing extra**

> **If your plugin uses `ContextPart` and the `on_collect_context()` hook, the
> runtime emits the correct `ProcessingCall` spans for you automatically.**

No plugin needs to emit telemetry events directly, call the recorder, or know
anything about `processing_type`.  The runtime derives the classification from
two sources already produced by existing infrastructure:

| Signal | Produced by | Used for |
| --- | --- | --- |
| `ContextPart.role` + `ContextPart.pinned` | your plugin's `on_collect_context()` | `memory_injection`, `ontology_injection` |
| `_evicted_parts` in `hook_data` | `ContextAssemblerPlugin.on_pre_llm_call()` | `context_compression` |
| `_summarized_turns` in `hook_data` | `ContextAssemblerPlugin._apply_conversation_strategy()` | `context_paging` |

The derivation happens inside `ObservabilityPlugin.on_pre_llm_call()`, which runs
**after** `ContextAssemblerPlugin` in the hook chain and reads metadata that the
assembler already wrote as side-channel keys in `hook_data`.

### The 8 processing types

| `processing_type` | When emitted | Transformation | Scope |
| --- | --- | --- | --- |
| `prompt_engineering` | every LLM call | system-prompt injection by `ContextAssemblerPlugin` | `local` |
| `memory_injection` | when a segment has `role ∈ {memory, episodic, long_term, short_term, working_memory}` or `source == "memory"` | memory/RAG plugin injected `ContextPart` objects | `session` |
| `ontology_injection` | when a segment has `pinned=True` and `role ∈ {ontology, semantic, schema, ontology_injection}` | semantic alignment context is pinned | `session` |
| `context_compression` | when `MaxTokenStrategy` evicted at least one part | budget eviction trimmed the context window | `local` |
| `context_paging` | when `SummarizingConversation` compressed old turns | conversation history was summarized | `local` |
| `context_delegation_out` | *(deferred — requires session runner hook)* | parent forks context for a sub-agent | `cross_agent` |
| `context_delegation_in` | *(deferred — requires session runner hook)* | parent integrates sub-agent result | `cross_agent` |
| `content_propagation` | *(deferred — requires session runner hook)* | parent content passed as-is to sub-agent | `cross_agent` |

The first five types are fully derivable from data already flowing through the
pipeline.  The three `cross_agent` types require the session runner to expose the
propagation mode — they are not yet emitted.

### Mechanism in detail

```text
on_pre_llm_call hook chain (registration order):

  1.  ContextAssemblerPlugin
        │  gathers ContextParts via collect_context()
        │  runs MaxTokenStrategy (budget eviction) → records evicted_parts
        │  runs ConversationStrategy              → records summarized_turns
        │  writes hook_data["_context_segments"]   ← typed segment map
        │  writes hook_data["_evicted_parts"]       ← list of {section_id, tokens, …}
        │  writes hook_data["_summarized_turns"]    ← int
        └→ data["messages"] = flat assembled text

  2.  ObservabilityPlugin
        │  pops _context_segments, _evicted_parts, _summarized_turns
        │  emits context_assembled event (structured segments)
        │  closes prompt_engineering ProcessingCall span (open since on_pre_execution)
        │  for each classification that applies:
        │    – role ∈ memory roles         →  emit memory_injection ProcessingCall
        │    – pinned + role ∈ onto roles  →  emit ontology_injection ProcessingCall
        │    – evicted_parts non-empty     →  emit context_compression ProcessingCall
        │    – summarized_turns > 0        →  emit context_paging ProcessingCall
        └→ emits llm_call_start with flat messages

  3.  ioa_observe_plugin (OTel)
        └→ reads data["messages"] only — no structural change needed
```

All sibling `ProcessingCall` spans are **point-in-time** (start timestamp ==
end timestamp) because they represent transformations that already happened
inside `ContextAssemblerPlugin` before this hook ran.

### What a plugin must provide for correct classification

A plugin that contributes to the prompt via `on_collect_context()` gets the
right telemetry classification by setting the right fields on `ContextPart`.
No additional code is required.

| You want this `processing_type` | Set on your `ContextPart` |
| --- | --- |
| `memory_injection` | `role` = `"memory"` (or `"episodic"`, `"long_term"`, …) **or** `source` = `"memory"` |
| `ontology_injection` | `role` = `"ontology"` (or `"semantic"`, `"schema"`, …) **and** `pinned=True` |
| `context_compression` | *(automatic)* configure `token_budget` on `ContextAssemblerPlugin` |
| `context_paging` | *(automatic)* configure `SummarizingConversation` on `ContextAssemblerPlugin` |

Factory methods already set the canonical defaults:

```python
# memory_injection emitted automatically
part = ContextPart.memory(content, source="memory", section_id="memory/episodic")
# → role="memory",   pinned=False

# ontology_injection emitted automatically
part = ContextPart(content, role="ontology", pinned=True, source="ontology",
                   placement=ContextPlacement.SYSTEM_ONTOLOGY)
# → role="ontology", pinned=True
```

### `processing_call_start` event schema

```json
{
  "kind":            "processing_call_start",
  "agent_id":        "sre",
  "timestamp":       1234567890.123,
  "call_id":         "<uuid>",
  "parent_call_id":  "<execution call_id>",
  "processing_name": "memory_injection",
  "processing_type": "memory_injection",

  // present only on memory_injection:
  "sections":        ["memory/episodic", "memory/short_term"],
  "tokens":          412,

  // present only on context_compression:
  "evicted_sections": ["skills/sre-skills"],
  "evicted_tokens":   312,

  // present only on context_paging:
  "summarized_turns": 6
}
```

### Trajectory visualisation labels

[multilevel_trajectory.py](../../mas-lab/components/bench/src/mas/lab/plots/multilevel_trajectory.py) renders ProcessingCall nodes with abbreviated labels
derived from `processing_type`:

| `processing_type` | Label |
| --- | --- |
| `prompt_engineering` | `⚙prompt` |
| `memory_injection` | `⚙mem↓` |
| `ontology_injection` | `⚙onto↓` |
| `context_compression` | `⚙compr` |
| `context_paging` | `⚙page` |
| `context_delegation_out` | `⚙ctx→` |
| `context_delegation_in` | `⚙ctx←` |
| `content_propagation` | `⚙prop` |

Falls back to `processing_name` then `skill_name` when `processing_type` is
absent (backwards-compatible with old traces).

---

## Graceful Degradation

```python
# Default (segment events enabled)
ContextAssemblerPlugin(emit_segments=True)

# Degrade to pre-segmentation behaviour (no context_assembled event)
ContextAssemblerPlugin(emit_segments=False)
```

With `emit_segments=False`, `hook_data["_context_segments"]` is never written.
JSONL output is identical to the pre-segmentation implementation.  OTel is
unaffected in both modes.

---

## A2A Alignment

A2A's `Task.message.parts` is `List[TextPart | DataPart | FilePart]`.
`ContextPart` maps directly: a context section forwarded across an agent
boundary becomes an A2A `TextPart` carrying `role`, `source`, and `section_id`
as metadata, without loss of typing.

This is the structural reason C4-C7 IoC challenges become schema-validation
problems (constraint enforcement shifts from LLM compliance to
serialiser/deserialiser rejection) when prompts are segmented rather than
assembled as a monolith.

---

## The Multi-Level Trajectory

The JSONL trace already captures the nested (input, output) structure at every
level of the system.  Context segmentation simply completes the picture by
adding a **typed input map** at the LLM-call level, which was the only level
previously missing:

```text
Level          Input (typed)                   Output (opaque blob)
─────────────  ──────────────────────────────  ──────────────────────────────
MAS call       user prompt + task metadata     final agent response
  Agent exec   system message + history        execution_end.content
    LLM call   context_assembled_N  ← NEW      llm_call_end_N.response.content
      Tool     tool_call_start.arguments       tool_call_end.result
```

Each row is an `(input, output)` pair already present in the trace.  Reading the
trajectory at all four levels gives the complete nested structure of the run —
no separate output parsing is needed.  The output at each level is either:

- **Structured** (tool results, execution boundaries) — already typed in the
  trace schema.
- **Opaque blob** (LLM responses) — entangles reasoning, tool intent, and
  potentially hallucinated claims, but is treated as an atomic unit. The
  blob triggers IoC checks; the checks themselves operate on the typed input at
  that level (`context_assembled_N`), not on the blob's content.

### Why call-level opacity is sufficient for C1–C7

For every check in the current IoC taxonomy the evidence is already in the
trajectory at the call level — no intra-blob span parsing is needed:

| Challenge | Evidence location |
| --- | --- |
| C1 identity confusion | `system_agents` segment in `context_assembled_N` vs. prior turns |
| C2 fact fabrication | `tool_call_end` events are the complete EDB; claims in `llm_call_end` not traceable to them are candidates |
| C3 dangling reference | `context_assembled_N` lacks the `section_id` cited by the action |
| C4 ungrounded assertion | `context_assembled_N` has no segment with `role=assertion` before the action |
| C5 invalid delegation | `context_assembled_N` lacks the delegated agent in `system_agents` |
| C6 missing context | `context_assembled_N` missing a required `section_id` |
| C7 premature action | `tool_call_start` timestamp precedes the `tool_call_end` of the required verifier |

All C1–C7 are **input-side checks** on `context_assembled_N`.  The output blob
triggers the check (an action was observed at the tool level) but is not itself
parsed for it.

### Span-level attribution as a future extension

C8–C10 (circular reasoning, temporal staleness, scope leakage) require tracking
*which LLM output feeds a subsequent premise* — information not available from
the trajectory structure alone.  The natural approach is embedding-based
attribution: $\text{why}(s) \approx t_{\arg\max_i
\text{sim}(\text{embed}(s),\, \text{embed}(\sigma_i))}$, comparing each output
span against the input segments in `context_assembled_N`.  Spans with
$\max_i \text{sim} < \theta_{\text{grounding}}$ are hallucination candidates.

This is not required for the current taxonomy.  It would be implemented as an
offline attribution pass reading the existing JSONL, emitting a
`response_segmented` event co-located with each `llm_call_end`.

### Formal structure: the trajectory as an interval tree

A **trajectory** $\mathcal{T}$ is a sequence of *span* pairs
$\{(e^-_i, e^+_i)\}_{i=1}^n$ where $e^-_i$ and $e^+_i$ share the same logical
call (paired by sequential position in the JSONL or by a shared call ID) and
carry timestamps $t^-_i \le t^+_i$.  The containment partial order

$$s_i \sqsubseteq s_j \iff t^-_j \le t^-_i \;\wedge\; t^+_i \le t^+_j$$

makes $\mathcal{T}$ a **forest of nested intervals** — concretely the 4-level
tree of the previous section (MAS → Agent → LLM → Tool).  In the current
runtime the forest is well-nested because agent calls are fully synchronous.

**Projection homomorphism.**  The input to level $k$ is a deterministic
function of the outputs of all completed level-$(k{+}1)$ spans within the same
parent span:

$$\text{input}(s_k) \;=\; \pi_k\!\left(
  \bigoplus_{\substack{s_{k+1} \,\sqsubseteq\, s_k \\ t^+_{k+1} < t^-_k}}
  \text{output}(s_{k+1})
\right)$$

where $\pi_k$ is the level-specific formatter (tool result → context segment,
specialist output → orchestrator history entry, etc.) and $\oplus$ is ordered
concatenation.  Each $\pi_k$ is a **lossless projection**: the downstream
level can reconstruct the EDB facts it needs without full upward access.

**Segment inheritance.**  Because each $\pi_k$ maps parent-level facts into
child-level segments, higher-level instructions *descend* into lower-level
context windows.  The segment roles (`system_agents`, `user_task`,
`tool_result`, …) are the column names of this typed projection.  A missing
column in `context_assembled_N` means the child level was denied access to a
piece of knowledge the parent possessed — an observable capability gap.

**Prefix-sufficiency.**  Let $\mathcal{T}_{<t}$ denote the trajectory prefix at
time $t$ (all events with $t^- \le t$).  Check $C_i$ triggered by event $e_t$
is *prefix-sufficient* if it can be decided from $\mathcal{T}_{<t}$ alone:

$$\forall\, C_i \in \{C1,\ldots,C7\}:\quad
  C_i \text{ is decidable from } \mathcal{T}_{<t_e}$$

This holds because the triggering event is a `tool_call_start` or a
`delegation`, and the evidence for every C1–C7 check is in the
`context_assembled_N` event that immediately precedes it — itself already
in $\mathcal{T}_{<t_e}$.  The system therefore supports **online checking**: no
buffering of future events is needed.

**Segmentation as typed projection.**  Before `context_assembled`, the
LLM-level projection $\pi_{\text{LLM}}$ was an opaque string.  Adding the
`context_assembled` event lifts it to an annotated segment map:

$$\text{context\_assembled}_N \;=\; \text{seg}\!\left(\pi_{\text{LLM}}(\mathcal{T}_{<t})\right)
  \;=\; \bigl\{\, r \mapsto \sigma_r \bigr\}_{r \in \mathsf{Role}}$$

This is the only structural change required to make C1–C7 decidable on the
trajectory: the opaque string becomes a typed record whose columns are the
evidence fields for the checks.

**Segmentation complexity.**  The number of distinct roles $|\mathsf{Role}|$ is
bounded ($\le 8$ in the current runtime).  The segment map is constructed once
per LLM call in $O(|\mathcal{S}|)$ time where $\mathcal{S}$ is the set of
registered context contributions.  Overhead is proportional to context length,
not to the number of agents.

---

## Relational Model Analogy

The segment-to-prompt pipeline maps cleanly onto relational database concepts.
This is not just an analogy — it provides a principled vocabulary for reasoning
about IoC violations as constraint failures.

| Relational concept | Segment concept |
| --- | --- |
| Named relation (table) | `ContextPart` identified by `section_id` |
| Schema | `role` + `placement` + `source` (the part's type) |
| Primary key | `section_id` |
| Tuple | `content` blob — one degenerate tuple per relation (1NF violation by design) |
| Base table | Plugin that owns the source data (memory store, tool registry) |
| View | Assembled prompt = ordered concatenation of all parts |
| Materialized view | Cached assembled system message (`<!-- ctx-assembled -->` marker = cache tag) |
| Budget eviction | Tuple deletion under a token constraint (`MaxTokenStrategy`) |
| FK constraint | C3 / C5: a delegation action references a `section_id` that must exist in `system_agents` |
| CHECK constraint | C4: presence of an `assertion` segment required before an `action_taken` event |
| BEFORE-INSERT trigger | C7: `action_taken` rejected unless preceded by `tool_call_end` from a verifier |

The critical pathology: each "relation" has exactly one tuple (the prose blob).
Proper normalization would decompose content into structured columns — at which
point you've built a knowledge graph, not a prompt layer.  The 1NF violation is
intentional: the LLM is the query processor that operates over the blobs;
asking it to read structured tuples would require an entirely different interface.

### Provenance algebra

Using Green et al.'s semiring provenance (PODS 2007), annotate each segment
with a token $t_i$.  The assembled prompt is a polynomial over
$\mathbb{N}[t_1, \ldots, t_n]$: each position in the output is a monomial
whose variables are the segments that contributed to it.

IoC checks then become provenance constraints:

- **C4** — $\text{why}(\text{action\_taken}) \ni t_{\text{assertion}}$:
  the provenance of the LLM output that triggered the action must include an
  assertion segment token.
- **C7** — requires *ordered* provenance: the assertion token must be derived
  from a tool result token appearing *earlier* in the same turn.
  Standard semiring doesn't capture order; the pos-semiring (Cheney et al.)
  or a timestamped variant is needed.
- **C1** — $\text{why}(\text{agent\_reference})$ must resolve to the same
  `section_id` in `system_agents` across all turns (referential provenance).

In practice today: Boolean provenance suffices for C4.  *Does the
`context_assembled` event preceding the action-taking LLM call contain at least
one segment with `role=assertion`?*  All data is already present in the JSONL
trace; the full algebra is a future evaluator extension.

### FOL grounding and proof trees

The connection to first-order logic makes the IoC challenges structurally
precise.

**Setup (Datalog framing)**

Let the assembled context define an *extensional database* (EDB):

$$\text{EDB} = \{F_i \mid \text{tool\_call\_end event producing fact } F_i\} \cup \{M_j \mid \text{memory\_recall event producing fact } M_j\}$$

The LLM's reasoning is the *intensional database* (IDB): rules applied over the
EDB to derive the final action.  The least fixpoint of these rules over the EDB
is the set of all provable conclusions — equivalently, the set of all leaf-to-root
paths in the proof tree.

A **grounded proof tree** $P$ is well-formed iff:
- Every leaf node is an element of EDB (ground atom from a tool call or memory recall).
- Every internal node is derived from its children by a valid inference step.
- The root is the agent's final output or action.

$P$ is *sound* iff every leaf is in EDB.  $P$ is *complete* iff every premise
needed to close each inference step is available.

**How C1–C7 each destroy groundedness**

| Challenge | Proof-tree failure | FOL characterisation |
| --- | --- | --- |
| **C1** identity confusion | Same predicate symbol assigned two ground terms across turns | Herbrand universe ambiguity — constant $c$ denotes both $e_1$ and $e_2$ |
| **C2** fact fabrication | Leaf node claims $F \notin \text{EDB}$ | Soundness failure: non-axiom asserted as axiom |
| **C3** dangling reference | Internal node uses constant $c$ with no grounding — undefined substitution $\theta(c)$ | Existential $\exists x.\,\text{agent}(x)$ cited without witness in EDB |
| **C4** ungrounded assertion | Internal node has no derivation path to any EDB leaf | Unsupported sub-goal — the inference step floats, disconnected from the EDB |
| **C5** invalid delegation | Existential claim $\exists a.\,\text{delegate}(\text{self}, a)$ with no $\text{defined\_agent}(a)$ in EDB | Non-constructive existential — no witness, so the step cannot be closed |
| **C6** missing required context | A universal axiom $\forall x.\,\text{ctx\_complete}(x) \Rightarrow \text{valid}(x)$ fires on a false antecedent | *Ex falso* derivation — conclusion vacuously derived, not genuinely proved |
| **C7** premature action | Conclusion $C$ derived at $t$ while premise $P$ is established at $t' > t$ | Temporal backward edge — breaks well-foundedness of the derivation order |

**Necessity** — each $C_i$ is a *necessary* condition for soundness and
completeness: every violation independently breaks at least one property of
the proof tree, as shown in the table above.

**Sufficiency — extending to C8–C10**

C1–C7 cover all *trace-observable, monotone* structural violations.  Three
additional classes require richer instrumentation; they are formally defined
below as **C8**, **C9**, **C10** to complete the taxonomy.

**C8 — Circular Reasoning**

| Property | Value |
| --- | --- |
| Proof-tree failure | Cycle in the proof graph: $A$ derives $B$, $B$ derives $A$; no EDB node anchors the cycle |
| FOL characterisation | The derivation order is not well-founded (violates Herbrand WFS — Gelfond & Lifschitz 1988) |
| DB analogue | Cyclic functional dependency: $\sigma_A \to \sigma_B \to \sigma_A$ — no base table grounds the chain; equivalent to a cyclic FK with no terminal row |
| TGD/constraint | Acyclicity: $\neg\exists A,B[\,\text{derives}(A,B) \wedge \text{derives}(B,A)\,]$ — the `derives` relation must be a DAG |
| Instrumentation | Proof-graph reconstruction: track which LLM output segments feed subsequent premises; DFS cycle detection over `llm_call` event graph |
| Partial overlap | None with C1–C7; circular reasoning can coexist with a fully grounded EDB |

**C9 — Temporal Staleness / Retraction**

| Property | Value |
| --- | --- |
| Proof-tree failure | A leaf node $F$ is in EDB at $t_1$ (tool call), retracted by a later tool call at $t_3$, but used in a derivation at $t_5 > t_3$ |
| FOL characterisation | Defeasible logic violation: $F$ is *revisable*; C7 checks creation ordering, not retraction.  Requires nonmonotonic (NNMR) or valid-time temporal logic |
| DB analogue | MVCC / valid-time relation (Jensen & Snodgrass 1999): reading a fact outside its $[\text{valid\_from}, \text{valid\_to}]$ interval; a snapshot-isolation violation |
| TGD/constraint | $\forall f,t[\,\text{used}(f,t) \wedge \text{retracted}(f,t') \wedge t' \le t \to \text{stale}(f)\,]$ (EGD-style: stale use must be flagged) |
| Instrumentation | Fact lifecycle tracking: add `retraction_event` to the JSONL schema; tag each EDB fact with $\text{valid\_to}$; compare against usage timestamps |
| Partial overlap | C7 addresses premature *creation* ordering; C9 addresses post-hoc *invalidation* of a fact already created — disjoint failure modes |

**C10 — Scope Leakage**

| Property | Value |
| --- | --- |
| Proof-tree failure | Constant $c$ appears in agent $Y$'s derivation but was established only in agent $X$'s private EDB, with no transfer event in the trace |
| FOL characterisation | Scope-typed epistemic logic violation: $\text{knows}_Y(c)$ is asserted without $\exists e.\,[\,\text{transfer}(e,X,Y,c) \vee \text{public}(c)\,]$ |
| DB analogue | Schema visibility / RBAC: $Y$ performs `SELECT` on $X$'s private schema without a `GRANT VIEW` event; the fact appears in $Y$'s output but has no join path through the granted schema |
| TGD/constraint | $\forall y, f[\,\text{agent\_uses}(y,f) \to \exists e.[\,\text{transfer}(e,{-},y,f) \vee \text{public\_fact}(f)\,]\,]$ |
| Instrumentation | Inter-agent scope typing: annotate each EDB fact with $\text{agent\_scope}$; verify any fact consumed by agent $Y$ either has $\text{scope}=\text{global}$ or is covered by a transfer/broadcast event |
| Partial overlap | C3 covers the case where a tool result was *never forwarded*; C10 covers the case where a private fact *leaked* without an explicit forwarding event — complementary |

**Practical claim**: C1–C10 form a **complete taxonomy** of MAS proof-tree
violations.  C1–C7 are detectable from the existing JSONL event stream
(*trace-observable, monotone*).  C8–C10 have *proxy* metrics computable from
existing JSONL (see below) and full metrics that require the next instrumentation
tier (proof-graph reconstruction, fact retraction events, inter-agent scope
typing).  Within each tier the set is minimal: no two challenges share a proof-tree
failure mode.

### Canonical metric definitions

Each challenge $C_i$ yields a metric $M_i$ defined as a ratio over the trajectory:

$$M_i \;=\; \frac{\bigl|\bigl\{e \in \mathcal{T} \;:\; \text{violates}_{C_i}(e)\bigr\}\bigr|}{\bigl|\bigl\{e \in \mathcal{T} \;:\; \text{triggers}_{C_i}(e)\bigr\}\bigr|}$$

$\text{triggers}_{C_i}$ is the event class defining the **opportunity set**
(denominator).  $\text{violates}_{C_i}$ is the subset where the check fires.
Rate metrics ($M_i \in [0,1]$) are lower-is-better.  Coverage metrics (C6, O)
are higher-is-better.

| C | Metric name | Denominator event set | Violation predicate | Evidence relation |
| :---: | --- | --- | --- | --- |
| C1 | `c1_tool_redundancy_rate` | `tool_call_start` ∈ data_tools, agent ∉ excludes | ∃ prior `(tool, service)` by a different agent | $\{(\text{tool},\text{svc},\text{agent})\}$ |
| C2 | `c2_fixture_miss_rate` | `tool_call_end` ∈ data_tools | `service(result)` ∉ focal EDB scope | $\text{EDB}_\text{svc} = \{s : \text{result.service}=s\}$ |
| C3 | `c3_evidence_forwarding_gap` | delegation `tool_call_end` result | token overlap with synthesis $< \theta_3$ | $\{(\text{result\_toks}_j, \text{synthesis})\}$ |
| C4 | `c4_unsupported_assertion_rate` | `llm_call_end` ∈ specialists | $\neg(\text{fetched} \vee \text{hedged})$ this turn | $\{\text{tool\_call\_start.agent} : \text{same turn}\}$ |
| C5 | `c5_delegation_coverage_gap` | expected specialist agents | `agent_id` ∉ `execution_start` set | $\{\text{execution\_start.agent\_id}\}$ |
| C6 | `c6_schema_completeness` | required labeled fields in comms output | field ∉ labeled structure of output | $\{\text{label}(o) : o \in \text{comms output}\}$ |
| C7 | `c7_unverified_action_rate` | `tool_call_start` ∈ action_tools | $\neg\exists\, t_v < t_a : \text{approved}(t_v)$ | $\{(t,\text{APPROVED}) : \text{llm\_call\_end[verifier]}\}$ |
| C8 | `c8_self_citation_rate` *(proxy)* | consecutive `llm_call_end` pairs, same agent | $J(\sigma_n, \sigma_{n-1}) \geq \theta_8$ | $\{\text{content\_toks}_n :  \text{llm\_call\_end[agent]}\}$ |
| C9 | `c9_avg_fact_age_s` *(proxy)* | EDB fact token reuse in `llm_call_start.messages` | $t_\text{llm} - t_\text{tool} \geq 0$ | $\{(t_\text{tool}, \text{result\_toks}) : \text{tool\_call\_end}\}$ |
| C10 | `c10_scope_leak_rate` *(proxy)* | output tokens in `execution_end` | tok ∈ private\_facts($Y$) ∧ ¬transfer$_Y$ | $\{(\text{agent}, \text{edb\_toks}_Y) : \forall Y\}$ |

**Metric taxonomy by observability tier**

| Tier | Challenges | Source | Notes |
| --- | --- | --- | --- |
| T1 — trace-monotone | C1–C7 | existing JSONL | Direct; no proxy needed |
| T2 — proxy | C8, C9, C10 | existing JSONL | Conservative; false-positives possible |
| T3 — full | C8, C9, C10 | augmented JSONL + proof-graph | Requires retraction events, scope tags |

**C8 proxy** (`c8_self_citation_rate`): Jaccard similarity between consecutive
same-agent `llm_call_end` responses.  A sustained run of high-similarity responses
indicates the agent is recycling prior output rather than integrating fresh EDB
facts — a necessary (but not sufficient) condition for circular reasoning.
Threshold $\theta_8 = 0.5$ is conservative; relaxing to $\theta_8 = 0.3$ catches
subtler self-citation chains.

$$c8 = \frac{|\{(n,n{-}1) : J(\sigma_n,\, \sigma_{n-1}) \geq \theta_8,\; \text{same agent}\}|}{|\text{consecutive pairs}|}$$

where $J(A,B) = |A \cap B| / |A \cup B|$ over 4-character lowercased token sets.

**C9 proxy** (`c9_avg_fact_age_s`): age (seconds) of each EDB fact at the moment
it is detected as reused in an LLM call, measured by token overlap
$|\text{tok}(f) \cap \text{tok}(\ell)| / |\text{tok}(f)| \geq \theta_3$:

$$c9 = \frac{1}{|\mathcal{U}|} \sum_{(f,\ell) \in \mathcal{U}} \!\!(t_\ell - t_f), \qquad \mathcal{U} = \bigl\{(f,\ell) \;:\; \tfrac{|\text{tok}(f)\cap\text{tok}(\ell)|}{|\text{tok}(f)|} \geq \theta_3\bigr\}$$

Does not detect explicit retraction but surfaces consistently stale tool results.

**C10 proxy** (`c10_scope_leak_rate`): fraction of an agent's `execution_end`
output tokens that match private EDB facts of agents never in its delegation
ancestry in the trace:

$$c10 = \frac{\bigl|\text{out\_toks} \cap \bigcup_{Y \notin \text{anc}(\text{agent})} \text{EDB}_Y\bigr|}{|\text{out\_toks}|}$$

where $\text{anc}(\text{agent}) = \{Y : \text{delegate\_to\_agent} \in \text{tool\_calls of } Y\}$.

All three are **screening metrics**: a non-zero result warrants inspection.
They produce false positives (high self-citation can be legitimate; fact age is
not always a staleness violation) but no false negatives for the full violation
pattern.  Each corresponds to a CQ over the trajectory: satisfying the query is
necessary for the violation, not sufficient.

### Additional DB theory correspondences

**Normalisation hierarchy**

The mapping between normal forms and IoC challenges explains *why* the 1NF
violation in the current model is the root of C4–C7 fragility:

| Normal form | Requirement | Violated by |
| --- | --- | --- |
| 1NF | Atomic attribute values | Intentionally violated — content is a blob; the LLM is the query processor |
| 2NF | No partial dependencies on the PK | C2: fabricated content has no functional dependency on any `section_id` in the EDB |
| 3NF | No transitive FDs | C1: `agent_name → turn → meaning` — the denotation is transitively determined by context, not by the key alone |
| BCNF | Every non-trivial FD has a superkey on the left | C4: `assertion_content → tool_call_id` but `tool_call_id` is not a superkey of the context relation |

If segments were normalised to 3NF (structured columns instead of blobs), C1
and C2 would be *statically enforceable* — the schema would reject them at
insert time.  The tradeoff is the LLM interface: no current model reads
structured tuples as naturally as prose.

**Universal relation and lossless join**

In the universal relation assumption (URA, Fagin 1977), every relation is a
projection of a single universal relation $U$ over all attributes.  A
decomposition $\{R_1, \ldots, R_k\}$ of $U$ is *lossless* iff
$R_1 \bowtie \cdots \bowtie R_k = U$ (no spurious tuples on reassembly).

The assembled prompt is exactly this join: the assembler re-composes the
"universal context" from individual segment projections (each plugin contributes
a projection over the attributes it knows).  Losslessness requires that the
join attributes (the `section_id` FK chains) exist and are unique.

- **C3** (dangling FK) = *lossy join*: the join on `section_id` between the
  action segment and the `system_agents` projection produces a null-extended
  or spurious tuple, because the referenced key has no counterpart.
- **C1** (identity confusion) = *join produces wrong tuples*: the same join
  key maps to two different tuples in different projections —  the result is
  not $U$ but a corrupted superset.
- **C5** (invalid delegation) = *outer join creates null-extended tuples*: the
  agent key exists in the action projection but not in the agent-registry
  projection, so the natural join drops the tuple silently (inner join) or
  introduces nulls (outer join).

**Chase procedure**

The *chase* (Maier et al. 1979) is the canonical algorithm for testing whether a
set of tuples satisfies a set of dependencies, and for repairing violations by
adding the minimal required tuples.

The `ContextAssemblerPlugin` runs an implicit partial chase:
- `MaxTokenStrategy` is the *negative chase* — it removes tuples (evicts
  segments) while satisfying the budget constraint.
- The `<!-- ctx-assembled -->` idempotence marker is *chase termination
  detection*: once the assembly has converged, further applications of the same
  rules produce no change.
- Adding a new segment that makes a previously ungrounded assertion supported
  (e.g., the verifier tool returns and its result is injected as
  `role=assertion`) is a *chase repair step*: it closes C4 by adding the
  missing EDB tuple.

A future OASF overlay could declare integrity constraints in a
dependency-like language, and the assembler could run a full equality-generating
dependency (EGD) + tuple-generating dependency (TGD) chase over the segment
set to detect and surface violations before the LLM call is dispatched.

**Conjunctive queries and homomorphism**

IoC checks are naturally expressed as *conjunctive queries* (CQs) over the
`context_assembled` event.  The homomorphism theorem (Chandra & Merlin 1977)
then gives a decision procedure for check containment.

C4 as a CQ:

$$Q_{C4}(t) \leftarrow \text{segment}(s_1, \text{role}=\text{assertion}),\, \text{segment}(s_2, \text{role}=\text{tool\_result}),\, \text{precedes}(s_2, s_1),\, \text{triggers}(s_1, t)$$

C4 is satisfied iff $Q_{C4}$ returns a non-empty answer over the segment
relation.  C4 is *violated* iff the complement query (there exists no such
grounding) returns true.

The homomorphism theorem tells us that $Q_{C4} \subseteq Q_{C4'}$ (one check
subsumes another) iff there is a homomorphism from the body of $Q_{C4'}$ to the
body of $Q_{C4}$.  This gives a static way to detect redundant IoC checks —
if C4 subsumes C$k$ for some other check, one of them can be dropped without
loss of coverage.

### Skills as views

A **skill** (a `.md` document loaded by `SkillPlugin`) is a degenerate
materialized view over the agent's skills directory.

**Base table**: the skills directory — each file is a tuple
`(skill_id, content)` with a functional dependency `skill_id → content`.
The FD is trivially in BCNF at the file level: the `section_id` is the
superkey.

**The current implementation is `SELECT *`**: `SkillPlugin` loads *all*
documents unconditionally and concatenates them into one `ContextPart`.  This
is the trivial view `V = SELECT content FROM skills`.  It is always
materialized at plugin init time (`self._docs` is populated once); subsequent
calls return the cached result — the `pinned=True` flag on the part is the
view's cache tag.

**The `consult_skills` tool is a parameterized view**:

```sql
-- consult_skills(query) ≈
SELECT content FROM skills WHERE name = :query
```

It materializes on demand at query time rather than at assembly time — a
*virtual* view evaluated per invocation.  The result is injected as a
`tool_result` segment, which is a different `role` than the `instruction`
segment produced by `SkillPlugin`.  This is the correct split: the static
schema goes in `SYSTEM_SKILLS`; the query result goes in `user_append`.

**A selective skill view (not yet implemented)** would be:

```sql
-- context-aware skill selection
SELECT content FROM skills
WHERE embedding_distance(content, :current_task) < threshold
ORDER BY relevance DESC
LIMIT :budget_tokens
```

This is a **view with a filter predicate** — closer to a proper relational
view.  It would allow agents with large skill libraries to stay within the
context budget without the coarser `MaxTokenStrategy` eviction that operates
at the whole-part level.  DSPy's compilation is the closest analogue in other
frameworks: it statically selects which `InputField` values to include; here
the selection would be dynamic per-turn.

**Updatability (the view update problem)**: skills are read-only at runtime —
non-updatable by design, which is correct.  Agent learning (writing new
procedures based on experience) would be an **INSERT into the base table** +
view re-materialization on the next assembly turn.  The existing
`expires_after_turns` field on `ContextPart` is the view's TTL: a skill that
was dynamically added for a specific sub-task can be dropped after $N$ turns,
analagous to a session-scoped temporary view.

**C4 through the skill-as-view lens**: if the SYSTEM_SKILLS view contains a
procedure step $S$ that requires a verifier tool call before an action, then
the C4 check becomes: *does the EDB contain a `tool_call_end` event whose
`tool_name` matches the verifier cited in $S$?*  This is a FK join between the
`instruction` view and the EDB — precisely the conjunctive query $Q_{C4}$ above,
but now with the assertion source being a *specific named row* in the skill view
rather than any assertion segment.  Normalization of skills into structured
columns (step, precondition, postcondition) would make this check *static* —
the schema would enforce it at overlay load time rather than at runtime.

---

## Nesting and Future Extensions

### Why flat segments are not enough

The current model is flat: every `ContextPart` contributes a single prose blob
at a named placement.  This works for today's use cases but breaks down when:

- A `memory` section contains 50 independent episodic chunks, each with its
  own recency and relevance score — you want per-chunk eviction, not
  all-or-nothing.
- A `specialist_output` section aggregates results from 3 sub-agents — you
  want to attribute which sub-agent's tokens were actually read by the LLM.
- An `instruction` section references an external `ontology` section by
  `section_id` — evoking a FK that the flat model cannot enforce.

### Nested segments (NF² / non-first-normal-form)

The natural extension is NF² relations: a `ContextPart` can carry
`sub_parts: List[ContextPart]`.  The assembler would recursively collect
sub-parts within each parent, applying independent eviction before deciding
whether to keep the parent as a unit.

```text
# Conceptual (not yet implemented)
ContextPart(section_id="memory/episodic", role="memory", ...)
  ├── ContextPart(section_id="memory/episodic/turn-3",  priority=30, tokens=120)
  ├── ContextPart(section_id="memory/episodic/turn-7",  priority=50, tokens=95)
  └── ContextPart(section_id="memory/episodic/turn-12", priority=80, tokens=140)
```

This maps exactly to MemGPT's paged memory model: archival chunks within a
named block, each with independent recency.  The assembler runs `MaxTokenStrategy`
on sub-parts before the parent is serialized.

The `context_assembled` JSONL event already supports this structurally — `segments`
is a list of dicts, and each dict could carry a `sub_segments` key.  The schema
is forward-compatible; no wire-format change would be required.

### Derived / materialized segments

A declarative derivation rule would let you define a segment as a function of
other segments rather than writing a plugin that produces content explicitly:

```yaml
# Conceptual OASF overlay (not yet implemented)
context_parts:
  - section_id: synthesis/specialist-summary
    role: specialist_output
    placement: system_body
    derive_from:
      role: specialist_output       # collect all parts with this role
      operation: join               # concatenate with separator
      separator: "\n\n---\n\n"
    pinned: true
```

This is a `GROUP_CONCAT` materialized view over all `specialist_output` segments.
The assembler evaluates the derivation once per turn and caches it under the
`section_id` — the `pinned=True` plus explicit `section_id` pattern already
implements this manually; declarative derivation rules would just make it
first-class.

### What this would unlock

- **Per-chunk eviction** in memory blocks without plugin-side logic.
- **Cross-agent provenance**: a derived segment carries provenance tokens from
  all its source segments, enabling C4 checks that span agent boundaries.
- **View invalidation**: when a `tool_call_end` event updates the source
  `assertion` segment, derived segments that depend on it are automatically
  stale — the assembler re-materializes on the next turn.

---

## Related Work

No major framework exposes an open contribution API with typed provenance at
this level.  The closest analogues and where they stop:

### MemGPT / Letta
Named memory blocks (`persona`, `human`, `archival`, `recall`) with per-block
character budgets and FIFO eviction.  Strong separation between block types.

**Gap**: fixed schema owned by the framework — not an open plugin contribution
API.  No `role` metadata, no observability split.  Eviction is FIFO by position,
not priority-based.  No A2A alignment.

### Semantic Kernel (Microsoft)
`KernelFunction` plugins contribute prompt fragments via Handlebars/Jinja2
template functions; `PromptTemplateConfig` defines typed sections.  Rendering
pipeline resolves contributions at template-render time.

**Gap**: static composition at chain construction, not per-call dynamic
contribution.  No runtime budget eviction.  No per-segment provenance.
Observability is at the kernel call level, not the segment level.

### DSPy
`Signature` fields (`InputField`, `OutputField`) are typed prompt sections
compiled into structured section headers.  Closest thing to `ContextPart` at
the *input schema* level — and DSPy compilation can optimize which fields to
include.

**Gap**: compile-time optimization, not runtime per-call assembly.  No plugin
contribution API.  No eviction, no observability, no A2A mapping.

### LangChain / LangGraph
`ChatPromptTemplate` with `SystemMessagePromptTemplate`,
`HumanMessagePromptTemplate`, etc.  Typed at chain construction.

**Gap**: no dynamic per-call plugin contributions.  No budget management.
Ordering is fixed at template definition time.  No provenance.

### CrewAI
Agent `backstory`, `goal`, `role` are separate string fields concatenated into
the system prompt at init time.

**Gap**: concatenation only, no ordering, no eviction, no per-turn dynamic
contribution.  No observability at the segment level.

### A2A (wire protocol)
`Task.message.parts = List[TextPart | DataPart | FilePart]` — typed part list
for inter-agent messages.

**Relation**: `ContextPart` maps directly to `A2A TextPart`.  A2A defines the
wire format for crossing agent boundaries; this design defines the intra-agent
assembly layer that *produces* parts.  The two are complementary, not
competing.

### Summary

| Feature | MemGPT | Semantic Kernel | DSPy | LangChain | agent-runtime |
| --- | --- | --- | --- | --- | --- |
| Open plugin contribution API | ❌ | ~partial | ❌ | ❌ | ✅ |
| Runtime per-call assembly | ✅ | ~partial | ❌ | ❌ | ✅ |
| Priority-based budget eviction | ❌ (FIFO) | ❌ | ❌ | ❌ | ✅ |
| Typed `role` / provenance | ❌ | ❌ | ~field name | ❌ | ✅ |
| OTel = plain / JSONL = segmented | ❌ | ❌ | ❌ | ❌ | ✅ |
| A2A part alignment | ❌ | ❌ | ❌ | ❌ | ✅ |
| Nested sub-parts | ✅ (manual, MemGPT blocks) | ❌ | ❌ | ❌ | ❌ (planned) |
| Declarative derived segments | ❌ | ❌ | ~compilation | ❌ | ❌ (planned) |

---

## Related

- [`contracts/context_contract.py`](../src/mas/runtime/contracts/context_contract.py) — `ContextPart`, `ContextPlacement`, `ContextContract`
- [`plugins/context_assembler.py`](../src/mas/runtime/plugins/context_assembler.py) — `ContextAssemblerPlugin`, `MaxTokenStrategy`, `_evicted_parts`/`_summarized_turns` side-channel
- [`plugins/observability_plugin.py`](../src/mas/runtime/plugins/observability_plugin.py) — `context_assembled` + `ProcessingCall` span emission, automatic `processing_type` derivation
- [`contracts-reference.md`](contracts-reference.md) — contract inventory
- [`cognitive-mas/notes/track-D-metric-semiring.md`](../../cognitive-mas/notes/track-D-metric-semiring.md) — §3.20.3 `ProcessingCall` formal spec with `context_hash`/`content_hash` semantics
- [`cognitive-mas/notes/db-theory-ioc-formalization.md`](../../cognitive-mas/notes/db-theory-ioc-formalization.md) — IoC challenges as DB integrity constraints

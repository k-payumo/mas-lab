# graph — Developer Internals

> **User documentation**: [graph/README.md](../components/graph/README.md)

This document covers implementation details for contributors to `mas-lab graph`:
Neo4j batch strategy, index design, `_OntologyIndex` internals, and session lifecycle
Cypher patterns.

---

## Universal `id` field

Every node produced by `normalize_events` carries a universal **`id`** field — a
single, stable, unique identifier regardless of node type. This is the equivalent of
ArangoDB's `_key`: one field name, one index, no per-type key resolution logic.

| Node type | `id` value |
|-----------|-----------|
| `Session` | `session-{run_id}` |
| `Run` | `{run_id}` |
| `Agent` | `{agent_id}` |
| `AgentCall` / `LLMCall` / `ToolCall` / … | `{call_id}` |
| `State` | `{state_node_id}` (e.g. `state-agent-0d1f34d8-initial`) |
| `Transition` | `{transition_id}` (e.g. `trans-agent-0d1f34d8`) |
| `CallAnnotation` | `ann-{stable_hash}` |
| `Tool` / `LLM` / `Skill` | `{catalog_id}` (e.g. `catalog:model:vertex_ai/…`) |

Type-specific fields (`call_id`, `state_node_id`, …) are preserved for backward
compatibility but `id` is the canonical key used by all push, compare, and drop
operations.

---

## `:KGNode` secondary label

All nodes receive a **secondary label `:KGNode`** in addition to their primary label
(`:AgentCall`, `:State`, etc.). This enables cross-type MATCH without knowing the
source or target label, equivalent to ArangoDB's global collection:

```cypher
-- Node insert: MERGE by primary + KGNode
MERGE (n:AgentCall:KGNode {id: row.__id})
SET n += row.__props

-- Edge insert: MATCH by KGNode only — no label resolution needed
MATCH (a:KGNode {id: row.from_id})
MATCH (b:KGNode {id: row.to_id})
MERGE (a)-[r:hasCall]->(b)
SET r += row.props
```

Before this design, edge MATCH required resolving source/target labels per edge type
via a `_ET_TO_MATCH` lookup table. That table was fragile and incomplete (e.g.
`CatalogModel` was missing → 7 `instanceOf` edges silently dropped). With `:KGNode
{id}` the table is gone entirely.

---

## Denormalization strategy

`denormalize()` stamps three attributes **on every node AND every edge**:

| Attribute | Value | Why |
|-----------|-------|-----|
| `sessionId` | From the `:Session` node | Drop or retrieve an entire session without traversing edges |
| `appId` | Caller-supplied (`"trip-planner"`, …) | Multiple apps share one Neo4j instance without namespace collision |
| `source` | `"mas-lab"` (default) | Data-origin tag for provenance / debugging |

Structural nodes (`Tool`, `LLM`, `Skill`, `Agent`, `Run`) have `appId` but no
`sessionId` — they are shared across all sessions of the same app.

---

## Index catalogue

`ensure_indexes()` (called automatically on every `push`) creates **33 indexes**:

| Group | Count | Cypher pattern | Purpose |
|-------|-------|---------------|---------|
| `KGNode.id` (cross-label) | 1 | `FOR (n:KGNode) ON (n.id)` | Fast `MATCH (n:KGNode {id: …})` for edge endpoints — one index covers all types |
| Per-label `id` | 16 | `FOR (n:AgentCall) ON (n.id)` × 16 labels | Fast `MERGE (n:AgentCall:KGNode {id: …})` insert path |
| Per-label `sessionId` | 16 | `FOR (n:AgentCall) ON (n.sessionId)` × 16 labels | Index-backed session `DROP`/`DUMP` |

**Why three groups?**

- The cross-label `KGNode.id` index resolves edge endpoints in O(log n) without
  knowing source/target type.
- Per-label `id` indexes make `MERGE` on insert a plan-cache index-seek (not a scan).
- Per-label `sessionId` indexes make session-scoped `DROP`/`DUMP` O(log n) per label.

The 16 labels covered: `Session`, `Run`, `Agent`, `AgentCall`, `LLMCall`, `ToolCall`,
`SkillCall`, `ProcessingCall`, `MemoryCall`, `RAGQuery`, `TaskCall`, `MASCall`,
`CallAnnotation`, `State`, `Transition`, `Tool`, `LLM`, `Skill`.

---

## Batch insert (UNWIND approach)

All writes use **parameterized UNWIND** Cypher, never string interpolation:

```cypher
UNWIND $rows AS row
MERGE (n:AgentCall:KGNode {id: row.__id})
SET n += row.__props
```

Benefits:

- **Plan cache reuse** — Neo4j parses and caches the plan once per node type; all
  subsequent batches of the same type are plan-cache hits.
- **One round-trip per batch** — default batch size 200. A 1 000-node KG requires
  ≈5 round-trips for nodes + ≈5 for edges.
- **Automatic retry** — `execute_write` wraps each batch in a managed transaction;
  transient errors (lock contention, leader election) are retried automatically.

One UNWIND statement per label. Nodes are grouped by `node_type` before batching, so
each batch homogeneous — same plan for all rows.

---

## Session lifecycle Cypher patterns

| Operation | Cypher pattern | Index used |
|-----------|---------------|-----------|
| `push` | `MERGE (n:T:KGNode {id: $id}) SET n += $props` | per-label `id` |
| `drop` | `MATCH (n:T {sessionId: $sid}) DETACH DELETE n` (per label) | per-label `sessionId` |
| `update` | drop → push (atomic per step) | both |
| `dump` (JSON) | `MATCH (n:KGNode {sessionId: $sid}) RETURN n` | per-label `sessionId` |
| `dump --cypher` | fetch session nodes + structural nodes, filter orphan annotations | per-label `sessionId` + `KGNode.id` |

`drop` does NOT delete structural nodes (`Tool`, `LLM`, `Skill`, `Agent`, `Run`):
these have no `sessionId` and are shared across all sessions of the same app.

---

## `_OntologyIndex` internals

`_OntologyIndex` is a singleton loaded once at import time (or explicitly via
`_OntologyIndex.load(path)`).

**Loading priority:**

1. `MAS_ONTOLOGY_PATH` env var (testing overrides).
2. `_resolve_ontology_path(None)` → discovers `mas-ontology.ttl` via the
   `mas_ontology` package installed in the current virtualenv.
3. **Hardcoded fallback** — a compact frozenset of well-known classes/properties
   embedded in `_OntologyIndex._FALLBACK_*`. This allows the normalizer to run in
   environments without the `mas_ontology` package (e.g. CI with minimal deps).

**What it indexes:**

| Attribute | Source | Used by |
|-----------|--------|---------|
| `node_types` | `owl:Class` local names from TTL | `validate_kg` node type whitelist |
| `edge_types` | `owl:ObjectProperty` local names | `validate_kg` edge type whitelist |
| `attr_names` | `owl:DatatypeProperty` local names (camelCase) | attribute conformance check |
| `trajectory_types` | `OntologyService.get_subclasses_of(ExecutionElement)` | `block=trajectory` inference |
| `structural_types` | `OntologyService.get_subclasses_of(StructuralElement)` | `block=structural` inference |
| `requirements` | `mas:requirement` annotations | `_RequirementIndex` in `validate_kg` |

**KG-only frozensets** (no TTL counterpart):

```python
_KG_NODE_TYPES  = frozenset({"Run"})
_KG_EDGE_TYPES  = frozenset({"contains", "hasCall"})
```

These are declared inline in `_OntologyIndex` to keep `mas-kg-extension.ttl` as a
documentation artefact rather than a hard runtime dependency.

---

## `normalize_events` internals

Key internal functions (in `steps/normalize_manifold.py`, legacy filename for the canonical `normalize_events` step):

| Function | Responsibility |
|----------|---------------|
| `_pair_spans()` | FIFO matching of `*_start`/`*_end` by `(agent_id, kind_base, tool_name)` key |
| `_annotate_classes()` | Maps span `kind` → ontology class name via `_OntologyIndex` |
| `_extract_execution_layer()` | Builds call nodes with per-class attributes |
| `_extract_trajectory_layer()` | Synthesises `State`, `Transition`, `CallAnnotation` from content hashes |
| `_extract_catalog_layer()` | Builds structural `Tool`, `LLM`, `Skill` index nodes with typed edges |
| `_infer_containment()` | Adds `contains`/`hasCall` edges from timestamp enclosure |
| `denormalize()` | Stamps `sessionId`/`appId`/`source` on every node and edge |

`_extract_catalog_layer()` produces:

- `Tool` nodes for each distinct `toolName`, with `ofToolType` edges from their `ToolCall` instances.
- `LLM` nodes for each distinct `modelName`, with `ofLLMType` edges.
- `Skill` nodes for each distinct `processingName`, with `invokesSkill` edges.

All three carry `masUri` pointing to the canonical ontology class URI and
`block: "structural"`.

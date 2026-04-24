# Skill: Retrieve Environment Memory

**Type**: Cognitive/Memory
**Purpose**: Access sensitive, private environment facts (Topology, Naming, Inventory) without embedding them in the prompt.
**Mechanism**: Tool-Use (RAG or File Search).

## Interface

The agent uses the `file_search` or `read_file` tools restricted to the `skills/environment/` directory to answer context-specific questions.

### Usage Pattern

**User Query**: "Check the boundary routers for the Zurich metro."
**Agent Process**:
1.  **Question**: "What are the boundary routers in Zurich?"
2.  **Memory Lookup**: Search `skills/environment/` for "naming" or "topology".
    *   `read_file(skills/environment/knowledge_topology_naming.md)`
3.  **Fact Retrieval**:
    *   Finds pattern: `ipt-[loc]-[role]...`
    *   Finds fact: `zhh931` = Zurich.
    *   Finds role: `o` = Boundary/Core.
4.  **Action**: Construct regex `ipt-zhh931-o-.*` and search inventory.

## Safety Constraints
- **Read-Only**: The agent cannot modify Environment Memory during a standard run (only via "Learning" mode).
- **Isolation**: Environment Memory is never sent to the LLM model *during training* or *fine-tuning*, only injected into the Context Window at runtime.

## Benefits
- **Token Efficiency**: massive topology files stay on disk, only relevant facts are loaded.
- **Privacy**: High-sensitivity data (IPs, location codes) is not baked into the model weights or shared system prompts.

# Aether MAS Skill Library

This directory contains the procedural memory (Skills) for the Aether Agents.

## Structure

The skill library is organized by **Domain** and **Sub-domain** to ensure modularity and replaceability.

```
skills/
├── database/           # Data access skills (Decoupled from logic)
│   ├── aql/            # ArangoDB specific implementations
│   └── neo4j/          # (Future) Neo4j implementations
├── language/           # Language-specific snippets
│   ├── python/
│   └── sql/
├── model/              # Model interaction and evaluation
│   ├── evaluation/     # Benchmarking procedures
│   └── prompting/
└── network/            # Domain-specific logic
    ├── verification/   # Procedures and Checklists for validation
    └── topology/
```

## Skill Types

*   **Procedure**: A step-by-step guide to performing a task (e.g., `procedure_oracle_design.md`).
*   **Checklist**: A list of items to verify or complete (e.g., `checklist_test_levels.md`).
*   **policy**: A set of rules or guidelines (e.g., `policy_verification_standards.md`).
*   **Template**: A reusable text or code pattern (e.g., `skill_query_ipv6_routes.md`).
*   **Skill**: A generic skill definition.

## Versioning

*   **v1**: Legacy skills are archived in `../skills-v1`.
*   **Current**: Active skills are in this directory hierarchy.

## Modularity Principle

Skills should be composed, not monolithic.
*   **Wrong**: A single skill that queries AQL and checks the result logic.
*   **Right**:
    1.  `database/aql/query_routes` (Fetches data)
    2.  `network/verification/check_route_consistency` (Validates logic, independent of DB)

This allows swapping the DB backend without changing the verification logic.

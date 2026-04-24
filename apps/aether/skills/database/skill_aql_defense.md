---
name: "aql_defensive_querying"
description: "Ensures AQL queries are robust against missing data and null values."
version: "1.0.0"
category: "database"
tags: ["aql", "database", "validation", "robustness"]
tool_code: "aether_mas.skills.validation_utils:ValidationUtils.validate_aql_query"
---

# Defensive AQL Querying

This skill enforces defensive coding patterns in ArangoDB Query Language (AQL). It specifically targets null-safety and robust error handling in data manufacturing pipelines.

## Principles

1. **Null Safety**: Always check if an attribute exists before filtering on it.
2. **Type Checking**: Verify data types when performing arithmetic aggregations.
3. **Defensive Filtering**: Use `FILTER doc.attr != null` before `COLLECT`.

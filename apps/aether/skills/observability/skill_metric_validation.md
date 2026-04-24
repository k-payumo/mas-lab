---
name: "metric_definition_validation"
description: "Validates metric definitions to ensure they follow observability standards."
version: "1.0.0"
category: "observability"
tags: ["metrics", "validation", "observability", "standards"]
tool_code: "aether_mas.skills.validation_utils:ValidationUtils.validate_metric_definition"
---

# Metric Definition Validation

This skill ensures that proposed metrics are complete and standardized before being deployed to the observability system.

## Validation Rules

1. **Completeness**: All metrics must have a name, unit, description, and dimensions.
2. **Standard Units**: Units should conform to standard SI or project conventions (ms, count, bytes, percent).
3. **Dimensionality**: Metrics should include relevant dimensions for filtering.

# Skill: Calculate Agent Metrics (Python)

**Category**: Model Evaluation
**Type**: Template
**Language**: Python
**Source**: metrics-schema.md

## Intent
Calculate standard agent performance metrics for network verification tasks.
See `metrics-schema.md` for definitions.

## Inputs
*   `total_queries`: (int)
*   `successful_queries`: (int)
*   `failed_queries`: (int)
*   `redundant_queries`: (int)
*   `total_tool_calls`: (int)
*   `spurious_tool_calls`: (int)
*   `bugs_detected`: (int)
*   `total_scenarios`: (int)

## Template

Function: `metrics_tools.calculate_metrics`

The implementation logic follows the standard agent performance metrics for network verification tasks.
Refer to `src/aether_mas/skills/metrics_tools.py` for the exact calculation.


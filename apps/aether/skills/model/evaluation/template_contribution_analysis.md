# Skill: Agentic Contribution Analysis (Python)

**Category**: Model Evaluation
**Type**: Template
**Language**: Python
**Source**: agent-contributions-5scenarios/prompts/reproduce-analysis-prompt.md

## Intent
Analyze an agent's execution log to quantify its contribution vs baseline verification specs.
Implements the methodology from `agentic-contribution-analysis.md`.

## Inputs
*   `log_file`: Path to `tool_call_debug.log`
*   `verifications_yaml`: Path to baseline `verifications.yaml`
*   `scenario_type`: One of [Traffic Drain, Firewall, ACL, MTU, VLAN]

## Template

Function: `contribution_analysis.analyze_agent_contribution`

The full implementation handles parsing logs and categorizing coverage against baseline specs.
See `src/aether_mas/skills/contribution_analysis.py`.



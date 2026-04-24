# Checklist: Network Verification Gap Analysis (Agent vs Static)

**Category**: Agent Evaluation
**Type**: Procedural Skill
**Source**: agent-contributions-5scenarios/all-verification-analysis.md

## Purpose
Identify gaps between manual verification specs (Static CI/CD) and agent capabilities to improve test coverage.

## 1. Intent Validation (Does it work?)
*   [ ] **Primary Goal**: Does the change achieve its stated objective? (e.g., "Drain core1")
*   [ ] **Constraint Validation**: Are key constraints respected? (e.g., "Zero packet loss")
*   [ ] **Static Gap**: Manual tests often assume happy path. Agent checks edge cases.

## 2. Side-Effect Detection (What broke?)
*   [ ] **Differential Reachability**: Did connectivity change for unrelated flows? (Agent Strength)
*   [ ] **Service Health**: Are *other* critical services impacted? (e.g., "crmapp-server-01 unreachable")
*   [ ] **Static Gap**: Manual tests rarely exhaustive on side effects (30% vs 85%).

## 3. Protocol State (Is it stable?)
*   [ ] **BGP/OSPF Sessions**: Are sessions established/stable? (Agent Weakness currently)
*   [ ] **Routing Table**: Are unexpected routes present?
*   [ ] **Static Gap**: Manual tests check specific routes, fail to see global anomalies.

## 4. Remediation
*   [ ] **Hybrid Deployment**: Use manual specs for baseline intent.
*   [ ] **Agent Augmentation**: Use agent for side-effect discovery.
*   [ ] **Feedback Loop**: Agent discoveries should become new manual tests.

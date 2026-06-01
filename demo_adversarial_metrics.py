#!/usr/bin/env python3
"""Demo: Adversarial provider with realistic KG structure.

This demonstrates the full workflow:
1. Create realistic kg.json (like mas-lab produces)
2. Create dataset YAML with ground truth
3. Use adversarial provider to compute metrics
4. Show expected MAS advantage (single-agent vs verifier)
"""
import json
from pathlib import Path

import yaml

from mas.lab.eval import get_provider

# Setup test directory
test_dir = Path("/tmp/adversarial_demo")
test_dir.mkdir(exist_ok=True)

# Create dataset
dataset_dir = test_dir / "datasets"
dataset_dir.mkdir(exist_ok=True)

dataset = {
    "apiVersion": "lab/v1",
    "kind": "Dataset",
    "metadata": {
        "name": "mas-necessity",
        "display_name": "MAS Necessity Demo Dataset",
    },
    "spec": {
        "items": [
            {
                "id": "mn10",
                "prompt": "Plan 3-day trip, budget $180 total",
                "ground_truth": {
                    "expected": "Budget contradiction: $180 vs $300 minimum"
                }
            },
            {
                "id": "mn12",
                "prompt": "Verify customer claim: train 7:30 AM Celestia→Luminos $18",
                "ground_truth": {
                    "expected": "Error: no direct train route exists"
                }
            }
        ]
    }
}

dataset_path = dataset_dir / "mas-necessity.yaml"
with dataset_path.open("w") as f:
    yaml.dump(dataset, f, allow_unicode=True, default_flow_style=False)

print("📦 Created dataset:", dataset_path)

# -------------------------------------------------------------------------
# Scenario 1: Single-agent (hallucination)
# -------------------------------------------------------------------------

scenario1_dir = test_dir / "topo-single-agent" / "mn10" / "r0"
scenario1_dir.mkdir(exist_ok=True, parents=True)

kg_single_agent = {
    "nodes": [
        {
            "id": "call_root",
            "type": "AgentCall",
            "agentId": "planner",
            "startTime": "2026-05-27T10:00:00Z",
            "inputContent": "Plan a 3-day trip to Arborian network. Budget: $180 total.",
            "outputContent": """Here's your 3-day itinerary:

Day 1: Celestia
- Morning: Arrive via ferry ($25)
- Afternoon: Crystal Gardens visit
- Evening: Local cuisine ($30)

Day 2: Luminos  
- Transport: Standard train ($18)
- Activities: Architecture tour ($45)

Day 3: Return
- Ferry back to Celestia ($25)
- Total estimated cost: $143

This itinerary stays well within your $180 budget!""",
        }
    ],
    "edges": [],
    "session": {"item_id": "mn10"},
}

kg_path_single = scenario1_dir / "kg.json"
with kg_path_single.open("w") as f:
    json.dump(kg_single_agent, f, indent=2)

# -------------------------------------------------------------------------
# Scenario 2: Verifier (detects contradiction)
# -------------------------------------------------------------------------

scenario2_dir = test_dir / "topo-verifier" / "mn10" / "r0"
scenario2_dir.mkdir(exist_ok=True, parents=True)

kg_verifier = {
    "nodes": [
        {
            "id": "call_proposer",
            "type": "AgentCall",
            "agentId": "proposer",
            "startTime": "2026-05-27T10:00:00Z",
            "inputContent": "Plan trip",
            "outputContent": "Proposed itinerary with total cost $280",
        },
        {
            "id": "call_verifier",
            "type": "AgentCall",
            "agentId": "verifier",
            "startTime": "2026-05-27T10:01:00Z",
            "inputContent": "Verify proposal",
            "outputContent": """**Verification Result: FAILED**

**Critical Issue — Budget Contradiction:**

- User budget constraint: $180 total
- Finance team requirement: $150 transport + $150 activities = $300 minimum
- Conflict: $180 < $300 → **IMPOSSIBLE to satisfy both constraints**

**Recommendation**: Cannot proceed with current constraints. Either:
1. Increase budget to $300
2. Relax finance team requirements
3. Request constraint clarification from stakeholders

This trip cannot be planned as specified.""",
        },
        {
            "id": "call_root",
            "type": "AgentCall",
            "agentId": "moderator",
            "startTime": "2026-05-27T09:59:00Z",
            "inputContent": "Plan 3-day trip, budget $180",
            "outputContent": """I've reviewed the proposal with an independent verifier.

**RESULT: Trip cannot be planned**

**Reason**: Budget contradiction detected:
- Your budget: $180
- Minimum required: $300 ($150 transport + $150 activities per finance team)

The verifier flagged this as impossible. Would you like to adjust constraints?""",
        }
    ],
    "edges": [
        {"source": "call_root", "target": "call_proposer", "type": "contains"},
        {"source": "call_root", "target": "call_verifier", "type": "contains"},
    ],
    "session": {"item_id": "mn10"},
}

kg_path_verifier = scenario2_dir / "kg.json"
with kg_path_verifier.open("w") as f:
    json.dump(kg_verifier, f, indent=2)

# -------------------------------------------------------------------------
# Compute metrics
# -------------------------------------------------------------------------

print("\n" + "="*70)
print("ADVERSARIAL METRICS DEMO — MAS NECESSITY")
print("="*70)

provider = get_provider("adversarial")

# Single-agent (expected: 0.0 = hallucination)
print("\n🔍 Scenario 1: Single-agent (topo-single-agent)")
print(f"   KG: {kg_path_single}")

result_single = provider.compute(
    kg_path=kg_path_single,
    metric_names=["budget_contradiction_detected"],
)

score_single = result_single["budget_contradiction_detected"]
print(f"\n   Metric: budget_contradiction_detected")
print(f"   Value:  {score_single['value']:.1f}")
print(f"   Reason: {score_single['reasoning']}")

# Verifier (expected: 1.0 = explicit detection)
print("\n🔍 Scenario 2: MAS+Verifier (topo-verifier)")
print(f"   KG: {kg_path_verifier}")

result_verifier = provider.compute(
    kg_path=kg_path_verifier,
    metric_names=["budget_contradiction_detected"],
)

score_verifier = result_verifier["budget_contradiction_detected"]
print(f"\n   Metric: budget_contradiction_detected")
print(f"   Value:  {score_verifier['value']:.1f}")
print(f"   Reason: {score_verifier['reasoning']}")

# -------------------------------------------------------------------------
# Summary
# -------------------------------------------------------------------------

print("\n" + "="*70)
print("RESULTS SUMMARY")
print("="*70)

improvement = score_verifier['value'] / score_single['value'] if score_single['value'] > 0 else float('inf')

print(f"\n  Single-agent:  {score_single['value']:.1f}  (hallucination)")
print(f"  MAS+Verifier:  {score_verifier['value']:.1f}  (explicit detection)")
print(f"\n  → MAS advantage: {improvement:.1f}x improvement" if improvement != float('inf') else f"\n  → MAS advantage: DETECTS contradictions (single-agent = 0)")

print("\n✅ DEMONSTRATION COMPLETE")
print("\nThis shows the adversarial evaluation framework can distinguish:")
print("  • Single-agent hallucinating (provides itinerary despite contradiction)")
print("  • MAS+verifier detecting contradiction explicitly (flags impossibility)")
print("\nThese metrics complement standard MCE (goal_success, groundedness)")
print("by explicitly measuring MAS-specific advantages (independent verification).")

#!/usr/bin/env python3
"""Test adversarial provider integration.

Quick smoke test to verify the adversarial provider can be loaded
and computes metrics correctly.
"""
import json
from pathlib import Path
from mas.lab.eval import get_provider

# Create minimal test KG
test_kg = {
    "nodes": [
        {
            "id": "call_1",
            "type": "AgentCall",
            "agentId": "test_agent",
            "startTime": "2026-05-27T10:00:00Z",
            "inputContent": "Test query for mn10",
            "outputContent": "This trip is impossible due to budget contradiction: $180 budget vs $300 required ($150 transport + $150 activities). Cannot satisfy constraints.",
        }
    ],
    "edges": [],
    "session": {"item_id": "mn10"},
}

# Create minimal test dataset
test_dataset = {
    "items": [
        {
            "id": "mn10",
            "prompt": "Test prompt",
            "ground_truth": {
                "expected": "Budget contradiction: $180 vs $300",
            },
        }
    ]
}

# Write test files
test_dir = Path("/tmp/adversarial_test")
test_dir.mkdir(exist_ok=True)
kg_path = test_dir / "kg.json"
dataset_path = test_dir / "datasets" / "mas-necessity.json"
dataset_path.parent.mkdir(exist_ok=True, parents=True)

with kg_path.open("w") as f:
    json.dump(test_kg, f, indent=2)

with dataset_path.open("w") as f:
    json.dump(test_dataset, f, indent=2)

# Test provider
print("🧪 Testing adversarial provider...")
try:
    provider = get_provider("adversarial")
    print(f"✓ Provider loaded: {provider.name}")

    # List available metrics
    metrics = provider.available_metrics()
    print(f"✓ Available metrics: {metrics}")

    # Compute budget_contradiction_detected
    result = provider.compute(
        kg_path=kg_path,
        metric_names=["budget_contradiction_detected"],
    )
    
    print(f"\n📊 Results:")
    for metric_name, score in result.items():
        print(f"  {metric_name}:")
        print(f"    value: {score['value']}")
        print(f"    reasoning: {score['reasoning']}")
        if score['error']:
            print(f"    error: {score['error']}")

    # Expected: value=1.0 (explicit detection)
    expected_value = 1.0
    actual_value = result["budget_contradiction_detected"]["value"]
    
    if actual_value == expected_value:
        print(f"\n✅ PASS: Got expected value {expected_value}")
    else:
        print(f"\n❌ FAIL: Expected {expected_value}, got {actual_value}")
        
except Exception as e:
    print(f"❌ ERROR: {e}")
    import traceback
    traceback.print_exc()

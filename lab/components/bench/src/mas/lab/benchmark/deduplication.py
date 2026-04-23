"""Test deduplication and hashing for benchmark experiments.

A Test is uniquely identified by:
- Base agent manifest (or its content hash)
- Scenario overlay (or its content hash)
- Dataset item prompt (exact string)

Multiple scenarios can reference the same test - it should execute only once.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class TestID:
    """Unique identifier for a test configuration."""
    
    base_manifest_hash: str
    overlay_manifest_hash: str
    prompt_hash: str
    
    @classmethod
    def from_scenario(cls, scenario: Dict[str, Any]) -> "TestID":
        """Create TestID from scenario dict.
        
        Args:
            scenario: Scenario with base_manifest, overlay_manifest, dataset_item
        
        Returns:
            TestID for this test configuration
        """
        # Hash base manifest path (or content if we want deep comparison)
        base_path = scenario["base_manifest"]
        base_hash = hashlib.sha256(base_path.encode()).hexdigest()[:16]
        
        # Hash overlay manifest path
        overlay_path = scenario.get("overlay_manifest", "")
        overlay_hash = hashlib.sha256(str(overlay_path or "").encode()).hexdigest()[:16]
        
        # Hash prompt text
        item = scenario["dataset_item"]
        prompt = item.prompt if hasattr(item, "prompt") else item.get("prompt", "")
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        
        return cls(
            base_manifest_hash=base_hash,
            overlay_manifest_hash=overlay_hash,
            prompt_hash=prompt_hash
        )
    
    def to_string(self) -> str:
        """Convert to string identifier."""
        return f"{self.base_manifest_hash[:8]}_{self.overlay_manifest_hash[:8]}_{self.prompt_hash[:8]}"
    
    def __str__(self) -> str:
        return self.to_string()
    
    def __hash__(self) -> int:
        return hash((self.base_manifest_hash, self.overlay_manifest_hash, self.prompt_hash))


class TestDeduplicator:
    """Deduplicate tests across scenarios."""
    
    def __init__(self):
        """Initialize deduplicator."""
        self.test_registry: Dict[TestID, List[Dict[str, Any]]] = {}
        self.scenario_to_tests: Dict[str, List[TestID]] = {}
    
    def register_scenarios(self, scenarios: List[Dict[str, Any]]) -> Dict[TestID, List[Dict[str, Any]]]:
        """Register scenarios and return deduplicated tests.
        
        Args:
            scenarios: List of scenario dicts from experiment
        
        Returns:
            Dict mapping TestID to list of scenarios that need it
        """
        for scenario in scenarios:
            test_id = TestID.from_scenario(scenario)
            
            # Register test
            if test_id not in self.test_registry:
                self.test_registry[test_id] = []
            
            self.test_registry[test_id].append(scenario)
            
            # Track by scenario name
            scenario_name = scenario.get("scenario", "unknown")
            if scenario_name not in self.scenario_to_tests:
                self.scenario_to_tests[scenario_name] = []
            
            if test_id not in self.scenario_to_tests[scenario_name]:
                self.scenario_to_tests[scenario_name].append(test_id)
        
        return self.test_registry
    
    def get_unique_tests(self) -> List[TestID]:
        """Get list of unique tests to execute."""
        return list(self.test_registry.keys())
    
    def get_scenarios_for_test(self, test_id: TestID) -> List[Dict[str, Any]]:
        """Get all scenarios that need results from this test."""
        return self.test_registry.get(test_id, [])
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get deduplication statistics.
        
        Returns:
            Dict with total scenarios, unique tests, deduplication ratio
        """
        total_scenarios = sum(len(scenarios) for scenarios in self.test_registry.values())
        unique_tests = len(self.test_registry)
        
        return {
            "total_scenario_slots": total_scenarios,
            "unique_tests": unique_tests,
            "deduplication_ratio": total_scenarios / unique_tests if unique_tests > 0 else 1.0,
            "scenarios_saved": total_scenarios - unique_tests
        }


def deep_hash_file(file_path: Path) -> str:
    """Hash file contents for deep comparison.
    
    Args:
        file_path: Path to file
    
    Returns:
        SHA256 hash of file contents
    """
    if not file_path.exists():
        return hashlib.sha256(b"").hexdigest()[:16]
    
    with open(file_path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]


def hash_test_config(
    base_manifest: str,
    overlay_manifest: Optional[str],
    prompt: str,
    deep: bool = False
) -> str:
    """Create hash of test configuration.
    
    Args:
        base_manifest: Path to base agent manifest
        overlay_manifest: Optional path to scenario overlay
        prompt: Dataset item prompt text
        deep: If True, hash file contents; if False, hash paths
    
    Returns:
        Short hash string identifying this test
    """
    if deep:
        base_hash = deep_hash_file(Path(base_manifest))
        overlay_hash = deep_hash_file(Path(overlay_manifest)) if overlay_manifest else ""
    else:
        base_hash = hashlib.sha256(base_manifest.encode()).hexdigest()[:16]
        overlay_hash = hashlib.sha256((overlay_manifest or "").encode()).hexdigest()[:16]
    
    prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
    
    combined = f"{base_hash}:{overlay_hash}:{prompt_hash}"
    return hashlib.sha256(combined.encode()).hexdigest()[:16]

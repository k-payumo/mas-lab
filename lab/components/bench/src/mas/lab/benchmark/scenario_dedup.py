"""Scenario deduplication for benchmark execution.

Manages test deduplication across multiple scenarios, ensuring each unique test
runs only once while results are replicated to all scenario slots sharing that test.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Any, Tuple
import logging

from mas.lab.benchmark.deduplication import TestDeduplicator, TestID

logger = logging.getLogger(__name__)


@dataclass
class ScenarioSlot:
    """A scenario slot represents one run in the experiment matrix.
    
    Slot = scenario_name × scenario × flavour × dataset_item × run_id
    
    Multiple slots can map to the same Test ID if they share the same:
    - base_manifest
    - overlay_manifest
    - prompt (from dataset_item)
    """
    
    scenario_name: str
    scenario: str
    flavour: str
    dataset_item: Any
    run_id: int
    
    # Configuration for execution
    scenario_config: Dict[str, Any]
    flavour_config: Dict[str, Any]
    base_manifest: str
    overlay_manifest: str
    
    @property
    def slot_id(self) -> str:
        """Unique identifier for this slot."""
        return f"{self.scenario_name}/{self.scenario}/{self.flavour}/{self.dataset_item.id}/run{self.run_id}"
    
    def to_scenario_dict(self) -> Dict[str, Any]:
        """Convert to scenario dict for execution."""
        return {
            "scenario_name": self.scenario_name,
            "scenario": self.scenario,
            "flavour": self.flavour,
            "dataset_item": self.dataset_item,
            "run_id": self.run_id,
            "scenario_config": self.scenario_config,
            "flavour_config": self.flavour_config,
            "base_manifest": self.base_manifest,
            "overlay_manifest": self.overlay_manifest,
        }


@dataclass
class TestExecution:
    """Represents a unique test to execute.
    
    One test can be shared by multiple slots.
    """
    
    test_id: TestID
    """Unique test identifier."""
    
    slots: List[ScenarioSlot] = field(default_factory=list)
    """All slots that share this test."""
    
    result: Dict[str, Any] = field(default_factory=dict)
    """Cached result from execution."""
    
    executed: bool = False
    """Whether this test has been executed."""
    
    @property
    def reference_slot(self) -> ScenarioSlot:
        """Get the first slot as reference for execution."""
        if not self.slots:
            raise ValueError("No slots registered for this test")
        return self.slots[0]
    
    def replicate_result(self) -> List[Tuple[str, Dict[str, Any]]]:
        """Replicate result to all slots.
        
        Returns:
            List of (slot_id, result) tuples
        """
        if not self.executed:
            raise ValueError("Cannot replicate result before execution")
        
        replicated = []
        for slot in self.slots:
            # Clone result and update slot-specific fields
            slot_result = self.result.copy()
            slot_result["scenario_name"] = slot.scenario_name
            slot_result["scenario"] = slot.scenario
            slot_result["flavour"] = slot.flavour
            slot_result["dataset_id"] = slot.dataset_item.id
            slot_result["run_id"] = slot.run_id
            
            replicated.append((slot.slot_id, slot_result))
        
        return replicated


class ScenarioDedupManager:
    """Manages scenario deduplication for benchmark runs.
    
    Workflow:
    1. Register all scenario slots
    2. Group slots by unique test IDs
    3. Execute each unique test once
    4. Replicate results to all slots
    """
    
    def __init__(self):
        self.deduplicator = TestDeduplicator()
        self.tests: Dict[TestID, TestExecution] = {}
        self.slots: List[ScenarioSlot] = []
    
    def register_slots(self, scenario_dicts: List[Dict[str, Any]]) -> None:
        """Register all scenario slots for deduplication.
        
        Args:
            scenario_dicts: List of scenario specifications from generate_scenarios()
        """
        logger.info(f"Registering {len(scenario_dicts)} scenario slots")
        
        # Convert dicts to slots
        for scenario_dict in scenario_dicts:
            slot = ScenarioSlot(
                scenario_name=scenario_dict["scenario_name"],
                scenario=scenario_dict["scenario"],
                flavour=scenario_dict["flavour"],
                dataset_item=scenario_dict["dataset_item"],
                run_id=scenario_dict["run_id"],
                scenario_config=scenario_dict["scenario_config"],
                flavour_config=scenario_dict["flavour_config"],
                base_manifest=scenario_dict["base_manifest"],
                overlay_manifest=scenario_dict["overlay_manifest"],
            )
            self.slots.append(slot)
        
        # Register with deduplicator
        self.deduplicator.register_scenarios(scenario_dicts)
        
        # Group slots by test ID
        unique_tests = self.deduplicator.get_unique_tests()
        logger.info(f"Identified {len(unique_tests)} unique tests")
        
        for test_id in unique_tests:
            self.tests[test_id] = TestExecution(test_id=test_id)
        
        # Map each slot to its test
        for slot in self.slots:
            test_id = TestID.from_scenario(slot.to_scenario_dict())
            if test_id not in self.tests:
                raise ValueError(f"Test ID {test_id} not found in unique tests")
            self.tests[test_id].slots.append(slot)
        
        # Log deduplication statistics
        stats = self.deduplicator.get_statistics()
        logger.info(f"Deduplication ratio: {stats['dedup_ratio']*100:.1f}%")
        logger.info(f"Total slots: {stats['total_scenarios']}")
        logger.info(f"Unique tests: {stats['unique_tests']}")
        logger.info(f"Slots saved: {stats['scenarios_saved']}")
    
    def get_unique_tests_to_execute(self) -> List[TestExecution]:
        """Get list of unique tests to execute.
        
        Returns:
            List of TestExecution objects
        """
        return list(self.tests.values())
    
    def get_total_slot_count(self) -> int:
        """Get total number of scenario slots (including duplicates)."""
        return len(self.slots)
    
    def get_unique_test_count(self) -> int:
        """Get number of unique tests to execute."""
        return len(self.tests)
    
    def mark_executed(self, test_id: TestID, result: Dict[str, Any]) -> None:
        """Mark a test as executed and store its result.
        
        Args:
            test_id: Test identifier
            result: Execution result
        """
        if test_id not in self.tests:
            raise ValueError(f"Unknown test ID: {test_id}")
        
        test = self.tests[test_id]
        test.result = result
        test.executed = True
    
    def replicate_all_results(self) -> Dict[str, Dict[str, Any]]:
        """Replicate all test results to their slots.
        
        Returns:
            Dict mapping slot_id to result
        """
        all_results = {}
        
        for test in self.tests.values():
            if not test.executed:
                logger.warning(f"Test {test.test_id} not executed, skipping replication")
                continue
            
            replicated = test.replicate_result()
            for slot_id, result in replicated:
                all_results[slot_id] = result
        
        logger.info(f"Replicated {len(self.tests)} test results to {len(all_results)} slots")
        return all_results
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get deduplication statistics.
        
        Returns:
            Statistics dict
        """
        executed_count = sum(1 for t in self.tests.values() if t.executed)
        
        return {
            "total_slots": self.get_total_slot_count(),
            "unique_tests": self.get_unique_test_count(),
            "tests_executed": executed_count,
            "slots_saved": self.get_total_slot_count() - self.get_unique_test_count(),
            "dedup_ratio": 1.0 - (self.get_unique_test_count() / self.get_total_slot_count()),
        }

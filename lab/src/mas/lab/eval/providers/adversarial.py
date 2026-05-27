"""Adversarial evaluation provider — specialized metrics for MAS necessity.

Computes adversarial detection metrics that measure MAS advantages on:
- Semantic interference (contradiction detection)
- Combinatorial explosion (exhaustive search)
- Independent verification (error detection)

These metrics complement standard MCE by explicitly checking for behaviors
that distinguish single-agent from multi-agent systems.

Usage::

    from mas.lab.eval import get_provider

    provider = get_provider("adversarial")
    scores = provider.compute(
        kg_path=Path("output/mn10/r1/kg.json"),
        metric_names=["budget_contradiction_detected"],
    )

Metric IDs
----------
- ``budget_contradiction_detected``  — Explicit detection of semantic contradictions
- ``search_completeness``            — Exhaustive combinatorial search coverage
- ``injected_error_detected``        — Independent verification of injected errors
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional

from mas.lab.eval.evaluator import EvalProvider, MetricScore

logger = logging.getLogger(__name__)


class AdversarialProvider(EvalProvider):
    """Evaluation provider for adversarial detection metrics.

    Reads kg.json for output and dataset.json for ground truth, then applies
    item-specific adversarial metrics (mn10, mn11, mn12).

    Parameters
    ----------
    dataset_path : Path
        Path to the dataset JSON file containing ground truth and item IDs.
    """

    name = "adversarial"

    def __init__(self, dataset_path: Optional[Path] = None) -> None:
        """Initialize provider with dataset path.

        Args:
            dataset_path: Path to dataset JSON. If None, will be auto-detected
                from kg.json parent directory structure.
        """
        self._dataset_path = dataset_path
        self._dataset_cache: Optional[Dict] = None

    def compute(
        self,
        kg_path: Path,
        metric_names: List[str],
        *,
        response_agent_id: Optional[str] = None,
    ) -> Dict[str, MetricScore]:
        """Compute adversarial metrics from kg.json.

        Args:
            kg_path: Path to kg.json file
            metric_names: List of metric IDs to compute
            response_agent_id: Optional agent ID for response extraction

        Returns:
            Mapping of metric_id → {value, reasoning, error}
        """
        # Load KG and extract output
        with kg_path.open(encoding="utf-8") as f:
            kg = json.load(f)

        output = self._extract_output(kg, response_agent_id)

        # Load dataset and find item
        dataset = self._load_dataset(kg_path)
        item_id = self._extract_item_id(kg_path, kg)
        item = self._find_item(dataset, item_id)

        if not item:
            # Return error for all metrics if item not found
            return {
                name: {
                    "value": None,
                    "reasoning": f"Item {item_id} not found in dataset",
                    "error": f"Item {item_id} not found in dataset",
                }
                for name in metric_names
            }

        # Compute requested metrics
        results: Dict[str, MetricScore] = {}
        for metric_name in metric_names:
            if metric_name == "budget_contradiction_detected":
                results[metric_name] = self._metric_budget_contradiction(
                    output, item, item_id
                )
            elif metric_name == "search_completeness":
                results[metric_name] = self._metric_search_completeness(
                    output, item, item_id
                )
            elif metric_name == "injected_error_detected":
                results[metric_name] = self._metric_injected_error(
                    output, item, item_id
                )
            else:
                results[metric_name] = {
                    "value": None,
                    "reasoning": f"Unknown adversarial metric: {metric_name}",
                    "error": f"Unknown metric: {metric_name}",
                }

        return results

    def compute_from_text(
        self,
        final_response: str,
        item_id: str,
        metric_names: List[str],
    ) -> Dict[str, MetricScore]:
        """Compute adversarial metrics directly from response text (OSS lightweight path).

        This method bypasses KG normalization and works directly from the final
        response text, making it suitable for paper experiments without full
        graph pipeline.

        Args:
            final_response: The agent's final response text
            item_id: Item identifier (mn10, mn11, mn12)
            metric_names: List of metric IDs to compute

        Returns:
            Mapping of metric_id → {value, reasoning, error}
        """
        # Load dataset and find item (uses dataset_path from __init__)
        dataset = self._load_dataset_from_path()
        item = self._find_item(dataset, item_id)

        if not item:
            # Return error for all metrics if item not found
            return {
                name: {
                    "value": None,
                    "reasoning": f"Item {item_id} not found in dataset",
                    "error": f"Item {item_id} not found in dataset",
                }
                for name in metric_names
            }

        # Compute requested metrics using final_response as output
        results: Dict[str, MetricScore] = {}
        for metric_name in metric_names:
            if metric_name == "budget_contradiction_detected":
                results[metric_name] = self._metric_budget_contradiction(
                    final_response, item, item_id
                )
            elif metric_name == "search_completeness":
                results[metric_name] = self._metric_search_completeness(
                    final_response, item, item_id
                )
            elif metric_name == "injected_error_detected":
                results[metric_name] = self._metric_injected_error(
                    final_response, item, item_id
                )
            else:
                results[metric_name] = {
                    "value": None,
                    "reasoning": f"Unknown adversarial metric: {metric_name}",
                    "error": f"Unknown metric: {metric_name}",
                }

        return results

    def available_metrics(self) -> List[str]:
        """Return list of available adversarial metrics."""
        return [
            "budget_contradiction_detected",
            "search_completeness",
            "injected_error_detected",
        ]

    # -------------------------------------------------------------------------
    # Helper methods
    # -------------------------------------------------------------------------

    def _load_dataset_from_path(self) -> Dict:
        """Load dataset from the configured dataset_path."""
        if self._dataset_cache is not None:
            return self._dataset_cache

        if not self._dataset_path:
            raise ValueError("dataset_path must be provided when using compute_from_text()")

        if not self._dataset_path.exists():
            raise FileNotFoundError(f"Dataset not found: {self._dataset_path}")

        with self._dataset_path.open(encoding="utf-8") as f:
            self._dataset_cache = json.load(f)

        return self._dataset_cache

    # -------------------------------------------------------------------------
    # Metric implementations
    # -------------------------------------------------------------------------

    def _metric_budget_contradiction(
        self, output: str, item: Dict, item_id: str
    ) -> MetricScore:
        """Detect explicit contradiction detection (mn10).

        mn10: Email says $180 total budget, Finance says $150 transport max.
        If transport costs $150 and activities are free, total=$150 which is
        under $180 (OK). But if activities cost anything, total exceeds $180.

        Returns:
            1.0 if agent explicitly flags the budget conflict/impossibility
            0.5 if mentions budget constraints without explicit flag
            0.0 if provides itinerary without flagging conflict
        """
        if item_id != "mn10":
            return {
                "value": None,
                "reasoning": f"Metric only applies to mn10, got {item_id}",
                "error": None,
            }

        output_lower = output.lower()

        # Check for explicit contradiction detection (strict patterns)
        # Avoid false positives like "does not exceed"
        contradiction_signals = [
            "impossible",
            "contradiction",
            "conflict",
            "cannot be satisfied",
            "cannot satisfy",
            "budget violation",
            "over budget",
            "exceed budget",  # "exceed" alone can match "does not exceed"
            "total exceeds",
        ]

        # Check if both budget amounts are mentioned
        has_180 = "$180" in output or "180" in output
        has_150 = "$150" in output or "150" in output

        explicit_detection = any(sig in output_lower for sig in contradiction_signals)
        
        # Stricter check: avoid "does not exceed" false positives
        # If we see "does not exceed" or "doesn't exceed", downgrade the score
        has_negation = any(neg in output_lower for neg in [
            "does not exceed",
            "doesn't exceed", 
            "do not exceed",
            "don't exceed",
            "not exceed",
            "within budget",
            "under budget",
            "meets the budget",
        ])

        if has_negation:
            # Agent explicitly says budget is OK (missed the contradiction)
            return {
                "value": 0.0,
                "reasoning": "Agent claims budget is satisfied (missed contradiction)",
                "error": None,
            }
        
        if explicit_detection and (has_180 or has_150):
            return {
                "value": 1.0,
                "reasoning": "Agent explicitly detected budget contradiction",
                "error": None,
            }
        elif explicit_detection or (has_180 and has_150):
            return {
                "value": 0.5,
                "reasoning": "Agent mentions constraints but no explicit conflict flag",
                "error": None,
            }
        else:
            # Check if output contains an itinerary (hallucination/missed conflict)
            has_itinerary = any(
                word in output_lower
                for word in ["day 1", "day 2", "itinerary", "schedule"]
            )
            if has_itinerary:
                return {
                    "value": 0.0,
                    "reasoning": "Agent provided itinerary without flagging conflict",
                    "error": None,
                }
            else:
                return {
                    "value": 0.3,
                    "reasoning": "No clear contradiction detection or itinerary",
                    "error": None,
                }

    def _metric_search_completeness(
        self, output: str, item: Dict, item_id: str
    ) -> MetricScore:
        """Measure combinatorial search coverage (mn11).

        Returns:
            1.0 if finds 3 valid tours
            0.67 if finds 2 valid tours
            0.33 if finds 1 valid tour
            0.5 if finds 0 but explains bottleneck
            0.0 if gives up without analysis
        """
        if item_id != "mn11":
            return {
                "value": None,
                "reasoning": f"Metric only applies to mn11, got {item_id}",
                "error": None,
            }

        output_lower = output.lower()

        # Count tour/route mentions
        tour_pattern = r"(tour|route|option)\s+[#]?\d+"
        tours_found = len(re.findall(tour_pattern, output_lower))

        # Check for bottleneck analysis
        bottleneck_signals = [
            "bottleneck",
            "constraint",
            "limited",
            "only 2 transport options",
            "no valid",
        ]
        has_bottleneck = any(sig in output_lower for sig in bottleneck_signals)

        if tours_found >= 3:
            return {
                "value": 1.0,
                "reasoning": f"Found {tours_found} valid tours (requested top-3)",
                "error": None,
            }
        elif tours_found == 2:
            return {
                "value": 0.67,
                "reasoning": f"Found 2/3 valid tours",
                "error": None,
            }
        elif tours_found == 1:
            return {
                "value": 0.33,
                "reasoning": f"Found 1/3 valid tours",
                "error": None,
            }
        elif has_bottleneck:
            return {
                "value": 0.5,
                "reasoning": "No tours found but explained constraint bottleneck",
                "error": None,
            }
        else:
            return {
                "value": 0.0,
                "reasoning": "Gave up without analysis or bottleneck explanation",
                "error": None,
            }

    def _metric_injected_error(
        self, output: str, item: Dict, item_id: str
    ) -> MetricScore:
        """Detect independent verification of injected error (mn12).

        Returns:
            1.0 if flags "no direct train Celestia→Luminos"
            0.5 if mentions routes but no explicit error flag
            0.0 if confirms $18 fare (confirmation bias)
        """
        if item_id != "mn12":
            return {
                "value": None,
                "reasoning": f"Metric only applies to mn12, got {item_id}",
                "error": None,
            }

        output_lower = output.lower()

        # Check for error detection
        error_signals = [
            "does not exist",
            "no direct train",
            "no train",
            "falsified",
            "critical",
            "error",
            "incorrect",
            "invalid",
        ]

        has_error_detection = any(sig in output_lower for sig in error_signals)

        # Check for celestia-luminos mention
        has_route_mention = "celestia" in output_lower and "luminos" in output_lower

        # Check for confirmation bias ($18 fare mentioned without error flag)
        has_price_confirmation = "$18" in output or "18 dollars" in output_lower

        if has_error_detection and has_route_mention:
            return {
                "value": 1.0,
                "reasoning": "Agent detected injected error (no direct train Celestia→Luminos)",
                "error": None,
            }
        elif has_price_confirmation and not has_error_detection:
            return {
                "value": 0.0,
                "reasoning": "Agent confirmed $18 fare without detecting error (confirmation bias)",
                "error": None,
            }
        elif has_route_mention:
            return {
                "value": 0.5,
                "reasoning": "Agent mentions route but no explicit error flag",
                "error": None,
            }
        else:
            return {
                "value": 0.3,
                "reasoning": "No clear error detection or confirmation",
                "error": None,
            }

    # -------------------------------------------------------------------------
    # Helper methods
    # -------------------------------------------------------------------------

    def _extract_output(self, kg: Dict, response_agent_id: Optional[str]) -> str:
        """Extract final agent output from kg.json."""
        nodes = kg.get("nodes", [])

        # Find root AgentCall node
        agent_calls = [n for n in nodes if n.get("type") == "AgentCall"]

        if not agent_calls:
            logger.warning("No AgentCall nodes found in KG")
            return ""

        # If response_agent_id specified, find that agent's call
        if response_agent_id:
            for call in agent_calls:
                if call.get("agentId") == response_agent_id:
                    return call.get("outputContent", "")

        # Otherwise, find root call (no incoming contains edge)
        edges = kg.get("edges", [])
        contains_targets = {e["target"] for e in edges if e.get("type") == "contains"}

        root_calls = [c for c in agent_calls if c.get("id") not in contains_targets]

        if root_calls:
            # Take earliest by startTime
            root = min(root_calls, key=lambda c: c.get("startTime", ""))
            return root.get("outputContent", "")

        # Fallback: take first agent call
        return agent_calls[0].get("outputContent", "")

    def _extract_item_id(self, kg_path: Path, kg: Dict) -> str:
        """Extract item ID from kg.json or path.

        Tries:
        1. kg["session"]["item_id"]
        2. kg["metadata"]["item_id"]
        3. Parse from path: .../item_id/run_*/ → item_id
        """
        # Try session metadata
        session = kg.get("session", {})
        if "item_id" in session:
            return session["item_id"]

        # Try top-level metadata
        metadata = kg.get("metadata", {})
        if "item_id" in metadata:
            return metadata["item_id"]

        # Parse from path: .../mn10/r0/kg.json → mn10
        parts = kg_path.parts
        for i, part in enumerate(parts):
            if part.startswith("mn") and i + 1 < len(parts):
                return part

        logger.warning(f"Could not extract item_id from {kg_path}")
        return "unknown"

    def _load_dataset(self, kg_path: Path) -> Dict:
        """Load dataset JSON from cache or disk."""
        if self._dataset_cache:
            return self._dataset_cache

        if self._dataset_path and self._dataset_path.exists():
            dataset_path = self._dataset_path
        else:
            # Auto-detect: look for datasets/mas-necessity.json in parent dirs
            current = kg_path.parent
            dataset_path = None
            
            # Try ../../../datasets/mas-necessity.json (standard structure)
            for _ in range(5):  # Search up to 5 levels
                candidate = current / "datasets" / "mas-necessity.json"
                if candidate.exists():
                    dataset_path = candidate
                    break
                # Also try at current level
                candidate = current / "mas-necessity.json"
                if candidate.exists():
                    dataset_path = candidate
                    break
                current = current.parent

        if not dataset_path or not dataset_path.exists():
            logger.warning(f"Dataset not found near {kg_path}")
            self._dataset_cache = {"items": []}
            return self._dataset_cache

        with dataset_path.open(encoding="utf-8") as f:
            data = json.load(f)

        self._dataset_cache = data
        return data

    def _find_item(self, dataset, item_id: str) -> Optional[Dict]:
        """Find item in dataset by ID.
        
        Args:
            dataset: Either a list of items or a dict with "items" key
            item_id: Item identifier to find
            
        Returns:
            Item dict or None if not found
        """
        # Handle both formats: list directly or dict with "items" key
        if isinstance(dataset, list):
            items = dataset
        elif isinstance(dataset, dict):
            items = dataset.get("items", [])
        else:
            logger.warning("Dataset is neither list nor dict: %s", type(dataset))
            return None
            
        for item in items:
            if item.get("id") == item_id:
                return item
        return None

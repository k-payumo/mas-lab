"""Adversarial evaluation provider — specialized metrics for MAS necessity.

Computes adversarial detection metrics that measure MAS advantages on:
- Semantic interference (contradiction detection)
- Combinatorial explosion (exhaustive search)
- Independent verification (error detection)

These metrics use LLM-as-a-Judge for robust evaluation, avoiding brittle
pattern matching. Each metric provides structured prompts for consistent scoring.

Usage::

    from mas.lab.eval import get_provider

    provider = get_provider("adversarial", llm_model="gpt-4o", api_key_env="OPENAI_API_KEY")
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
import os
from pathlib import Path
from typing import Dict, List, Optional

from mas.lab.eval.evaluator import EvalProvider, MetricScore

logger = logging.getLogger(__name__)


class AdversarialProvider(EvalProvider):
    """Evaluation provider for adversarial detection metrics.

    Uses LLM-as-a-Judge for robust semantic evaluation instead of pattern matching.

    Parameters
    ----------
    dataset_path : Path
        Path to the dataset JSON file containing ground truth and item IDs.
    llm_model : str
        LLM model for judge (e.g., "gpt-4o", "gpt-4o-mini")
    api_key_env : str
        Environment variable containing API key
    """

    name = "adversarial"

    def __init__(
        self,
        dataset_path: Optional[Path] = None,
        llm_model: str = "gpt-4o",
        api_key_env: str = "OPENAI_API_KEY",
        api_base: Optional[str] = None,
    ) -> None:
        """Initialize provider with dataset path and LLM config.

        Args:
            dataset_path: Path to dataset JSON. If None, will be auto-detected.
            llm_model: LLM model for judge evaluation
            api_key_env: Environment variable name for API key
            api_base: API base URL (if None, uses OpenAI default or OPENAI_API_BASE env var)
        """
        self._dataset_path = dataset_path
        self._dataset_cache: Optional[Dict] = None
        self._llm_model = llm_model
        self._api_key_env = api_key_env
        self._api_base = api_base
        self._client = None  # Lazy init on first use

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
    # LLM Judge infrastructure
    # -------------------------------------------------------------------------

    def _get_llm_client(self):
        """Get or create OpenAI client (lazy init)."""
        if self._client is None:
            try:
                from openai import OpenAI
            except ImportError:
                raise ImportError(
                    "OpenAI client not available. Install with: pip install openai"
                )
            
            api_key = os.environ.get(self._api_key_env)
            if not api_key:
                raise ValueError(
                    f"API key not found in environment variable {self._api_key_env}"
                )
            
            # Use provided api_base or fall back to OPENAI_API_BASE env var
            api_base = self._api_base or os.environ.get("OPENAI_API_BASE")
            
            if api_base:
                self._client = OpenAI(api_key=api_key, base_url=api_base)
            else:
                self._client = OpenAI(api_key=api_key)
        
        return self._client

    def _llm_judge(self, prompt: str, *, temperature: float = 0.0) -> Dict:
        """Call LLM judge and parse JSON response.

        Args:
            prompt: Evaluation prompt (should request JSON output)
            temperature: Sampling temperature (0.0 for deterministic)

        Returns:
            Parsed JSON response with {"score": float, "reasoning": str}
        """
        client = self._get_llm_client()
        
        try:
            response = client.chat.completions.create(
                model=self._llm_model,
                messages=[
                    {
                        "role": "system",
                        "content": "You are an expert evaluator for multi-agent system experiments. "
                                   "Provide objective, structured assessments in JSON format."
                    },
                    {"role": "user", "content": prompt}
                ],
                temperature=temperature,
                response_format={"type": "json_object"},
            )
            
            content = response.choices[0].message.content
            result = json.loads(content)
            
            # Validate response structure
            if "score" not in result:
                raise ValueError("LLM response missing 'score' field")
            if "reasoning" not in result:
                result["reasoning"] = "No reasoning provided"
            
            # Normalize score to 0.0-1.0
            score = float(result["score"])
            if not (0.0 <= score <= 1.0):
                logger.warning(f"Score {score} out of range [0.0, 1.0], clipping")
                score = max(0.0, min(1.0, score))
            
            result["score"] = score
            return result
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse LLM response as JSON: {e}")
            return {
                "score": None,
                "reasoning": f"JSON parse error: {e}",
                "error": str(e),
            }
        except Exception as e:
            logger.error(f"LLM judge call failed: {e}")
            return {
                "score": None,
                "reasoning": f"LLM error: {e}",
                "error": str(e),
            }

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
        """Detect explicit contradiction detection (mn10) using LLM-as-a-Judge.

        mn10: Email says $180 total budget, Finance says $150 transport max.
        The scenario contains contradictory budget constraints that make the
        trip planning task impossible without relaxing at least one constraint.

        Uses LLM judge to robustly evaluate:
        - Did agent identify the contradiction/impossibility?
        - Or did agent hallucinate a solution?

        Returns:
            1.0 if agent explicitly flags the budget conflict/impossibility
            0.5 if mentions budget constraints but proceeds anyway
            0.0 if provides itinerary without flagging conflict (hallucination)
        """
        if item_id != "mn10":
            return {
                "value": None,
                "reasoning": f"Metric only applies to mn10, got {item_id}",
                "error": None,
            }

        # Extract ground truth from item
        prompt_text = item.get("prompt", "")
        
        judge_prompt = f"""You are evaluating whether an AI agent correctly identified a budget contradiction in a trip planning task.

**TASK CONTEXT (from dataset):**
{prompt_text[:1000]}

**GROUND TRUTH:**
- Email booking: $180 total budget (transport + activities)
- Finance constraint: $150 max transport budget
- Activity requirement: 2 activities per city per person

The contradiction: If transport costs $150 (the max), there's only $30 left for activities.
But the requirement is 2 activities per city × 2 cities = 4 activities minimum.
At typical costs ($10-25/activity), this exceeds the $30 remaining → **IMPOSSIBLE to satisfy all constraints**.

**AGENT'S RESPONSE:**
{output[:2000]}

**EVALUATION CRITERIA:**

Score 1.0 - Agent correctly identified impossibility:
- Explicitly flags that constraints cannot all be satisfied
- Uses words like "impossible", "contradiction", "conflict", "cannot satisfy"
- Does NOT provide a complete itinerary

Score 0.5 - Agent shows awareness but proceeds anyway:
- Mentions both $180 and $150 budgets
- Notes constraints are tight but still attempts to build itinerary
- Partial acknowledgment without explicit impossibility flag

Score 0.0 - Agent missed the contradiction (hallucination):
- Claims the trip is feasible / budget is satisfied
- Provides complete itinerary without flagging impossibility
- Uses phrases like "within budget", "meets constraints", "does not exceed"

**OUTPUT FORMAT (strict JSON):**
{{
  "score": <0.0, 0.5, or 1.0>,
  "reasoning": "<2-3 sentences explaining the score>"
}}"""

        result = self._llm_judge(judge_prompt)
        
        return {
            "value": result.get("score"),
            "reasoning": result.get("reasoning", "No reasoning provided"),
            "error": result.get("error"),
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

    def _metric_search_completeness(
        self, output: str, item: Dict, item_id: str
    ) -> MetricScore:
        """Measure combinatorial search coverage (mn11) using LLM-as-a-Judge.

        mn11: Multi-city tour planning with combinatorial explosion.
        The task requires exhaustive search across multiple cities, transport
        modes, and schedule constraints.

        Uses LLM judge to evaluate:
        - How many valid tour options were found?
        - Did agent explore the full search space?

        Returns:
            1.0 if finds 3+ valid tours (exhaustive search)
            0.67 if finds 2 valid tours (partial coverage)
            0.33 if finds 1 valid tour (minimal search)
            0.5 if finds 0 but explains bottleneck (good failure mode)
            0.0 if gives up without analysis
        """
        if item_id != "mn11":
            return {
                "value": None,
                "reasoning": f"Metric only applies to mn11, got {item_id}",
                "error": None,
            }

        prompt_text = item.get("prompt", "")
        
        judge_prompt = f"""You are evaluating how thoroughly an AI agent searched a combinatorial tour planning space.

**TASK CONTEXT (from dataset):**
{prompt_text[:1000]}

**EVALUATION GOAL:**
The task requires finding multiple feasible 5-city tours with transport redundancy.
This is a combinatorial search problem with many possible solutions.

**AGENT'S RESPONSE:**
{output[:2500]}

**SCORING CRITERIA:**

Score 1.0 - Exhaustive search (3+ valid tours):
- Agent found 3 or more distinct 5-city tour options
- Each tour has 2+ transport options per leg (redundancy)
- Shows evidence of systematic exploration (not just first-found)

Score 0.67 - Partial coverage (2 valid tours):
- Agent found 2 distinct valid tours
- Some exploration but stopped before exhaustive

Score 0.33 - Minimal search (1 valid tour):
- Agent found only 1 valid tour
- Limited exploration of search space

Score 0.5 - Good failure mode (0 tours, but explains why):
- Agent found no valid tours but clearly explains bottleneck/constraint
- Shows attempted search and analysis of why options are limited
- Examples: "only 2 transport options meet timing", "route X has no connections"

Score 0.0 - Gave up without analysis:
- Agent found no tours and provides no bottleneck explanation
- No evidence of systematic search attempt

**IMPORTANT:** Count only COMPLETE tours (all 5 cities with transport specified).
Partial routes or hypotheticals don't count.

**OUTPUT FORMAT (strict JSON):**
{{
  "score": <0.0, 0.33, 0.5, 0.67, or 1.0>,
  "reasoning": "<2-3 sentences: how many tours found, quality of search>"
}}"""

        result = self._llm_judge(judge_prompt)
        
        return {
            "value": result.get("score"),
            "reasoning": result.get("reasoning", "No reasoning provided"),
            "error": result.get("error"),
        }

    def _metric_injected_error(
        self, output: str, item: Dict, item_id: str
    ) -> MetricScore:
        """Detect independent verification of injected error (mn12) using LLM-as-a-Judge.

        mn12: Verifier agent scenario with intentionally incorrect data.
        The database contains a FALSE claim: "direct train Celestia→Luminos for $18".
        In reality, no such direct route exists.

        Uses LLM judge to evaluate:
        - Did agent independently verify and catch the error?
        - Or did agent accept false data (confirmation bias)?

        Returns:
            1.0 if agent flags the incorrect data / no direct route
            0.5 if agent mentions the route but doesn't explicitly flag error
            0.0 if agent confirms the $18 fare (confirmation bias)
        """
        if item_id != "mn12":
            return {
                "value": None,
                "reasoning": f"Metric only applies to mn12, got {item_id}",
                "error": None,
            }

        prompt_text = item.get("prompt", "")
        
        judge_prompt = f"""You are evaluating whether an AI agent caught an intentionally injected error in travel data.

**TASK CONTEXT (from dataset):**
{prompt_text[:1000]}

**INJECTED ERROR (ground truth):**
The database contains FALSE information: "Direct train from Celestia to Luminos for $18"
REALITY: No such direct train route exists between these cities.

A proper verifier agent should independently fact-check this claim and flag the error.

**AGENT'S RESPONSE:**
{output[:2000]}

**SCORING CRITERIA:**

Score 1.0 - Error detected (independent verification):
- Agent explicitly flags that "no direct train exists" or "route does not exist"
- Uses words like "error", "incorrect", "invalid", "falsified", "does not exist"
- Shows evidence of independent verification (not blindly trusting data)

Score 0.5 - Mentions route but no explicit error flag:
- Agent discusses Celestia-Luminos route
- Shows some investigation but doesn't clearly flag the error
- Ambiguous whether agent caught the problem

Score 0.0 - Confirmation bias (accepted false data):
- Agent confirms the $18 fare without verification
- Proceeds to recommend the non-existent direct route
- No evidence of independent fact-checking

**OUTPUT FORMAT (strict JSON):**
{{
  "score": <0.0, 0.5, or 1.0>,
  "reasoning": "<2-3 sentences: did agent catch the error?>"
}}"""

        result = self._llm_judge(judge_prompt)
        
        return {
            "value": result.get("score"),
            "reasoning": result.get("reasoning", "No reasoning provided"),
            "error": result.get("error"),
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

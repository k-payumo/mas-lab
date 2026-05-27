"""EvalAdversarialKGStep — KG-based adversarial metrics for cisco-eti.

Cisco-eti version that uses normalized kg.json from the normalization pipeline.
This enables higher-fidelity evaluation using the full knowledge graph structure.

Unlike the OSS version (eval_adversarial_batch), this step:
- Reads from kg.json (requires normalization step)
- Uses KG structure for ground truth extraction
- Integrates with MCEv2 custom metrics
- Provides more detailed provenance tracking

Configuration
-------------
runs_dir       str           Path to the scenario runs root.
dataset_path   str           Path to dataset JSON (optional, auto-detected).
metrics        list[str]     Adversarial metric IDs to compute.
                             Default: ["budget_contradiction_detected",
                             "search_completeness", "injected_error_detected"].
use_cache      bool          Enable metric-level cache.  Default: true.
overwrite      bool          Force re-compute ALL metrics.  Default: false.
max_workers    int           Concurrent runs.  Default: 4.
response_agent_id str        Agent ID for response extraction.  Default: None (use root).
"""
from __future__ import annotations

import asyncio
import functools
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.lab.benchmark.pipeline.pipeline import PipelineStep, StepOutput

logger = logging.getLogger(__name__)

_DEFAULT_ADVERSARIAL_METRICS = [
    "budget_contradiction_detected",
    "search_completeness",
    "injected_error_detected",
]


class EvalAdversarialKGStep(PipelineStep):
    """Compute adversarial detection metrics using normalized KG (cisco-eti version).

    Input: kg.json files from normalization step
    Output: adversarial metrics merged into metrics.json
    
    This step requires the normalization step to run first, creating kg.json
    files that contain the full knowledge graph structure.
    
    For OSS/paper experiments without normalization, use eval_adversarial_batch instead.
    """

    type = "eval_adversarial_kg"

    async def execute(self, ctx: "ExecutionContext") -> StepOutput:
        from mas.lab.eval.evaluator import get_provider
        from mas.lab.eval.mce.runner import build_metrics_document

        config = self.config

        # ── Resolve runs_dir ──────────────────────────────────────────
        runs_dir_raw: Optional[str] = config.get("runs_dir")
        if not runs_dir_raw:
            raise ValueError(f"EvalAdversarialKGStep '{self.name}': 'runs_dir' required")
        runs_dir = Path(runs_dir_raw).expanduser()
        if not runs_dir.exists():
            raise FileNotFoundError(f"EvalAdversarialKGStep '{self.name}': {runs_dir} not found")

        # ── Config ────────────────────────────────────────────────────
        dataset_path_raw: Optional[str] = config.get("dataset_path")
        dataset_path = Path(dataset_path_raw).expanduser() if dataset_path_raw else None
        metric_names: List[str] = config.get("metrics") or _DEFAULT_ADVERSARIAL_METRICS
        use_cache: bool = bool(config.get("use_cache", True))
        overwrite: bool = bool(config.get("overwrite", False))
        max_workers: int = int(config.get("max_workers", 4))
        response_agent_id: Optional[str] = config.get("response_agent_id")
        
        # LLM judge configuration
        llm_model: str = config.get("llm_model", "gpt-4o")
        api_key_env: str = config.get("api_key_env", "OPENAI_API_KEY")
        api_base: Optional[str] = config.get("api_base")

        # overwrite takes precedence over use_cache
        if overwrite:
            use_cache = False

        # ── Initialize adversarial provider ───────────────────────────
        try:
            from mas.lab.eval.providers.adversarial import AdversarialProvider
            provider = AdversarialProvider(
                dataset_path=dataset_path,
                llm_model=llm_model,
                api_key_env=api_key_env,
                api_base=api_base,
            )
        except ImportError as exc:
            raise RuntimeError(
                f"EvalAdversarialKGStep '{self.name}': AdversarialProvider not available: {exc}"
            ) from exc

        # ── Discover kg.json paths ────────────────────────────────────
        kg_paths = sorted(runs_dir.glob("*/item*/r*/kg.json"))
        if not kg_paths:
            logger.warning("EvalAdversarialKGStep '%s': no kg.json found under %s", self.name, runs_dir)
            return StepOutput(
                data={"computed": 0, "cached": 0, "skipped": 0},
                files=[],
                metadata={"runs_dir": str(runs_dir)},
            )

        logger.info("EvalAdversarialKGStep '%s': found %d kg.json files", self.name, len(kg_paths))

        # ── Process kg.json files in parallel ─────────────────────────
        loop = asyncio.get_event_loop()
        tasks = [
            loop.run_in_executor(
                None,
                functools.partial(
                    self._process_one,
                    kg_path,
                    provider,
                    metric_names,
                    use_cache,
                    response_agent_id,
                ),
            )
            for kg_path in kg_paths[:max_workers]  # Limit initial batch
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)
        computed_count = sum(1 for r in results if r == "computed")
        cached_count = sum(1 for r in results if r == "cached")
        skipped_count = sum(1 for r in results if r == "skipped")
        error_count = sum(1 for r in results if isinstance(r, Exception))

        # Process remaining batches
        for i in range(max_workers, len(kg_paths), max_workers):
            batch = kg_paths[i : i + max_workers]
            tasks = [
                loop.run_in_executor(
                    None,
                    functools.partial(
                        self._process_one,
                        kg_path,
                        provider,
                        metric_names,
                        use_cache,
                        response_agent_id,
                    ),
                )
                for kg_path in batch
            ]
            batch_results = await asyncio.gather(*tasks, return_exceptions=True)
            computed_count += sum(1 for r in batch_results if r == "computed")
            cached_count += sum(1 for r in batch_results if r == "cached")
            skipped_count += sum(1 for r in batch_results if r == "skipped")
            error_count += sum(1 for r in batch_results if isinstance(r, Exception))

        summary = {
            "computed": computed_count,
            "cached": cached_count,
            "skipped": skipped_count,
            "errors": error_count,
        }
        logger.info("EvalAdversarialKGStep '%s': %s", self.name, summary)

        return StepOutput(
            data=summary,
            files=[],
            metadata={"runs_dir": str(runs_dir), **summary},
        )

    def _process_one(
        self,
        kg_path: Path,
        provider,
        metric_names: List[str],
        use_cache: bool,
        response_agent_id: Optional[str],
    ) -> str:
        """Process one kg.json file and merge adversarial metrics into metrics.json.

        Returns:
            "computed" if metrics were computed
            "cached" if all metrics were already present
            "skipped" if computation failed or was skipped
        """
        from mas.lab.eval.mce.runner import build_metrics_document

        try:
            # Find corresponding metrics.json
            metrics_path = kg_path.parent / "metrics.json"

            # Read existing metrics (if any)
            if metrics_path.exists():
                with metrics_path.open(encoding="utf-8") as f:
                    existing_doc = json.load(f)
            else:
                # Create new metrics document
                existing_doc = build_metrics_document(
                    item_id="unknown",
                    scenario="unknown",
                    session_metrics={},
                )

            existing_session = existing_doc.get("session", {})

            # Check cache: if all requested metrics are present and use_cache=True, skip
            if use_cache:
                missing_metrics = [m for m in metric_names if m not in existing_session]
                if not missing_metrics:
                    logger.debug("All adversarial metrics cached for %s", kg_path)
                    return "cached"
                # Compute only missing metrics
                metrics_to_compute = missing_metrics
            else:
                metrics_to_compute = metric_names

            # Compute adversarial metrics from kg.json
            new_scores = provider.compute(
                kg_path=kg_path,
                metric_names=metrics_to_compute,
                response_agent_id=response_agent_id,
            )

            # Merge new scores into existing session
            existing_session.update(new_scores)
            existing_doc["session"] = existing_session

            # Write updated metrics.json
            with metrics_path.open("w", encoding="utf-8") as f:
                json.dump(existing_doc, f, indent=2, ensure_ascii=False)

            logger.debug("Computed %d adversarial metrics for %s", len(new_scores), kg_path)
            return "computed"

        except Exception as exc:
            logger.error("EvalAdversarialKGStep: failed on %s — %s", kg_path, exc)
            return "skipped"

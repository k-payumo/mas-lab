"""
Metric step - computes custom evaluation metrics.
"""

import logging
from pathlib import Path
from typing import Any, Dict

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext


logger = logging.getLogger(__name__)


class MetricStep(PipelineStep):
    """Compute evaluation metrics (e.g., LLM-as-judge)."""
    
    type = "metric"
    
    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        """Compute metrics.
        
        Config:
            method: str - Metric method (e.g., "deepeval", "llm_judge")
            metric_type: str - Type of metric (e.g., "answer_relevancy", "coherence")
            params: dict - Method-specific parameters
        
        Requires dependency:
            Analysis step with DataFrame
        
        Returns:
            StepOutput with metrics.json
        """
        config = self.config
        
        # Find analysis dependency
        df = None
        for dep_name in self.depends_on:
            dep_output = ctx.step_outputs.get(dep_name)
            if dep_output and "dataframe" in dep_output.data:
                df = dep_output.data["dataframe"]
                break
        
        if df is None or df.empty:
            raise ValueError(f"Step '{self.name}': No dataframe found in dependencies")
        
        logger.info(f"Step '{self.name}': Computing metrics on {len(df)} results")
        
        # Setup output
        output_dir = ctx.get_step_output_dir(self.name)
        output_dir.mkdir(parents=True, exist_ok=True)
        
        # Compute metrics (placeholder implementation)
        method = config.get("method", "deepeval")
        metric_type = config.get("metric_type", "answer_relevancy")
        
        # TODO: Implement actual metric computation
        # For now, just create placeholder
        import json
        
        metrics = {
            "method": method,
            "metric_type": metric_type,
            "results": [],
        }
        
        # Save metrics
        metrics_file = output_dir / "metrics.json"
        with open(metrics_file, "w") as f:
            json.dump(metrics, f, indent=2)
        
        logger.info(f"Computed {len(metrics['results'])} metric scores")
        
        return StepOutput(
            data={"metrics": metrics},
            files=[metrics_file],
            metadata={
                "method": method,
                "metric_type": metric_type,
                "count": len(metrics["results"]),
            }
        )
    
    def outputs_exist(self, output_dir: Path) -> bool:
        """Check if metrics file exists."""
        step_output_dir = output_dir / "data" / self.name
        metrics_file = step_output_dir / "metrics.json"
        return metrics_file.exists()

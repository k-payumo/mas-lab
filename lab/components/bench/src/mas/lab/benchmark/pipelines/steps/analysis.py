"""
Analysis step - consolidates experiment results into DataFrame.
"""

import logging
from pathlib import Path
from typing import Any, Dict

from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.executor import ExecutionContext
from mas.lab.benchmark import ResultAnalyzer, ResultStorage


logger = logging.getLogger(__name__)


class AnalysisStep(PipelineStep):
    """Consolidate experiment results."""
    
    type = "analysis"
    
    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        """Analyze and consolidate results.
        
        Config:
            include_events: bool - Parse event logs for metrics (default: True)
            cache: bool - Save DataFrame as parquet (default: True)
            metrics: list - Metrics to extract (default: all available)
        
        Requires dependencies:
            One or more experiment steps
        
        Returns:
            StepOutput with DataFrame in data["dataframe"]
        """
        config = self.config
        
        # Find all experiment dependencies
        experiment_steps = []
        for dep_name in self.depends_on:
            dep_step = ctx.pipeline.get_step(dep_name)
            if dep_step and dep_step.type == "experiment":
                experiment_steps.append(dep_name)
        
        if not experiment_steps:
            raise ValueError(f"Step '{self.name}': No experiment steps found in dependencies")
        
        logger.info(f"Step '{self.name}': Analyzing {len(experiment_steps)} experiments")
        
        # Collect experiment output directories
        storage_dirs = [
            ctx.get_step_output_dir(exp_name)
            for exp_name in experiment_steps
        ]
        
        # Use first storage dir for analyzer (will scan subdirs)
        # TODO: Multi-storage consolidation
        primary_storage = ResultStorage(storage_dirs[0])
        analyzer = ResultAnalyzer(primary_storage)
        
        # Get dataset name (from first experiment's dependency)
        dataset_name = "unknown"
        for exp_name in experiment_steps:
            exp_output = ctx.step_outputs.get(exp_name)
            if exp_output and "dataset" in exp_output.metadata:
                dataset_name = exp_output.metadata["dataset"]
                break
        
        # Consolidate results
        df = analyzer.consolidate_results(
            dataset_name=dataset_name,
            include_events=config.get("include_events", True),
            cache=False,  # We'll save it ourselves
        )
        
        if df.empty:
            logger.warning(f"Step '{self.name}': No results found")
        
        # Compute statistics
        stats = analyzer.compute_statistics(df) if not df.empty else None
        
        # Save outputs
        output_dir = ctx.get_step_output_dir(self.name)
        output_dir.mkdir(parents=True, exist_ok=True)
        
        output_files = []
        
        # Save DataFrame
        if config.get("cache", True) and not df.empty:
            df_path = output_dir / "consolidated.parquet"
            df.to_parquet(df_path)
            output_files.append(df_path)
            logger.info(f"Saved DataFrame: {df_path}")
        
        # Save statistics
        if stats is not None and not stats.empty:
            stats_path = output_dir / "statistics.csv"
            stats.to_csv(stats_path, index=False)
            output_files.append(stats_path)
            logger.info(f"Saved statistics: {stats_path}")
        
        return StepOutput(
            data={
                "dataframe": df,
                "statistics": stats,
            },
            files=output_files,
            metadata={
                "dataset": dataset_name,
                "experiments": experiment_steps,
                "rows": len(df),
                "columns": list(df.columns) if not df.empty else [],
            }
        )
    
    def outputs_exist(self, output_dir: Path) -> bool:
        """Check if consolidated results exist."""
        step_output_dir = output_dir / "data" / self.name
        
        # Check for parquet file
        parquet_file = step_output_dir / "consolidated.parquet"
        return parquet_file.exists()

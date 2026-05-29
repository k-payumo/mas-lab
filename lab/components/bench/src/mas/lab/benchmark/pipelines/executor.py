"""
Pipeline executor with automatic dependency resolution and caching.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set
from dataclasses import dataclass, field
from datetime import datetime

from mas.lab.benchmark.pipelines.pipeline import Pipeline, PipelineStep, StepOutput
from mas.lab.benchmark.pipelines.resolver import DependencyResolver
from mas.lab.benchmark.pipelines.cache import CacheManager


logger = logging.getLogger(__name__)


@dataclass
class ExecutionPlan:
    """Plan for pipeline execution."""
    
    execution_order: List[str]
    """Steps in execution order."""
    
    steps_to_rerun: List[str]
    """Steps that will be rerun (cache miss or force_rerun)."""
    
    steps_cached: List[str]
    """Steps that will be skipped (cache hit)."""
    
    execution_layers: List[List[str]]
    """Layers for parallel execution."""
    
    def summary(self) -> str:
        """Human-readable summary."""
        lines = [
            f"Execution Plan:",
            f"  Total steps: {len(self.execution_order)}",
            f"  To rerun: {len(self.steps_to_rerun)} ({', '.join(self.steps_to_rerun) or 'none'})",
            f"  Cached: {len(self.steps_cached)} ({', '.join(self.steps_cached) or 'none'})",
            f"  Layers: {len(self.execution_layers)} (max parallelism: {max(len(l) for l in self.execution_layers) if self.execution_layers else 0})",
        ]
        return "\n".join(lines)


@dataclass
class ExecutionContext:
    """Context passed to step execution."""
    
    pipeline: Pipeline
    """Pipeline being executed."""
    
    output_dir: Path
    """Base output directory."""
    
    cache_manager: CacheManager
    """Cache manager."""
    
    step_outputs: Dict[str, StepOutput] = field(default_factory=dict)
    """Outputs from completed steps."""
    
    dry_run: bool = False
    """If True, don't actually execute steps."""

    progress_sink: Optional[Callable[[str], None]] = None
    """Optional callable receiving JSON-encoded progress events.
    
    Called by batch steps after each item with a JSON string of the form::

        {"type": "fanout_progress", "step": "...", "total": N, "done": k, ...}

    The SSE server uses this to stream live progress to the UI.
    """

    def emit_progress(self, data: Dict[str, Any]) -> None:
        """Emit a progress event to the registered sink (if any)."""
        if self.progress_sink is not None:
            try:
                self.progress_sink(json.dumps(data))
            except Exception:
                pass  # never let a sink error abort the pipeline

    template_vars: Dict[str, Any] = field(default_factory=dict)
    """User-supplied template variables (e.g. events_jsonl, run_id, ...)."""

    def get_dependency_output(self, step_name: str) -> Dict[str, Any]:
        """Get output data from a dependency step."""
        if step_name not in self.step_outputs:
            raise ValueError(f"Step '{step_name}' has not been executed yet")
        
        return self.step_outputs[step_name].data
    
    def get_step_output_dir(self, step_name: str) -> Path:
        """Get output directory for a step."""
        return self.output_dir / "data" / step_name
    
    def get_step_log_dir(self, step_name: str) -> Path:
        """Get log directory for a step."""
        return self.output_dir / "logs" / step_name


@dataclass
class ExecutionResult:
    """Result of pipeline execution."""
    
    success: bool
    """Whether all steps succeeded."""
    
    executed_steps: List[str]
    """Steps that were executed."""
    
    failed_steps: List[str]
    """Steps that failed."""
    
    step_outputs: Dict[str, StepOutput]
    """Outputs from all steps."""
    
    duration_ms: float
    """Total execution time in milliseconds."""
    
    def summary(self) -> str:
        """Human-readable summary."""
        status = "✓ SUCCESS" if self.success else "✗ FAILED"
        lines = [
            f"Execution Result: {status}",
            f"  Executed: {len(self.executed_steps)} steps",
            f"  Failed: {len(self.failed_steps)} steps",
            f"  Duration: {self.duration_ms:.0f}ms ({self.duration_ms/1000:.1f}s)",
        ]
        
        if self.failed_steps:
            lines.append(f"  Failed steps: {', '.join(self.failed_steps)}")
        
        return "\n".join(lines)


class PipelineExecutor:
    """Executes pipelines with dependency resolution and caching."""
    
    def __init__(
        self,
        pipeline: Pipeline,
        output_dir: Optional[Path] = None,
    ):
        self.pipeline = pipeline
        
        # Determine output directory
        if output_dir is None:
            base_dir = pipeline.config.output.get("base_dir", "./output")
            expanded = Path(base_dir).expanduser()
            if expanded.is_absolute():
                output_dir = expanded
            else:
                # Relative base_dir always anchors at the canonical lab-output
                # root — never inside the workspace tree.
                from mas.lab import paths as _paths
                stem = pipeline.config_path.stem if pipeline.config_path else "pipeline"
                output_dir = _paths.lab_output() / stem / Path(base_dir).name
        
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # Setup cache
        cache_dir = self.output_dir / ".cache"
        self.cache_manager = CacheManager(cache_dir)
        
        # Setup resolver
        self.resolver = DependencyResolver(pipeline)
    
    async def run(
        self,
        steps: Optional[List[str]] = None,
        force_rerun: Optional[List[str]] = None,
        dry_run: bool = False,
        parallel: bool = False,
        progress_sink: Optional[Callable[[str], None]] = None,
        template_vars: Optional[Dict[str, Any]] = None,
    ) -> ExecutionResult:
        """Execute pipeline.
        
        Args:
            steps: Specific steps to run (None = all). Dependencies are included automatically.
            force_rerun: Steps to force rerun (ignores cache)
            dry_run: If True, show execution plan without executing
            parallel: If True, execute independent steps in parallel
            
        Returns:
            ExecutionResult with status and outputs
        """
        start_time = datetime.now()
        
        force_rerun = set(force_rerun or [])
        
        # Resolve execution order
        execution_order = self.resolver.resolve(steps)
        
        # Build execution context
        ctx = ExecutionContext(
            pipeline=self.pipeline,
            output_dir=self.output_dir,
            cache_manager=self.cache_manager,
            dry_run=dry_run,
            progress_sink=progress_sink,
            template_vars=dict(template_vars or {}),
        )
        
        # Determine which steps need to rerun
        steps_to_rerun = []
        steps_cached = []
        
        for step_name in execution_order:
            step = self.pipeline.get_step(step_name)
            
            # Get dependency outputs
            dep_outputs = {
                dep: ctx.step_outputs[dep]
                for dep in step.depends_on
                if dep in ctx.step_outputs
            }
            
            # Check cache
            should_rerun = (
                step_name in force_rerun
                or self.cache_manager.should_rerun(step, dep_outputs, self.output_dir)
            )
            
            if should_rerun:
                steps_to_rerun.append(step_name)
            else:
                steps_cached.append(step_name)
        
        # Build execution plan
        execution_layers = self.resolver.get_execution_layers(steps)
        
        plan = ExecutionPlan(
            execution_order=execution_order,
            steps_to_rerun=steps_to_rerun,
            steps_cached=steps_cached,
            execution_layers=execution_layers,
        )
        
        # Restore outputs of cached steps into ctx so their dependents can run
        # without re-executing the (potentially slow) step.
        # Fall back to promotion (re-run) only when the disk artifact is missing.
        promoted = True
        while promoted:
            promoted = False
            for step_name in list(steps_cached):
                downstream_to_run = [
                    s for s in steps_to_rerun
                    if step_name in (self.pipeline.get_step(s).depends_on or [])
                ]
                if not downstream_to_run:
                    continue

                # Try to restore from disk first (avoids re-running slow steps)
                step_obj = self.pipeline.get_step(step_name)
                if step_obj is not None and step_obj.is_persistent():
                    saved_output = self.cache_manager.load_output(step_name)
                else:
                    saved_output = None

                if saved_output is not None:
                    ctx.step_outputs[step_name] = saved_output
                    logger.debug(
                        "Restored output for cached step '%s' from disk",
                        step_name,
                    )
                else:
                    # Disk artifact missing — must re-run
                    steps_cached.remove(step_name)
                    # preserve topological order
                    steps_to_rerun = [
                        s for s in execution_order
                        if s in steps_to_rerun or s == step_name
                    ]
                    logger.info(
                        "Promoting cached step '%s' to rerun: disk artifact missing, needed by %s",
                        step_name, downstream_to_run,
                    )
                    promoted = True
                    break  # restart; steps_cached changed
        
        # Log plan
        logger.info(plan.summary())
        
        if dry_run:
            # Propagate dry_run flag into every step's config so each step
            # performs safe/stdout-only output instead of real I/O.
            for step in self.pipeline.steps:
                step.config["dry_run"] = True
            logger.info("[dry-run] Injected dry_run=True into all %d step configs", len(self.pipeline.steps))
        
        # Execute steps
        executed_steps = []
        failed_steps = []
        
        if parallel:
            # Execute by layers (parallel within layer)
            for layer in execution_layers:
                layer_steps = [s for s in layer if s in steps_to_rerun]
                if not layer_steps:
                    continue
                
                # Execute layer in parallel
                tasks = [
                    self._execute_step(step_name, ctx)
                    for step_name in layer_steps
                ]
                
                results = await asyncio.gather(*tasks, return_exceptions=True)
                
                for step_name, result in zip(layer_steps, results):
                    if isinstance(result, Exception):
                        logger.error(f"Step '{step_name}' failed: {result}")
                        failed_steps.append(step_name)
                    else:
                        executed_steps.append(step_name)
        else:
            # Sequential execution — continue past independent failures
            for step_name in execution_order:
                if step_name not in steps_to_rerun:
                    continue
                
                # Skip only if a direct dependency already failed
                _step = self.pipeline.get_step(step_name)
                _dep_failed = _step is not None and any(
                    dep in failed_steps for dep in (_step.depends_on or [])
                )
                if _dep_failed:
                    _failed_deps = [d for d in _step.depends_on if d in failed_steps]
                    logger.warning(
                        "Skipping '%s': dependency failed (%s)",
                        step_name, _failed_deps,
                    )
                    failed_steps.append(step_name)
                    continue
                
                try:
                    await self._execute_step(step_name, ctx)
                    executed_steps.append(step_name)
                except Exception as e:
                    logger.error(f"Step '{step_name}' failed: {e}")
                    failed_steps.append(step_name)
        
        duration_ms = (datetime.now() - start_time).total_seconds() * 1000
        
        result = ExecutionResult(
            success=len(failed_steps) == 0,
            executed_steps=executed_steps,
            failed_steps=failed_steps,
            step_outputs=ctx.step_outputs,
            duration_ms=duration_ms,
        )
        
        logger.info(result.summary())
        
        return result
    
    @staticmethod
    def _resolve_config_templates(
        config: Dict[str, Any],
        ctx: ExecutionContext,
    ) -> Dict[str, Any]:
        """Resolve ``{output_dir}`` and other template variables in step config."""
        template_vars = {
            "output_dir": str(ctx.output_dir),
        }
        template_vars.update(ctx.template_vars)

        def _resolve_str(s: str) -> str:
            # Replace each {name} with:
            # 1) explicit template_vars[name]
            # 2) env var name
            # 3) env var NAME.upper()
            # 4) keep original token unchanged
            def _repl(match: re.Match[str]) -> str:
                key = match.group(1)
                if key in template_vars:
                    return str(template_vars[key])
                if key in os.environ:
                    return os.environ[key]
                key_upper = key.upper()
                if key_upper in os.environ:
                    return os.environ[key_upper]
                return match.group(0)

            return re.sub(r"\{([^{}]+)\}", _repl, s)

        def _resolve(value: Any) -> Any:
            if isinstance(value, str) and "{" in value:
                return _resolve_str(value)
            if isinstance(value, dict):
                return {k: _resolve(v) for k, v in value.items()}
            if isinstance(value, list):
                return [_resolve(v) for v in value]
            return value

        return _resolve(config)

    async def _execute_step(
        self,
        step_name: str,
        ctx: ExecutionContext,
    ):
        """Execute a single step."""
        step = self.pipeline.get_step(step_name)
        logger.info(f"Executing step: {step_name} (type: {step.type})")

        # Resolve template variables ({output_dir}, …) in step config
        step.config = self._resolve_config_templates(step.config, ctx)
        
        step_start = datetime.now()
        
        # Execute
        output = await step.execute(ctx)
        
        step_duration = (datetime.now() - step_start).total_seconds() * 1000
        output.metadata["duration_ms"] = step_duration
        
        # Store output
        ctx.step_outputs[step_name] = output
        
        # Update cache
        dep_outputs = {
            dep: ctx.step_outputs[dep]
            for dep in step.depends_on
            if dep in ctx.step_outputs
        }
        fingerprint = self.cache_manager.compute_fingerprint(step, dep_outputs)
        self.cache_manager.save_fingerprint(step_name, fingerprint)

        # Persist output to disk so downstream steps can load it without re-run
        if step.is_persistent():
            try:
                self.cache_manager.save_output(step_name, output)
            except Exception as _save_err:
                logger.debug("Could not persist output for '%s': %s", step_name, _save_err)
        
        logger.info(f"✓ Step '{step_name}' completed in {step_duration:.0f}ms")
    
    def plan(
        self,
        steps: Optional[List[str]] = None,
        force_rerun: Optional[List[str]] = None,
    ) -> ExecutionPlan:
        """Get execution plan without running.
        
        Useful for:
        - Previewing what will run
        - Understanding dependencies
        - Debugging pipeline structure
        """
        # Build plan directly (avoid async issues)
        execution_order = self.resolver.resolve(steps)
        execution_layers = self.resolver.get_execution_layers(steps)
        
        force_rerun_set = set(force_rerun or [])
        steps_to_rerun = []
        steps_cached = []
        
        for step_name in execution_order:
            if step_name in force_rerun_set:
                steps_to_rerun.append(step_name)
            else:
                # Check cache (without dependency outputs, conservative)
                cached_fp = self.cache_manager.get_cached_fingerprint(step_name)
                if cached_fp is None:
                    steps_to_rerun.append(step_name)
                else:
                    steps_cached.append(step_name)
        
        return ExecutionPlan(
            execution_order=execution_order,
            steps_to_rerun=steps_to_rerun,
            steps_cached=steps_cached,
            execution_layers=execution_layers,
        )

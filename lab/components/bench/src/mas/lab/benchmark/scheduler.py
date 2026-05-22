"""
Parallel scenario scheduler with dependency tracking.

Executes scenarios in parallel with:
- Automatic dependency resolution
- Configurable concurrency limit
- Progress tracking
- Error handling
"""

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List, Callable, Optional
from dataclasses import dataclass, field
from datetime import datetime


logger = logging.getLogger(__name__)


@dataclass
class Task:
    """Execution task."""
    
    id: str
    type: str  # "scenario", "processing", "plot"
    func: Callable
    args: tuple = field(default_factory=tuple)
    kwargs: dict = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    
    def __hash__(self):
        return hash(self.id)


@dataclass
class TaskResult:
    """Task execution result."""
    
    task_id: str
    success: bool
    output: Any = None
    error: Optional[Exception] = None
    duration_ms: float = 0.0


class ParallelScheduler:
    """Parallel task scheduler with dependency resolution."""
    
    def __init__(self, max_parallel: int = 4):
        """Initialize scheduler.
        
        Args:
            max_parallel: Maximum number of parallel tasks
        """
        self.max_parallel = max_parallel
        self.results: Dict[str, TaskResult] = {}
        self._semaphore = asyncio.Semaphore(max_parallel)
    
    async def schedule(self, tasks: List[Task]) -> Dict[str, TaskResult]:
        """Execute tasks with dependency resolution.
        
        Args:
            tasks: List of tasks to execute
            
        Returns:
            Dictionary of task_id → TaskResult
        """
        logger.info(f"Scheduling {len(tasks)} tasks (max_parallel={self.max_parallel})")
        
        completed = set()
        running = set()
        
        # Start execution
        pending_tasks = []
        
        while len(completed) < len(tasks):
            # Find tasks ready to run
            ready = []
            for task in tasks:
                if task.id in completed or task.id in running:
                    continue
                
                # Check if any dependency failed — if so, mark this task as failed too
                dep_failed = any(
                    dep_id in completed and not self.results[dep_id].success
                    for dep_id in task.depends_on
                )
                if dep_failed:
                    failed_deps = [
                        dep_id for dep_id in task.depends_on
                        if dep_id in completed and not self.results[dep_id].success
                    ]
                    result = TaskResult(
                        task_id=task.id,
                        success=False,
                        error=f"Skipped: dependency failed ({', '.join(failed_deps)})",
                        duration_ms=0.0,
                    )
                    completed.add(task.id)
                    self.results[task.id] = result
                    logger.warning(f"⊘ Task '{task.id}' skipped: dependency failed")
                    continue

                # Check if all dependencies completed successfully
                deps_ready = all(
                    dep_id in completed and self.results[dep_id].success
                    for dep_id in task.depends_on
                )
                
                if deps_ready:
                    ready.append(task)
            
            # Start ready tasks
            for task in ready:
                if task.id not in running:
                    running.add(task.id)
                    # Create asyncio task
                    pending_tasks.append(asyncio.create_task(self._execute_task(task)))
            
            # Wait for at least one task to complete
            if pending_tasks:
                done, pending_tasks = await asyncio.wait(
                    pending_tasks,
                    return_when=asyncio.FIRST_COMPLETED
                )
                
                # Convert to list for iteration
                pending_tasks = list(pending_tasks)
                
                for future in done:
                    result = await future
                    completed.add(result.task_id)
                    running.discard(result.task_id)
                    self.results[result.task_id] = result
                    
                    if result.success:
                        logger.info(f"✓ Task '{result.task_id}' completed ({result.duration_ms:.0f}ms)")
                    else:
                        logger.error(f"✗ Task '{result.task_id}' failed: {result.error}")
            else:
                # No tasks ready and none pending - check for deadlock
                if len(completed) < len(tasks):
                    logger.error("Deadlock detected - no tasks ready to run")
                    break
        
        # Report summary
        success_count = sum(1 for r in self.results.values() if r.success)
        logger.info(f"Completed {success_count}/{len(tasks)} tasks successfully")
        
        return self.results
    
    async def _execute_task(self, task: Task) -> TaskResult:
        """Execute a single task."""
        async with self._semaphore:
            start_time = datetime.now()
            
            try:
                logger.debug(f"Executing task: {task.id} (type: {task.type})")
                
                # Execute
                if asyncio.iscoroutinefunction(task.func):
                    output = await task.func(*task.args, **task.kwargs)
                else:
                    output = await asyncio.to_thread(task.func, *task.args, **task.kwargs)
                
                duration_ms = (datetime.now() - start_time).total_seconds() * 1000
                
                return TaskResult(
                    task_id=task.id,
                    success=True,
                    output=output,
                    duration_ms=duration_ms
                )
            
            except Exception as e:
                duration_ms = (datetime.now() - start_time).total_seconds() * 1000
                
                return TaskResult(
                    task_id=task.id,
                    success=False,
                    error=e,
                    duration_ms=duration_ms
                )


class BenchmarkScheduler:
    """High-level scheduler for benchmark experiments.
    
    Orchestrates:
    1. Scenario execution (parallel, with limit)
    2. Processing (consolidation, analysis)
    3. Plot generation
    """
    
    def __init__(self, max_parallel_scenarios: int = 4):
        """Initialize benchmark scheduler.
        
        Args:
            max_parallel_scenarios: Max concurrent scenarios
        """
        self.scheduler = ParallelScheduler(max_parallel=max_parallel_scenarios)
    
    async def run_experiment(
        self,
        experiment: "ExperimentConfig",
        scenario_executor: Callable,
        processor: Optional[Callable] = None,
        plot_generator: Optional[Callable] = None,
        scenarios: Optional[List] = None,
    ) -> Dict[str, TaskResult]:
        """Run complete experiment.
        
        Args:
            experiment: Experiment configuration
            scenario_executor: Function to execute a scenario
            processor: Optional processing function
            plot_generator: Optional plot generation function
            scenarios: Optional pre-generated scenarios (if None, generate from experiment)
            
        Returns:
            Dictionary of results
        """
        tasks = []
        
        # 1. Generate scenario tasks
        if scenarios is None:
            scenarios = experiment.generate_scenarios()
        logger.info(f"Generated {len(scenarios)} scenarios")
        
        for scenario in scenarios:
            task_id = self._scenario_task_id(scenario)
            tasks.append(Task(
                id=task_id,
                type="scenario",
                func=scenario_executor,
                args=(scenario,),
            ))
        
        # 2. Processing task (depends on all scenarios)
        if processor:
            scenario_task_ids = [self._scenario_task_id(s) for s in scenarios]
            tasks.append(Task(
                id="processing",
                type="processing",
                func=processor,
                depends_on=scenario_task_ids,
            ))
        
        # 3. Plot tasks (depend on processing)
        if plot_generator:
            for plot_spec in experiment.plots:
                tasks.append(Task(
                    id=f"plot_{plot_spec.name}",
                    type="plot",
                    func=plot_generator,
                    args=(plot_spec,),
                    depends_on=["processing"] if processor else [],
                ))
        
        # Execute
        results = await self.scheduler.schedule(tasks)
        
        return results
    
    def _scenario_task_id(self, scenario: Dict[str, Any]) -> str:
        """Generate unique task ID for scenario."""
        return f"scenario_{scenario['scenario']}_{scenario['flavour']}_{scenario['dataset_item']}_run{scenario['run_id']}"

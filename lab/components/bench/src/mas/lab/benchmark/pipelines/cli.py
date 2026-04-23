"""
CLI for pipeline execution.

Usage:
    python -m mas.lab.benchmark.pipelines.cli run evaluation.yaml
    python -m mas.lab.benchmark.pipelines.cli plan evaluation.yaml
    python -m mas.lab.benchmark.pipelines.cli show evaluation.yaml
    python -m mas.lab.benchmark.pipelines.cli validate evaluation.yaml
    python -m mas.lab.benchmark.pipelines.cli clean evaluation.yaml
"""

import sys
import asyncio
import argparse
import logging
from pathlib import Path

from mas.lab.benchmark.pipelines import Pipeline, PipelineExecutor


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def cmd_run(args):
    """Run pipeline."""
    pipeline = Pipeline.from_yaml(args.config)
    executor = PipelineExecutor(pipeline)
    
    result = asyncio.run(
        executor.run(
            steps=args.only,
            force_rerun=args.force,
            dry_run=args.dry_run,
            parallel=args.parallel,
        )
    )
    
    print()
    print(result.summary())
    
    return 0 if result.success else 1


def cmd_plan(args):
    """Show execution plan."""
    pipeline = Pipeline.from_yaml(args.config)
    executor = PipelineExecutor(pipeline)
    
    plan = executor.plan(steps=args.only, force_rerun=args.force)
    
    print()
    print(plan.summary())
    print()
    
    if args.verbose:
        print("Detailed Execution Order:")
        for i, step_name in enumerate(plan.execution_order, 1):
            step = pipeline.get_step(step_name)
            status = "RERUN" if step_name in plan.steps_to_rerun else "CACHED"
            deps = ", ".join(step.depends_on) if step.depends_on else "none"
            print(f"  {i}. [{status}] {step_name} (depends_on: {deps})")
    
    return 0


def cmd_show(args):
    """Show pipeline structure."""
    pipeline = Pipeline.from_yaml(args.config)
    
    print(f"Pipeline: {pipeline.config.name} v{pipeline.config.version}")
    if pipeline.config.description:
        print(f"Description: {pipeline.config.description}")
    print(f"Output: {pipeline.config.output.get('base_dir', './output')}")
    print()
    
    print(f"Steps ({len(pipeline.steps)}):")
    for i, step in enumerate(pipeline.steps, 1):
        deps = ", ".join(step.depends_on) if step.depends_on else "none"
        print(f"  {i}. {step.name}")
        print(f"     Type: {step.type}")
        print(f"     Depends on: {deps}")
        
        if args.verbose:
            print(f"     Config: {step.config}")
        print()
    
    return 0


def cmd_validate(args):
    """Validate pipeline configuration."""
    try:
        pipeline = Pipeline.from_yaml(args.config)
        print(f"✓ Pipeline valid: {pipeline.config.name}")
        print(f"  Steps: {len(pipeline.steps)}")
        print(f"  Dependency graph: OK")
        return 0
    except Exception as e:
        print(f"✗ Validation failed: {e}")
        return 1


def cmd_clean(args):
    """Clean pipeline outputs."""
    pipeline = Pipeline.from_yaml(args.config)
    executor = PipelineExecutor(pipeline)
    
    output_dir = executor.output_dir
    
    if not output_dir.exists():
        print(f"Output directory does not exist: {output_dir}")
        return 0
    
    print(f"Cleaning: {output_dir}")
    
    if args.cache_only:
        # Only clean cache
        cache_dir = output_dir / ".cache"
        if cache_dir.exists():
            import shutil
            shutil.rmtree(cache_dir)
            print(f"✓ Cleaned cache: {cache_dir}")
    else:
        # Clean everything
        if not args.yes:
            response = input(f"Delete all outputs in {output_dir}? [y/N] ")
            if response.lower() != "y":
                print("Cancelled")
                return 0
        
        import shutil
        shutil.rmtree(output_dir)
        print(f"✓ Cleaned: {output_dir}")
    
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Pipeline CLI for declarative evaluations"
    )
    
    subparsers = parser.add_subparsers(dest="command", help="Command")
    
    # run
    run_parser = subparsers.add_parser("run", help="Execute pipeline")
    run_parser.add_argument("config", type=Path, help="Pipeline config YAML")
    run_parser.add_argument("--only", nargs="+", help="Run only these steps")
    run_parser.add_argument(
        "--force", nargs="+", help="Force rerun these steps (ignores cache)"
    )
    run_parser.add_argument("--dry-run", action="store_true", help="Show plan without executing")
    run_parser.add_argument("--parallel", action="store_true", help="Execute independent steps in parallel")
    
    # plan
    plan_parser = subparsers.add_parser("plan", help="Show execution plan")
    plan_parser.add_argument("config", type=Path, help="Pipeline config YAML")
    plan_parser.add_argument("--only", nargs="+", help="Plan for these steps")
    plan_parser.add_argument("--force", nargs="+", help="Force rerun these steps")
    plan_parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")
    
    # show
    show_parser = subparsers.add_parser("show", help="Show pipeline structure")
    show_parser.add_argument("config", type=Path, help="Pipeline config YAML")
    show_parser.add_argument("-v", "--verbose", action="store_true", help="Show config details")
    
    # validate
    validate_parser = subparsers.add_parser("validate", help="Validate pipeline config")
    validate_parser.add_argument("config", type=Path, help="Pipeline config YAML")
    
    # clean
    clean_parser = subparsers.add_parser("clean", help="Clean pipeline outputs")
    clean_parser.add_argument("config", type=Path, help="Pipeline config YAML")
    clean_parser.add_argument("--cache-only", action="store_true", help="Only clean cache")
    clean_parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation")
    
    args = parser.parse_args()
    
    if not args.command:
        parser.print_help()
        return 1
    
    commands = {
        "run": cmd_run,
        "plan": cmd_plan,
        "show": cmd_show,
        "validate": cmd_validate,
        "clean": cmd_clean,
    }
    
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())

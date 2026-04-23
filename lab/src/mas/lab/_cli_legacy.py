"""
Lab CLI - Benchmark and Dataset Management.

Distinct from `mas-cli` (Controller/Runtime Operations).
Focus: Evaluation, Experimentation, Memory distillation.
"""

import argparse
import sys
import json
import asyncio
import logging
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv, find_dotenv

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

# Local imports
try:
    from mas.lab.cli_benchmark import run_benchmark, list_command, show_command, update_command, analyze_command
    from mas.lab.benchmark.metadata import BenchmarkStatus
    from mas.lab.components.controller import server as controller_server
    from mas.lab.mas_validator import MASSpecValidator
    from mas.lab.mas_runner import MASTestRunner
except ImportError:
    # Dev mode fallback
    sys.path.append(str(Path(__file__).parent.parent.parent / "mas-lab/src"))
    from mas.lab.cli_benchmark import run_benchmark, list_command, show_command, update_command, analyze_command
    from mas.lab.benchmark.metadata import BenchmarkStatus
    from mas.lab.components.controller import server as controller_server
    from mas.lab.mas_validator import MASSpecValidator
    from mas.lab.mas_runner import MASTestRunner

def _export_command(args) -> int:
    """Handle ``mas-lab export`` — convert manifests to external schemas."""
    from mas.runtime.converters import ConverterRegistry

    # --list: show available schemas and exit.
    if getattr(args, "list_schemas", False):
        summary = ConverterRegistry.summary()
        if not summary:
            print("No converters registered.")
            return 0
        print("Available schemas:\n")
        for sid, info in summary.items():
            imp = " (import supported)" if info["supports_import"] else ""
            print(f"  {sid:<14} v{info['schema_version']}  {info['description']}{imp}")
        return 0

    schema: str | None = getattr(args, "schema", None)
    app_path: Path | None = getattr(args, "app", None)

    if not schema:
        print("❌  --schema is required. Use --list to see available schemas.")
        return 1

    converter_cls = ConverterRegistry.get(schema)
    if converter_cls is None:
        known = ", ".join(ConverterRegistry.list_schemas()) or "none registered"
        print(f"❌  Unknown schema {schema!r}. Known: {known}")
        return 1

    if not app_path or not app_path.exists():
        print(f"❌  App manifest not found: {app_path}")
        return 1

    if yaml is None:
        print("❌  PyYAML is required: uv add pyyaml")
        return 1

    manifest: dict = yaml.safe_load(app_path.read_text())

    # Load optional workflow file for richer output.
    workflow_path: Path | None = getattr(args, "workflow", None)
    workflows: list[dict] = []
    if workflow_path and workflow_path.exists():
        workflows.append(yaml.safe_load(workflow_path.read_text()))
    elif manifest.get("kind") == "App":
        # Auto-load baseline workflow if available.
        base_wf = manifest.get("spec", {}).get("baseline_workflow")
        if base_wf:
            wf_path = app_path.parent / base_wf
            if wf_path.exists():
                workflows.append(yaml.safe_load(wf_path.read_text()))
    elif manifest.get("kind") == "Workflow":
        # Manifest itself is a workflow.
        workflows.append(manifest)

    converter = converter_cls()
    result: dict = converter.export(
        manifest,
        url=getattr(args, "url", ""),
        workflows=workflows,
    )

    # Serialise.
    out_format: str = getattr(args, "format", "json")
    if out_format == "json":
        serialised = json.dumps(result, indent=2, ensure_ascii=False)
    else:  # yaml
        serialised = yaml.dump(result, allow_unicode=True, sort_keys=False)

    output_path: Path | None = getattr(args, "output", None)
    if output_path:
        output_path.write_text(serialised)
        print(f"✓ Exported {schema} to {output_path}")
    else:
        print(serialised)

    return 0


# ---------------------------------------------------------------------------
# eval-ioc helpers
# ---------------------------------------------------------------------------

def _eval_ioc_text(args, log_path: "Path") -> int:
    """Score a text (stdout) exchange log via the legacy ioc_scorer."""
    from mas.lab.ioc_scorer import score_trace, render_table, compare_tables, IoCResult
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    overlay_name = args.overlay or log_path.stem
    primary = score_trace(log_text, overlay=overlay_name, fixture_path=args.fixture)

    if getattr(args, "compare", None):
        all_results: list[IoCResult] = [primary]
        for extra_path in args.compare:
            if not extra_path.exists():
                print(f"⚠️   Skipping missing file: {extra_path}")
                continue
            extra_text = extra_path.read_text(encoding="utf-8", errors="replace")
            extra_overlay = extra_path.stem
            all_results.append(
                score_trace(extra_text, overlay=extra_overlay, fixture_path=args.fixture)
            )
        if args.output_json:
            import dataclasses
            print(json.dumps([dataclasses.asdict(r) for r in all_results], indent=2))
        else:
            print(compare_tables(all_results))
    else:
        if args.output_json:
            import dataclasses
            print(json.dumps(dataclasses.asdict(primary), indent=2))
        else:
            print(render_table(primary, verbose=args.verbose))
    return 0


def _eval_ioc_plugin(args, log_path: "Path", source: str) -> int:
    """Score one or more JSONL/OTel traces via the shared eval_ioc_runner brick."""
    from mas.lab.eval_ioc_runner import (
        run_ioc_eval, format_ioc_table, format_ioc_json, format_ioc_compare,
    )

    def _score(path: "Path", overlay: str = "") -> "EvalResult | None":
        try:
            return run_ioc_eval(
                path,
                source=source,
                fixture_path=getattr(args, "fixture", None),
                overlay=overlay,
            )
        except (FileNotFoundError, ImportError) as exc:
            print(f"\u274c  {exc}")
            return None

    primary_overlay = getattr(args, "overlay", None) or ""
    primary = _score(log_path, primary_overlay)
    if primary is None:
        return 1

    compare_paths = getattr(args, "compare", None) or []
    if not compare_paths:
        if args.output_json:
            print(format_ioc_json(primary))
        else:
            print(format_ioc_table(primary, verbose=getattr(args, "verbose", False)))
        return 0

    # --- multi-run comparison -----------------------------------------------
    all_results = [primary]
    for extra_path in compare_paths:
        if not extra_path.exists():
            print(f"\u26a0\ufe0f   Skipping missing file: {extra_path}")
            continue
        result = _score(extra_path)
        if result is not None:
            all_results.append(result)

    if args.output_json:
        import dataclasses
        payload = [
            {"overlay": r.overlay, "scores": r.scores, "details": r.details}
            for r in all_results
        ]
        print(json.dumps(payload, indent=2))
    else:
        print(format_ioc_compare(all_results))
    return 0


def _handle_benchmark_pipeline(args) -> int:
    """Handler for `mas-lab benchmark pipeline` subcommands."""
    from mas.lab.benchmark.pipelines import Pipeline, PipelineExecutor
    import asyncio as _asyncio

    action = getattr(args, "pipeline_action", None)
    if action is None:
        print("Usage: mas-lab benchmark pipeline <run|plan|show|validate> <pipeline.yaml>")
        return 1

    pipeline = Pipeline.from_yaml(args.config)

    if action == "validate":
        print(f"✓ Pipeline valid: {pipeline.config.name}  ({len(pipeline.steps)} steps)")
        return 0

    executor = PipelineExecutor(pipeline, output_dir=getattr(args, "output_dir", None))

    if action == "plan":
        plan = executor.plan(
            steps=getattr(args, "only", None),
            force_rerun=getattr(args, "force", None),
        )
        print(plan.summary())
        if getattr(args, "verbose", False):
            for i, name in enumerate(plan.execution_order, 1):
                step = pipeline.get_step(name)
                status = "RERUN" if name in plan.steps_to_rerun else "CACHED"
                deps = ", ".join(step.depends_on) if step.depends_on else "none"
                print(f"  {i}. [{status}] {name}  deps: {deps}")
        return 0

    if action == "show":
        print(f"Pipeline: {pipeline.config.name} v{pipeline.config.version}")
        if pipeline.config.description:
            print(f"Description: {pipeline.config.description}")
        for i, step in enumerate(pipeline.steps, 1):
            deps = ", ".join(step.depends_on) if step.depends_on else "none"
            print(f"  {i}. {step.name}  type={step.type}  deps=[{deps}]")
        return 0

    # action == "run"
    result = _asyncio.run(
        executor.run(
            steps=getattr(args, "only", None),
            force_rerun=getattr(args, "force", None),
            dry_run=getattr(args, "dry_run", False),
            parallel=getattr(args, "parallel", False),
        )
    )
    print(result.summary())
    return 0 if result.success else 1


def main():
    # Load .env file from workspace root (searches upward)
    load_dotenv(find_dotenv(usecwd=True))
    
    parser = argparse.ArgumentParser(description="MAS Lab CLI")
    subparsers = parser.add_subparsers(dest="command", help="Command")
    
    # DEMO - Run interactive UI for a use case (e.g. sre-triage)
    demo_parser = subparsers.add_parser(
        "demo",
        help="Launch the interactive UI for a given use case (e.g. mas-lab demo sre-triage)"
    )
    demo_parser.add_argument(
        "use_case",
        nargs="?",
        default=None,
        help="Use-case name (e.g. 'sre-triage') or path to a configs directory. "
             "Resolved from cognitive-mas/examples/<use_case>/configs/ relative to workspace root."
    )
    demo_parser.add_argument(
        "--scenario",
        help="Scenario to load on startup (default: baseline)",
        default=None,
    )
    demo_parser.add_argument("--port", type=int, default=8088, help="UI server port")
    demo_parser.add_argument(
        "-v", "--verbose",
        action="count",
        default=0,
        help=(
            "Verbosity: -v exchange log (LLM/tool round-trips), "
            "-vv adds manifest/init details, "
            "-vvv full debug"
        ),
    )

    # BENCHMARK (Stateful benchmark system with run/list/show)
    bench_parser = subparsers.add_parser(
        "benchmark", 
        help="Benchmark management (run/list/show)"
    )
    bench_subparsers = bench_parser.add_subparsers(dest="bench_command", help="Benchmark command")
    
    # benchmark run
    bench_run = bench_subparsers.add_parser("run", help="Run a benchmark")
    bench_run.add_argument(
        "experiment_yaml",
        type=Path,
        help="Path to experiment.yaml"
    )
    bench_run.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted run (default: last interrupted)"
    )
    bench_run.add_argument(
        "--benchmark-id",
        type=str,
        help="Specific benchmark ID to resume (use with --resume)"
    )
    bench_run.add_argument(
        "--progress",
        action="store_true",
        default=True,
        help="Show real-time progress bar (default: True)"
    )
    bench_run.add_argument(
        "--no-progress",
        dest="progress",
        action="store_false",
        help="Disable progress bar"
    )
    bench_run.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate config and show what would be executed without running scenarios"
    )
    bench_run.add_argument(
        "--max-runs",
        type=int,
        default=None,
        help="Override n_runs from YAML (useful for testing with fewer runs)"
    )
    bench_run.add_argument(
        "--limit-scenarios",
        type=int,
        default=None,
        help="Limit to first N scenarios (e.g., --limit-scenarios 10 for quick test)"
    )
    bench_run.add_argument(
        "--sample-scenarios",
        type=int,
        default=None,
        help="Randomly sample N scenarios (e.g., --sample-scenarios 5 for diverse test)"
    )
    bench_run.add_argument(
        "--single-run",
        action="store_true",
        help="Run exactly 1 scenario (first one) for quick pipeline testing"
    )
    bench_run.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory for benchmark results (default: ~/.mas-lab/benchmarks)"
    )
    bench_run.add_argument(
        "--force-lock",
        action="store_true",
        help="Force break existing lock (use when previous process died without cleanup)"
    )
    bench_run.add_argument(
        "--flavour",
        type=str,
        default="local",
        help=(
            "Runtime flavour name resolved to <experiment_dir>/flavours/<name>.yaml. "
            "Defaults to 'local'."
        ),
    )
    
    # benchmark list
    bench_list = bench_subparsers.add_parser("list", help="List all benchmark runs")
    bench_list.add_argument(
        "--status",
        type=str,
        choices=[s.value for s in BenchmarkStatus],
        help="Filter by status"
    )
    bench_list.add_argument(
        "--limit",
        type=int,
        default=20,
        help="Maximum number of runs to show (default: 20)"
    )
    bench_list.add_argument(
        "--format",
        type=str,
        default="simple",
        choices=["simple", "plain", "grid", "pipe", "markdown", "csv", "tsv", "json", "jsonl"],
        help="Output format (default: simple)"
    )
    bench_list.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory to list benchmarks from (default: ~/.mas-lab/benchmarks)"
    )
    
    # benchmark show
    bench_show = bench_subparsers.add_parser("show", help="Show benchmark run details")
    bench_show.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    bench_show.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory where benchmark is stored (default: ~/.mas-lab/benchmarks)"
    )
    bench_show.add_argument(
        "--format",
        type=str,
        default="text",
        choices=["text", "json", "yaml"],
        help="Output format (default: text)"
    )
    bench_show.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show detailed information (hierarchy, state, full results summary)"
    )
    
    # benchmark update
    bench_update = bench_subparsers.add_parser("update", help="Update benchmark metadata")
    bench_update.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    bench_update.add_argument(
        "--name",
        type=str,
        help="Set benchmark name"
    )
    bench_update.add_argument(
        "--tags",
        type=str,
        help="Set tags (comma-separated, replaces all existing tags)"
    )
    bench_update.add_argument(
        "--add-tag",
        type=str,
        help="Add a single tag"
    )
    bench_update.add_argument(
        "--remove-tag",
        type=str,
        help="Remove a single tag"
    )
    bench_update.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory where benchmark is stored (default: ~/.mas-lab/benchmarks)"
    )
    
    # benchmark analyze
    bench_analyze = bench_subparsers.add_parser("analyze", help="Regenerate statistics and plots from existing results")
    bench_analyze.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    bench_analyze.add_argument(
        "--experiment-yaml",
        type=Path,
        default=None,
        help="Path to experiment.yaml (optional, will try to auto-detect if not provided)"
    )
    bench_analyze.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory where benchmark is stored (default: ~/.mas-lab/benchmarks)"
    )
    
    # benchmark step - Step management subcommands
    bench_step_parser = bench_subparsers.add_parser(
        "step",
        help="Manage benchmark steps (list, show, restart)"
    )
    step_subparsers = bench_step_parser.add_subparsers(dest="step_action", help="Step action")
    
    # benchmark step list BENCH_ID
    step_list = step_subparsers.add_parser("list", help="List all steps in a benchmark")
    step_list.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    step_list.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory where benchmark is stored (default: ~/.mas-lab/benchmarks)"
    )
    
    # benchmark step show BENCH_ID STEP_ID
    step_show = step_subparsers.add_parser("show", help="Show details of a specific step")
    step_show.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    step_show.add_argument(
        "step_id",
        type=str,
        help="Step ID (e.g., cot_balanced_local_001_run1)"
    )
    step_show.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory where benchmark is stored (default: ~/.mas-lab/benchmarks)"
    )
    
    # benchmark step restart BENCH_ID STEP_ID
    step_restart = step_subparsers.add_parser("restart", help="Restart a specific step")
    step_restart.add_argument(
        "benchmark_id",
        type=str,
        help="Benchmark ID (full or short 8-char)"
    )
    step_restart.add_argument(
        "step_id",
        type=str,
        help="Step ID to restart (e.g., cot_balanced_local_001_run1)"
    )
    step_restart.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=None,
        help="Output directory where benchmark is stored (default: ~/.mas-lab/benchmarks)"
    )
    
    # benchmark pipeline — declarative post-processing pipeline
    bench_pipeline_parser = bench_subparsers.add_parser(
        "pipeline",
        help="Run a declarative post-processing pipeline (normalize, graph export, plot, …)"
    )
    pipeline_subparsers = bench_pipeline_parser.add_subparsers(
        dest="pipeline_action", help="Pipeline action"
    )

    _pipeline_run = pipeline_subparsers.add_parser("run", help="Execute pipeline")
    _pipeline_run.add_argument("config", type=Path, help="Pipeline YAML file")
    _pipeline_run.add_argument("--only", nargs="+", help="Run only these steps (dependencies included)")
    _pipeline_run.add_argument("--force", nargs="+", help="Force-rerun these steps (ignore cache)")
    _pipeline_run.add_argument(
        "--dry-run", action="store_true",
        help="Propagate dry_run=True to all steps: execute each step but skip real I/O"
    )
    _pipeline_run.add_argument("--parallel", action="store_true", help="Execute independent steps in parallel")
    _pipeline_run.add_argument("-o", "--output-dir", type=Path, default=None)

    _pipeline_plan = pipeline_subparsers.add_parser("plan", help="Show execution plan without running")
    _pipeline_plan.add_argument("config", type=Path)
    _pipeline_plan.add_argument("--only", nargs="+")
    _pipeline_plan.add_argument("--force", nargs="+")
    _pipeline_plan.add_argument("-v", "--verbose", action="store_true")

    _pipeline_show = pipeline_subparsers.add_parser("show", help="Show pipeline structure")
    _pipeline_show.add_argument("config", type=Path)
    _pipeline_show.add_argument("-v", "--verbose", action="store_true")

    _pipeline_validate = pipeline_subparsers.add_parser("validate", help="Validate pipeline YAML")
    _pipeline_validate.add_argument("config", type=Path)

    # MAS CHECK - Validate MAS specification
    check_parser = subparsers.add_parser("check", help="Validate MAS specification (mas.json)")
    check_parser.add_argument(
        "mas_spec",
        type=Path,
        help="Path to mas.json or config directory containing it"
    )
    check_parser.add_argument(
        "-v", "--verbose",
        action="count",
        default=0,
        help="Show detailed validation info (-v all checks, -vv debug, -vvv full debug)"
    )
    check_parser.add_argument(
        "--base-dir",
        type=Path,
        default=None,
        help="Base directory for resolving relative file references (default: parent of mas_spec)"
    )
    
    # MAS CHECK-RUN - Validate and execute MAS end-to-end
    check_run_parser = subparsers.add_parser(
        "check-run",
        help="Run MAS end-to-end with test scenarios and validate outputs"
    )
    check_run_parser.add_argument(
        "mas_spec",
        nargs="?",
        type=Path,
        default=None,
        help=(
            "Path to mas.json or mas.yaml.  "
            "When omitted, resolved from mas-workspace.yaml in the project directory, "
            "or defaults to mas.yaml in the current working directory."
        ),
    )
    check_run_parser.add_argument(
        "--flavour",
        type=str,
        default="local",
        help=(
            "Runtime flavour: a name resolved to flavours/<name>.yaml next to the "
            "mas spec, or an explicit path to a flavour YAML file. "
            "Defaults to 'local'."
        )
    )
    check_run_parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Save test report to file (JSON format)"
    )
    check_run_parser.add_argument(
        "-v", "--verbose",
        action="count",
        default=0,
        help=(
            "Verbosity: -v exchange log (LLM/tool round-trips), "
            "-vv adds manifest/init details, "
            "-vvv full debug"
        ),
    )

    # DATASET (Future)
    data = subparsers.add_parser("dataset", help="Manage datasets (Placeholders)")
    data.add_argument("action", choices=["list", "import", "export"])

    # EVAL-IOC — LLM-free geometric measurement of the 6 IoC cognitive challenges
    eval_ioc_parser = subparsers.add_parser(
        "eval-ioc",
        help="Score a run log against the 6 IoC cognitive challenges (no LLM needed)",
    )
    eval_ioc_parser.add_argument(
        "log",
        type=Path,
        help=(
            "Trace file to score — either a JSONL (EventRecorder) or an OTLP JSON "
            "trace export, or a text exchange log (.log). "
            "Format auto-detected by extension: .jsonl → JSONL, .json → OTel, other → text."
        ),
    )
    eval_ioc_parser.add_argument(
        "--source",
        choices=["auto", "jsonl", "otel", "text"],
        default="auto",
        help="Observability source format (default: auto-detect from file extension)",
    )
    eval_ioc_parser.add_argument(
        "--overlay",
        type=str,
        default=None,
        help="Overlay name for display (e.g. baseline, full, mitigate-C2-ontology)",
    )
    eval_ioc_parser.add_argument(
        "--fixture",
        type=Path,
        default=None,
        help="Path to the incident fixture YAML (overrides default ground truth)",
    )
    eval_ioc_parser.add_argument(
        "--compare",
        type=Path,
        nargs="+",
        default=None,
        help="Additional log files to score alongside the primary log (side-by-side table)",
    )
    eval_ioc_parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        default=False,
        help="Show per-challenge detail (L1/L2 evidence)",
    )
    eval_ioc_parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        dest="output_json",
        help="Output raw scores as JSON instead of the human-readable table",
    )

    # EXPORT — convert manifests to external schemas
    export_parser = subparsers.add_parser(
        "export",
        help="Convert mas-framework manifests to an external schema (oasf, agentcard, agentspec)",
    )
    export_parser.add_argument(
        "app",
        nargs="?",
        type=Path,
        default=None,
        help="Path to the mas.yaml (kind: App) or a kind: Workflow YAML file",
    )
    export_parser.add_argument(
        "--schema",
        type=str,
        default=None,
        choices=None,   # validated at runtime after registry is loaded
        help="Target external schema: oasf | agentcard | agentspec (default: list available)",
    )
    export_parser.add_argument(
        "--format",
        type=str,
        default="json",
        choices=["json", "yaml"],
        help="Output file format: json (default) or yaml",
    )
    export_parser.add_argument(
        "-o", "--output",
        type=Path,
        default=None,
        help="Write output to file (default: stdout)",
    )
    export_parser.add_argument(
        "--url",
        type=str,
        default="",
        help="Deployed agent endpoint URL (required for agentcard, used by oasf)",
    )
    export_parser.add_argument(
        "--workflow",
        type=Path,
        default=None,
        help="Path to a kind: Workflow YAML (for oasf skill enrichment / agentcard / agentspec)",
    )
    export_parser.add_argument(
        "--list",
        dest="list_schemas",
        action="store_true",
        help="List all registered schemas and exit",
    )

    args = parser.parse_args()
    
    if args.command == "demo":
        from mas.runtime.logging_setup import setup_logging
        setup_logging(verbosity=getattr(args, "verbose", 0) or 0)
        # Fill demo defaults from workspace config when not given on CLI.
        try:
            from mas.runtime.workspace_config import WorkspaceConfig
            _ws_demo = WorkspaceConfig.load()
            if _ws_demo.found:
                if not args.use_case:
                    args.use_case = _ws_demo.get("mas_lab", "use_case")
                if not args.scenario:
                    args.scenario = _ws_demo.get("mas_lab", "scenario")
                if args.port == 8088:  # parser default — not explicitly set by user
                    _demo_port = _ws_demo.get("mas_lab", "demo_port")
                    if _demo_port:
                        args.port = int(_demo_port)
        except ImportError:
            pass
        from mas.lab.cli_demo import demo_command
        return demo_command(args)
    
    elif args.command == "benchmark":
        # Delegate to benchmark subcommands
        if args.bench_command == "run":
            # Resolve flavour: CLI flag > mas-workspace.yaml benchmark_flavour
            _bench_flavour = getattr(args, "flavour", None)
            if not _bench_flavour:
                try:
                    from mas.runtime.workspace_config import WorkspaceConfig
                    _ws_bench = WorkspaceConfig.load()
                    if _ws_bench.found:
                        _bench_flavour = _ws_bench.get("mas_lab", "benchmark_flavour")
                except ImportError:
                    pass
            success = asyncio.run(run_benchmark(
                experiment_yaml=args.experiment_yaml,
                progress=args.progress,
                resume=args.resume,
                benchmark_id=getattr(args, "benchmark_id", None),
                dry_run=getattr(args, "dry_run", False),
                max_runs=getattr(args, "max_runs", None),
                limit_scenarios=getattr(args, "limit_scenarios", None),
                sample_scenarios=getattr(args, "sample_scenarios", None),
                single_run=getattr(args, "single_run", False),
                output_dir=getattr(args, "output_dir", None),
                force_lock=getattr(args, "force_lock", False),
                flavour_name=_bench_flavour,
            ))
            return 0 if success else 1
        
        elif args.bench_command == "list":
            return list_command(args)
        
        elif args.bench_command == "show":
            return show_command(args)
        
        elif args.bench_command == "update":
            return update_command(args)
        
        elif args.bench_command == "analyze":
            return analyze_command(args)
        
        elif args.bench_command == "step":
            # Import step commands
            from mas.lab.cli_benchmark import step_list_command, step_show_command, step_restart_command
            
            if not hasattr(args, "step_action") or args.step_action is None:
                print("❌ Step action required: list, show, or restart")
                return 1
            
            if args.step_action == "list":
                return step_list_command(args)
            elif args.step_action == "show":
                return step_show_command(args)
            elif args.step_action == "restart":
                return step_restart_command(args)
            else:
                print(f"❌ Unknown step action: {args.step_action}")
                return 1
        
        elif args.bench_command == "pipeline":
            return _handle_benchmark_pipeline(args)
        
        else:
            bench_parser.print_help()
            return 1
    
    elif args.command == "check":
        from mas.runtime.logging_setup import setup_logging
        setup_logging(verbosity=getattr(args, "verbose", 0) or 0)
        # Validate MAS specification
        strict = not getattr(args, "no_strict", False)
        validator = MASSpecValidator(args.mas_spec, args.base_dir, strict=strict)
        result = validator.validate()

        # Print results
        print(f"\n{result.summary()}\n")

        if args.verbose or result.has_errors():
            # Show all errors
            for error in result.errors:
                print(error)
        
        if args.verbose or result.has_warnings():
            # Show warnings
            for warning in result.warnings:
                print(warning)
        
        if args.verbose:
            # Show info messages
            for info in result.info:
                print(info)
        
        return 0 if result.valid else 1
    
    elif args.command == "check-run":
        from mas.runtime.logging_setup import setup_logging
        setup_logging(verbosity=getattr(args, "verbose", 0) or 0)
        # Resolve mas_spec: explicit arg > workspace config > mas.yaml in CWD
        _spec_path = args.mas_spec
        if _spec_path is None:
            try:
                from mas.runtime.workspace_config import WorkspaceConfig
                _ws = WorkspaceConfig.load()
                _spec_path = _ws.resolve_path("mas_lab", "manifest") or Path.cwd() / "mas.yaml"
                if not args.flavour:
                    args.flavour = _ws.get("mas_lab", "flavour") or args.flavour
                if not getattr(args, "report", None):
                    _report_ws = _ws.resolve_path("mas_lab", "report")
                    if _report_ws:
                        args.report = _report_ws
            except ImportError:
                _spec_path = Path.cwd() / "mas.yaml"
        # Run MAS end-to-end tests
        runner = MASTestRunner(_spec_path, args.flavour)
        
        if not runner.load_spec():
            print("❌ Failed to load MAS specification")
            return 1

        print(f"Running MAS tests with flavour: {runner.flavour or 'none (per-agent config)'}\n")

        if not runner.test_scenarios:
            print("⚠️  No test scenarios found in mas.json (test_knowledge.scenarios)")
            print("   Add test scenarios to enable end-to-end testing")
            return 1
        
        # Run all tests
        results = runner.run_all_tests()
        
        # Generate and print report
        report = runner.generate_report()
        print(f"\n{report}")
        
        # Save report if requested
        if args.report:
            report_data = {
                "spec_path": str(_spec_path),
                "flavour": args.flavour,
                "timestamp": datetime.now().isoformat(),
                "results": [
                    {
                        "scenario": r.scenario_name,
                        "success": r.success,
                        "validation_results": r.validation_results,
                        "error": r.error,
                        "execution_time_ms": r.execution_time_ms,
                    }
                    for r in results
                ]
            }
            args.report.write_text(json.dumps(report_data, indent=2))
            print(f"\n✓ Test report saved to: {args.report}")
        
        # Exit with success if all tests passed
        success = all(r.success for r in results)
        return 0 if success else 1
    
    elif args.command == "dataset":
        print("Dataset management not yet implemented.")
        return 0

    elif args.command == "eval-ioc":
        log_path: Path = args.log
        if not log_path.exists():
            print(f"❌  Log file not found: {log_path}")
            return 1

        # Determine observability source
        source = getattr(args, "source", "auto")
        if source == "auto":
            if log_path.suffix == ".jsonl":
                source = "jsonl"
            elif log_path.suffix == ".json":
                source = "otel"
            else:
                source = "text"

        if source in ("jsonl", "otel"):
            return _eval_ioc_plugin(args, log_path, source)
        else:
            return _eval_ioc_text(args, log_path)

    elif args.command == "export":
        return _export_command(args)

    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())

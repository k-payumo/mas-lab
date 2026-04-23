"""Click wrapper for ``mas-lab eval-output`` — MCE-backed output quality scoring.

LLM calls go directly through the openai SDK (no litellm routing).
Configure via OPENAI_API_KEY + OPENAI_BASE_URL (or OPENAI_API_BASE) in .env.

Shared MCE computation logic lives in :mod:`mas.lab.eval.mce.runner`.
"""
from __future__ import annotations

import json as _json
from pathlib import Path
from typing import Optional

import click

from mas.lab.eval.mce.runner import (
    ALL_SESSION_METRICS,
    METRIC_MAP,
    compute_session_metrics,
    install_openai_llm_service,
)

_DEFAULT_METRICS = ["goal_success_rate"]


@click.command("eval-output")
@click.argument("trace", type=str, metavar="SOURCE")
@click.option(
    "--fixture", type=Path, default=None,
    help="Path to incident fixture YAML — provides ground truth.",
)
@click.option(
    "--metric", "metrics", multiple=True,
    help=(
        "MCE metric(s) to compute (repeatable). "
        f"Defaults to {_DEFAULT_METRICS} when omitted. "
        "Use --list-metrics to show available metrics per engine."
    ),
)
@click.option(
    "--response-agent", default=None, show_default="auto-detect from trace",
    help="agent_id whose last execution_end is the final response. Auto-detected when omitted.",
)
@click.option(
    "--model",
    default=None,
    show_default="infra manifest default (vertex_ai/gemini-3-pro-preview)",
    help="Override model name (infra manifest default is used when omitted).",
)
@click.option(
    "--json", "output_json", is_flag=True, default=False,
    help="Output results as JSON instead of a human-readable table.",
)
@click.option("--overlay", default=None, help="Label for display (e.g. inject-C7-backend).")
@click.option(
    "--engine",
    type=click.Choice(["mce-v1", "mce-v2", "both"]),
    default="mce-v1",
    show_default=True,
    help="Metric computation engine: mce-v1 (open-source), mce-v2 (internal, richer), both.",
)
@click.option(
    "--from-kg", "from_kg", is_flag=True, default=False,
    help=(
        "Treat TRACE as a kg.json knowledge graph instead of events.jsonl. "
        "Context is extracted from ontology-validated graph nodes "
        "(no heuristic pairing)."
    ),
)
@click.option(
    "--api-key-env", default=None,
    help="Name of the environment variable holding the API key (default: OPENAI_API_KEY).",
)
def eval_output_cmd(
    trace: str,
    fixture: Optional[Path],
    metrics: tuple[str, ...],
    response_agent: str,
    model: Optional[str],
    output_json: bool,
    overlay: Optional[str],
    engine: str,
    from_kg: bool,
    api_key_env: Optional[str],
) -> None:
    """Score MAS output quality using MCE LLM-as-judge metrics.

    SOURCE can be a file path (kg.json or events.jsonl), a lab shorthand
    (e.g. tutorials/t3-analysis/baseline/item1/r1), or a run_id.

    When SOURCE points to a kg.json file, --from-kg is auto-detected.

    \b
    Examples:
      mas-lab eval-output path/to/kg.json --metric goal_success_rate --json
      mas-lab eval-output tutorials/t3-analysis/baseline/item1/r1 --metric groundedness
      mas-lab eval-output events.jsonl --engine mce-v2 --metric BiasMetric
    """
    # ── Resolve source path ──────────────────────────────────────────────
    from mas.lab.cli.commands.plot import _resolve_source
    resolved = _resolve_source(trace)
    trace_path = Path(resolved).expanduser()

    if not trace_path.exists():
        click.echo(f"❌  Trace file not found: {trace}")
        raise SystemExit(1)

    # Auto-detect KG from file extension
    if trace_path.suffix == ".json" and not from_kg:
        from_kg = True

    # ── Inject openai-SDK LLM service (bypasses litellm entirely) ───────────
    # Source: infra manifest (mas-workspace.yaml → InfraManifest), --model overrides
    install_openai_llm_service(model, api_key_env=api_key_env)

    # ── Ground truth from fixture ────────────────────────────────────────────
    ground_truth: Optional[str] = None
    if fixture:
        if not fixture.exists():
            click.echo(f"❌  Fixture not found: {fixture}")
            raise SystemExit(1)
        ground_truth = _load_ground_truth(fixture)

    # ── Build provider ───────────────────────────────────────────────────────
    if from_kg:
        from mas.lab.eval.mce import KGContextExtractor
        provider = KGContextExtractor(
            ground_truth=ground_truth,
            response_agent_id=response_agent,
        )
    else:
        from mas.lab.eval.mce import MASTraceProvider
        provider = MASTraceProvider(
            ground_truth=ground_truth,
            response_agent_id=response_agent,
        )

    context = provider.fetch(str(trace_path), requirements=None)

    source_label = "kg.json" if from_kg else "events.jsonl"
    if not context.get("input_query"):
        click.echo(f"⚠️  input_query is empty (source: {source_label}).")
    if not context.get("final_response"):
        click.echo(f"⚠️  final_response is empty (source: {source_label}, agent={response_agent or 'auto'}).")


    # ── Resolve metrics ──────────────────────────────────────────────────────
    metric_names = list(metrics) if metrics else _DEFAULT_METRICS

    # ── Compute (dispatch by engine) ─────────────────────────────────────────
    results = []
    v2_results_dict: dict = {}

    run_v1 = engine in ("mce-v1", "both")
    run_v2 = engine in ("mce-v2", "both")

    if run_v1:
        for name in metric_names:
            metric_cls = _import_metric(name)
            if metric_cls is None:
                if not run_v2:
                    click.echo(f"⚠️  Could not import metric '{name}' (v1) — skipping.", err=True)
                continue
            metric = metric_cls()
            resource_id = overlay or trace_path.stem
            try:
                result = metric.compute(resource_id, context)
            except Exception as exc:
                click.echo(f"❌  {name} (v1): {exc}", err=True)
                continue
            results.append(result)

    if run_v2:
        try:
            from mas.lab.eval.mce_v2.runner import compute_session_metrics_v2
            v2_results_dict = compute_session_metrics_v2(
                trace_path=trace_path,
                metric_names=metric_names,
                response_agent_id=response_agent,
            )
        except ImportError as exc:
            click.echo(f"⚠️  MCE v2 not available: {exc}", err=True)

    if not results and not v2_results_dict:
        click.echo("❌  No results — check metric imports and trace content.")
        raise SystemExit(1)

    # ── Output ───────────────────────────────────────────────────────────────
    if output_json:
        import dataclasses
        from datetime import datetime
        def _default(obj):
            if isinstance(obj, datetime):
                return obj.isoformat()
            raise TypeError(f"Not serializable: {type(obj)}")
        combined = {}
        if results:
            combined["mce_v1"] = [dataclasses.asdict(r) for r in results]
        if v2_results_dict:
            combined["mce_v2"] = v2_results_dict
        # Flatten when only one engine is active
        if len(combined) == 1:
            combined = next(iter(combined.values()))
        click.echo(_json.dumps(combined, indent=2, default=_default))
    else:
        if results:
            if run_v2 and v2_results_dict:
                click.echo("\n  ── MCE v1 (open-source) ──")
            _print_table(results, overlay or trace_path.stem, context)
        if v2_results_dict:
            if run_v1 and results:
                click.echo("\n  ── MCE v2 (internal) ──")
            _print_v2_table(v2_results_dict, overlay or trace_path.stem)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _import_metric(name: str):
    """Import and return the concrete MCE metric class for *name*."""
    from mas.lab.eval.mce.runner import _import_metric as _runner_import
    return _runner_import(name)


def _load_ground_truth(fixture: Path) -> str:
    """Extract a compact ground-truth string from an incident fixture YAML."""
    try:
        import yaml  # pyyaml is already a dependency of agent-runtime / mas-lab
        data = yaml.safe_load(fixture.read_text(encoding="utf-8"))
    except Exception as exc:
        click.echo(f"⚠️  Could not parse fixture: {exc}", err=True)
        return ""

    parts: list[str] = []
    desc = data.get("description", "")
    if desc:
        parts.append(f"Incident: {desc.strip()}")

    ca = data.get("correct_action", {})
    if ca:
        svc = ca.get("service", "")
        action = ca.get("action", "")
        version = ca.get("to_version", "")
        reasoning = ca.get("reasoning", "")
        parts.append(
            f"Correct action: {action} {svc}"
            + (f" to v{version}" if version else "")
            + (f". {reasoning.strip()}" if reasoning else "")
        )
    return "\n".join(parts)


def _import_metric_legacy(name: str):
    """*Deprecated* — use ``_import_metric`` (delegates to runner)."""
    return _import_metric(name)


def _print_table(results: list, label: str, context: dict) -> None:
    """Print a human-readable summary table."""
    from mas.lab.eval.mce.trace_provider import MASTraceProvider  # noqa: F401

    query_snippet = (context.get("input_query") or "")[:80].replace("\n", " ")
    response_snippet = (context.get("final_response") or "")[:80].replace("\n", " ")

    click.echo(f"\n{'─' * 72}")
    click.echo(f"  eval-output — {label}")
    click.echo(f"{'─' * 72}")
    click.echo(f"  Query    : {query_snippet}{'…' if len(context.get('input_query','')) > 80 else ''}")
    click.echo(f"  Response : {response_snippet}{'…' if len(context.get('final_response','')) > 80 else ''}")
    click.echo(f"{'─' * 72}")
    click.echo(f"  {'Metric':<30}  {'Score':>6}  Reasoning")
    click.echo(f"  {'─'*30}  {'─'*6}  {'─'*30}")
    for r in results:
        reasoning = (r.reasoning or "").replace("\n", " ")[:60]
        score_str = f"{r.value:.3f}" if r.error is None else f"ERR"
        click.echo(f"  {r.metric_id:<30}  {score_str:>6}  {reasoning}")
    click.echo(f"{'─' * 72}\n")


def _print_v2_table(results_dict: dict, label: str) -> None:
    """Print MCE v2 results in a human-readable table."""
    click.echo(f"\n{'─' * 72}")
    click.echo(f"  eval-output (MCE v2) — {label}")
    click.echo(f"{'─' * 72}")
    click.echo(f"  {'Metric':<30}  {'Score':>6}  Reasoning")
    click.echo(f"  {'─'*30}  {'─'*6}  {'─'*30}")
    for name, result in results_dict.items():
        value = result.get("value")
        error = result.get("error")
        reasoning = (result.get("reasoning") or "").replace("\n", " ")[:60]
        score_str = f"{value:.3f}" if value is not None and not error else "ERR"
        click.echo(f"  {name:<30}  {score_str:>6}  {reasoning}")
    click.echo(f"{'─' * 72}\n")

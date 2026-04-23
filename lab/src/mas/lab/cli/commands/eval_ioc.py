"""Click wrapper for ``mas-lab eval-ioc``."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import click


@click.command("eval-ioc")
@click.argument("log", type=Path, metavar="LOG")
@click.option("--source",
              type=click.Choice(["auto", "jsonl", "otel", "text"]),
              default="auto", show_default=True,
              help="Observability source format (default: auto-detect from file extension).")
@click.option("--overlay", default=None,
              help="Overlay name for display (e.g. baseline, full, mitigate-C2-ontology).")
@click.option("--fixture", type=Path, default=None,
              help="Path to incident fixture YAML (overrides default ground truth).")
@click.option("--compare", type=Path, multiple=True,
              help="Additional log files for side-by-side comparison.")
@click.option("--json", "output_json", is_flag=True, default=False,
              help="Output raw scores as JSON instead of the human-readable table.")
@click.option("-v", "--verbose", is_flag=True, default=False,
              help="Show per-challenge detail (L1/L2 evidence).")
def eval_ioc_cmd(log: Path, source: str, overlay: str | None, fixture: Path | None,
                 compare: tuple[Path, ...], output_json: bool, verbose: bool) -> None:
    """Score a run log against the 6 IoC cognitive challenges (no LLM needed).

    LOG can be a JSONL (EventRecorder), an OTLP JSON trace export, or a text
    exchange log.  Format is auto-detected from the file extension:
    .jsonl → JSONL, .json → OTel, anything else → legacy text scorer.
    """
    if not log.exists():
        click.echo(f"❌  Log file not found: {log}")
        raise SystemExit(1)

    # Determine source format.
    if source == "auto":
        if log.suffix == ".jsonl":
            source = "jsonl"
        elif log.suffix == ".json":
            source = "otel"
        else:
            source = "text"

    args = SimpleNamespace(overlay=overlay, fixture=fixture,
                           compare=list(compare) or None,
                           output_json=output_json, verbose=verbose)

    if source in ("jsonl", "otel"):
        _rc = _run_plugin(args, log, source)
    else:
        _rc = _run_text(args, log)

    raise SystemExit(_rc)


def _run_plugin(args: SimpleNamespace, log_path: Path, source: str) -> int:
    """Score using the eval_ioc_runner (JSONL / OTel traces)."""
    from mas.lab.eval_ioc_runner import (
        run_ioc_eval, format_ioc_table, format_ioc_json, format_ioc_compare,
    )

    def _score(path: Path, overlay: str | None) -> object | None:
        try:
            return run_ioc_eval(
                path,
                source=source,
                fixture_path=args.fixture,
                overlay=overlay or path.stem,
            )
        except ImportError as exc:
            click.echo(f"❌  {exc}")
            return None

    primary = _score(log_path, args.overlay)
    if primary is None:
        return 1

    if args.compare:
        all_results = [primary]
        for extra_path in args.compare:
            if not Path(extra_path).exists():
                click.echo(f"⚠️   Skipping missing file: {extra_path}")
                continue
            extra = _score(Path(extra_path), None)
            if extra is not None:
                all_results.append(extra)
        if args.output_json:
            import json as _json
            import dataclasses
            click.echo(_json.dumps([dataclasses.asdict(r) for r in all_results], indent=2))
        else:
            click.echo(format_ioc_compare(all_results))
    else:
        if args.output_json:
            click.echo(format_ioc_json(primary))
        else:
            click.echo(format_ioc_table(primary, verbose=args.verbose))
    return 0


def _run_text(args: SimpleNamespace, log_path: Path) -> int:
    """Score using the legacy text scorer (plain exchange logs)."""
    import json as _json

    from mas.lab.ioc_scorer import score_trace, render_table, compare_tables, IoCResult

    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    overlay_name = args.overlay or log_path.stem
    primary = score_trace(log_text, overlay=overlay_name, fixture_path=args.fixture)

    if args.compare:
        all_results: list[IoCResult] = [primary]
        for extra_path in args.compare:
            if not Path(extra_path).exists():
                click.echo(f"⚠️   Skipping missing file: {extra_path}")
                continue
            extra_text = Path(extra_path).read_text(encoding="utf-8", errors="replace")
            all_results.append(
                score_trace(extra_text, overlay=Path(extra_path).stem,
                            fixture_path=args.fixture)
            )
        if args.output_json:
            import dataclasses
            click.echo(_json.dumps([dataclasses.asdict(r) for r in all_results], indent=2))
        else:
            click.echo(compare_tables(all_results))
    else:
        if args.output_json:
            import dataclasses
            click.echo(_json.dumps(dataclasses.asdict(primary), indent=2))
        else:
            click.echo(render_table(primary, verbose=args.verbose))
    return 0

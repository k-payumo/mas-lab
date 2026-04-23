"""mas-ctl debug — rewind and replay from snapshots (D3).

Usage::

    mas-ctl debug rewind <step_id> [--snapshot-dir ./snapshots] [--constraint "..."]

Loads a snapshot at the given step, injects a negative constraint, and
prints the reconstructed state ready for resumption.
"""
from __future__ import annotations

import json
from pathlib import Path

import click


@click.group()
def group() -> None:
    """Debug tools: rewind, inspect snapshots, replay."""


@group.command()
@click.argument("step_id", type=int)
@click.option(
    "--snapshot-dir",
    type=click.Path(exists=True, file_okay=False),
    default=None,
    help="Directory containing snapshot JSON files (default: ./snapshots)",
)
@click.option(
    "--constraint",
    type=str,
    default=None,
    help="Negative constraint to inject (e.g., 'do NOT use web search')",
)
@click.option(
    "--run-id",
    type=str,
    default=None,
    help="Specific run_id to load. Defaults to latest.",
)
@click.option("--dry-run", is_flag=True, help="Print state without resuming.")
def rewind(
    step_id: int,
    snapshot_dir: str | None,
    constraint: str | None,
    run_id: str | None,
    dry_run: bool,
) -> None:
    """Rewind to a snapshot at STEP_ID and optionally inject a negative constraint.

    Loads the pre-tool snapshot at the given step, applies the negative
    constraint (if provided), and prints the reconstructed state.
    """
    snap_path = Path(snapshot_dir) if snapshot_dir else Path("snapshots")

    if not snap_path.exists():
        click.echo(f"Snapshot directory not found: {snap_path}", err=True)
        raise SystemExit(1)

    # Discover snapshot files
    snapshot_files = sorted(snap_path.glob("*.json"))
    if not snapshot_files:
        click.echo(f"No snapshot files found in {snap_path}", err=True)
        raise SystemExit(1)

    # Find matching snapshot
    matched = _find_snapshot(snapshot_files, step_id, run_id)
    if matched is None:
        click.echo(
            f"No snapshot found for step_id={step_id}"
            + (f", run_id={run_id}" if run_id else ""),
            err=True,
        )
        raise SystemExit(1)

    click.echo(f"Loaded snapshot from: {matched['_file']}")
    click.echo(f"  step_index: {matched.get('step_index')}")
    click.echo(f"  boundary:   {matched.get('boundary')}")
    click.echo(f"  tool_name:  {matched.get('tool_name', 'n/a')}")
    click.echo(f"  run_id:     {matched.get('run_id', 'n/a')}")

    # Inject negative constraint
    if constraint:
        agent_state = matched.get("agent_state", {})
        constraints = agent_state.get("negative_constraints", [])
        constraints.append(constraint)
        agent_state["negative_constraints"] = constraints
        click.echo(f"  constraint: {constraint}")

    if dry_run:
        click.echo("\n--- Reconstructed state (dry-run) ---")
        # Remove internal metadata
        export = {k: v for k, v in matched.items() if k != "_file"}
        click.echo(json.dumps(export, indent=2, default=str))
    else:
        click.echo("\nState ready for resumption.")
        click.echo("Use: agent-runtime resume --state <state-file>")


@group.command()
@click.option(
    "--snapshot-dir",
    type=click.Path(exists=True, file_okay=False),
    default=None,
    help="Directory containing snapshot JSON files.",
)
@click.option("--run-id", type=str, default=None, help="Filter by run_id.")
def list_snapshots(snapshot_dir: str | None, run_id: str | None) -> None:
    """List available snapshots."""
    snap_path = Path(snapshot_dir) if snapshot_dir else Path("snapshots")
    if not snap_path.exists():
        click.echo(f"Snapshot directory not found: {snap_path}", err=True)
        raise SystemExit(1)

    files = sorted(snap_path.glob("*.json"))
    if not files:
        click.echo("No snapshots found.")
        return

    for f in files:
        try:
            data = json.loads(f.read_text())
            rid = data.get("run_id", "?")
            step = data.get("step_index", "?")
            boundary = data.get("boundary", "?")
            tool = data.get("tool_name", "n/a")
            if run_id and rid != run_id:
                continue
            click.echo(f"  {f.name}  step={step}  boundary={boundary}  tool={tool}  run={rid}")
        except (json.JSONDecodeError, OSError):
            click.echo(f"  {f.name}  (unreadable)")


def _find_snapshot(
    files: list[Path], step_id: int, run_id: str | None
) -> dict | None:
    """Find a snapshot matching step_id (and optionally run_id)."""
    candidates = []
    for f in files:
        try:
            data = json.loads(f.read_text())
        except (json.JSONDecodeError, OSError):
            continue

        if data.get("step_index") != step_id:
            continue
        if run_id and data.get("run_id") != run_id:
            continue

        data["_file"] = str(f)
        candidates.append(data)

    if not candidates:
        return None

    # Prefer "pre" boundary snapshots for rewind
    for c in candidates:
        if c.get("boundary") == "pre":
            return c
    return candidates[0]

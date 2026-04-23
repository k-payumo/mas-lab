"""benchmark group — manage benchmark run artefacts and trace-cache.

Sub-groups
----------
cache
    prune       Remove orphaned trace-cache entries (not pointed to by any .run_ref).
    rm-ref      Remove a .run_ref file from a specific run output directory.

run
    show HASH   Describe a trace-cache entry and list every experiment that references it.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import click


# ---------------------------------------------------------------------------
# Path helpers (intentionally self-contained — no mas.lab dependency)
# ---------------------------------------------------------------------------

def _trace_cache_dir() -> Path:
    """Resolve the trace-cache root using the same env-var convention as mas.lab.paths."""
    raw_tc = os.environ.get("MAS_TRACE_CACHE", "").strip()
    if raw_tc:
        return Path(raw_tc).expanduser()
    raw_root = os.environ.get("MAS_DATA_ROOT", "").strip()
    base = Path(raw_root).expanduser() if raw_root else Path.home() / "mas-data"
    return base / "trace-cache"


def _benchmark_root() -> Path:
    raw = os.environ.get("MAS_BENCHMARK_ROOT", "").strip()
    if raw:
        return Path(raw).expanduser()
    raw_root = os.environ.get("MAS_DATA_ROOT", "").strip()
    base = Path(raw_root).expanduser() if raw_root else Path.home() / "mas-data"
    return base / "benchmarks"


# ---------------------------------------------------------------------------
# Core logic helpers
# ---------------------------------------------------------------------------

def _iter_run_refs(search_paths: list[Path]) -> Iterator[tuple[Path, str]]:
    """Yield ``(run_ref_path, hash_value)`` for every ``.run_ref`` found recursively."""
    for base in search_paths:
        if not base.exists():
            continue
        for p in base.rglob(".run_ref"):
            try:
                h = p.read_text().strip()
                if h:
                    yield p, h
            except OSError:
                pass


def _all_referenced_hashes(search_paths: list[Path]) -> set[str]:
    return {h for _, h in _iter_run_refs(search_paths)}


def _cache_entry_age_hours(entry: Path) -> float | None:
    """Return age in hours of a trace-cache entry, or None if unknown."""
    run_json = entry / "run.json"
    if not run_json.exists():
        return None
    try:
        data = json.loads(run_json.read_text())
        created_at = data.get("created_at")
        if created_at:
            dt = datetime.fromisoformat(created_at.rstrip("Z")).replace(
                tzinfo=timezone.utc
            )
            diff = datetime.now(timezone.utc) - dt
            return diff.total_seconds() / 3600.0
    except Exception:
        pass
    return None


def _default_search_paths() -> list[Path]:
    """Default scan roots: cwd + MAS_BENCHMARK_ROOT."""
    paths = [Path.cwd()]
    bm = _benchmark_root()
    if bm.exists() and bm not in paths:
        paths.append(bm)
    return paths


# ---------------------------------------------------------------------------
# CLI groups
# ---------------------------------------------------------------------------

@click.group()
def group() -> None:
    """Manage benchmark runs, trace-cache, and provenance artefacts."""


# ─── cache sub-group ────────────────────────────────────────────────────────

@group.group("cache")
def cache_group() -> None:
    """Inspect and clean the trace-cache."""


@cache_group.command("prune")
@click.option(
    "--search", "-s", "search_paths",
    multiple=True, metavar="PATH",
    help="Directory to scan for .run_ref files (repeatable). "
         "Defaults to CWD + $MAS_BENCHMARK_ROOT.",
)
@click.option(
    "--age", "-a", "min_age_hours",
    type=float, default=None, metavar="HOURS",
    help="Skip cache entries younger than HOURS (protect in-flight runs).",
)
@click.option(
    "--yes", "-y", "confirmed",
    is_flag=True, default=False,
    help="Actually remove entries (default is a dry-run).",
)
@click.option(
    "--include-unresolved", "include_unresolved",
    is_flag=True, default=False,
    help="Also prune entries whose age cannot be determined (no run.json). "
         "Default: keep them.",
)
def prune_cmd(
    search_paths: tuple[str, ...],
    min_age_hours: float | None,
    confirmed: bool,
    include_unresolved: bool,
) -> None:
    """Remove orphaned trace-cache entries not referenced by any .run_ref.

    An entry is an *orphan* when no .run_ref file in the search scope contains
    its hash.  By default this is a dry-run; pass --yes to delete.

    \b
    Examples:
      # Show orphans younger than 2 days old
      mas-ctl benchmark cache prune --age 48

      # Prune orphans older than 1 week (safe — won't touch recent runs)
      mas-ctl benchmark cache prune --age 168 --yes

      # Prune ALL orphans found under a specific lab
      mas-ctl benchmark cache prune --search examples/trip-planner --yes
    """
    resolved_search = (
        [Path(p).expanduser().resolve() for p in search_paths]
        if search_paths
        else _default_search_paths()
    )
    cache_root = _trace_cache_dir()

    if not cache_root.exists():
        click.echo(f"Trace-cache does not exist: {cache_root}")
        return

    click.echo(f"Trace-cache : {cache_root}")
    click.echo(f"Scan paths  : {', '.join(str(p) for p in resolved_search)}")
    if min_age_hours is not None:
        click.echo(f"Min age     : {min_age_hours:.1f} h (younger entries are kept)")

    referenced = _all_referenced_hashes(resolved_search)
    click.echo(f"Referenced hashes found : {len(referenced)}")

    all_entries = [e for e in cache_root.iterdir() if e.is_dir()]
    orphans: list[Path] = []
    skipped_young: list[Path] = []
    skipped_unknown: list[Path] = []

    for entry in sorted(all_entries):
        h = entry.name
        if h in referenced:
            continue
        age = _cache_entry_age_hours(entry)
        if age is None and not include_unresolved:
            skipped_unknown.append(entry)
            continue
        if min_age_hours is not None and age is not None and age < min_age_hours:
            skipped_young.append(entry)
            continue
        orphans.append(entry)

    if not orphans:
        click.echo("No orphaned entries to remove.")
        if skipped_young:
            click.echo(
                f"  {len(skipped_young)} entr{'y' if len(skipped_young) == 1 else 'ies'} "
                f"skipped (younger than {min_age_hours:.1f} h)."
            )
        if skipped_unknown:
            click.echo(
                f"  {len(skipped_unknown)} entr{'y' if len(skipped_unknown) == 1 else 'ies'} "
                "skipped (no run.json — pass --include-unresolved to prune anyway)."
            )
        return

    # Pretty-print what would be / will be removed
    action = click.style("REMOVING", fg="red") if confirmed else click.style("DRY-RUN", fg="yellow")
    total_bytes = 0
    for entry in orphans:
        size = sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())
        total_bytes += size
        age = _cache_entry_age_hours(entry)
        age_str = f"{age:.0f} h" if age is not None else "unknown age"
        click.echo(f"  [{action}] {entry.name}  ({_human_bytes(size)}, {age_str})")

    click.echo(
        f"\n{'Removing' if confirmed else 'Would remove'} "
        f"{len(orphans)} entr{'y' if len(orphans) == 1 else 'ies'} "
        f"({_human_bytes(total_bytes)} total)."
    )
    if skipped_young:
        click.echo(
            f"  {len(skipped_young)} entr{'y' if len(skipped_young) == 1 else 'ies'} "
            f"kept (younger than {min_age_hours:.1f} h)."
        )
    if skipped_unknown:
        click.echo(
            f"  {len(skipped_unknown)} entr{'y' if len(skipped_unknown) == 1 else 'ies'} "
            "kept (no run.json — pass --include-unresolved to prune anyway)."
        )

    if confirmed:
        import shutil
        for entry in orphans:
            shutil.rmtree(entry, ignore_errors=True)
        click.echo(click.style("Done.", fg="green"))
    else:
        click.echo(click.style("\nPass --yes to actually remove.", fg="yellow"))


@cache_group.command("rm-ref")
@click.argument("run_dir", metavar="RUNDIR")
@click.option(
    "--purge", is_flag=True, default=False,
    help="Also delete the trace-cache entry if no other .run_ref points to it.",
)
@click.option(
    "--search", "-s", "search_paths",
    multiple=True, metavar="PATH",
    help=(
        "Extra directories to scan when checking whether the hash is still "
        "referenced by other .run_ref files (only relevant with --purge). "
        "Defaults to CWD + $MAS_BENCHMARK_ROOT."
    ),
)
def rm_ref_cmd(run_dir: str, purge: bool, search_paths: tuple[str, ...]) -> None:
    """Remove the .run_ref file from RUNDIR.

    RUNDIR is the per-run experiment directory that contains the .run_ref
    pointer (e.g. ``output/01-semantic-grouping/baseline/item1/r1``).

    With --purge, the referenced trace-cache entry is also deleted if no
    other .run_ref anywhere still points to that hash.

    \b
    Examples:
      mas-ctl benchmark cache rm-ref output/01-semantic-grouping/baseline/item1/r1
      mas-ctl benchmark cache rm-ref output/01-semantic-grouping/baseline/item1/r1 --purge
    """
    rdir = Path(run_dir).expanduser().resolve()
    ref_file = rdir / ".run_ref"

    if not ref_file.exists():
        click.echo(f"No .run_ref found in {rdir}")
        raise SystemExit(1)

    run_hash = ref_file.read_text().strip()
    click.echo(f"Removing .run_ref from : {rdir}")
    click.echo(f"  Hash : {run_hash}")

    ref_file.unlink()
    click.echo(click.style("  .run_ref removed.", fg="green"))

    if purge:
        resolved_search = (
            [Path(p).expanduser().resolve() for p in search_paths]
            if search_paths
            else _default_search_paths()
        )
        # Exclude rdir itself from the scan (we just removed its ref)
        still_referenced = {
            h
            for p, h in _iter_run_refs(resolved_search)
            if p.parent.resolve() != rdir
        }
        if run_hash in still_referenced:
            click.echo(
                "  Trace-cache entry still referenced by other .run_ref files — not removed."
            )
        else:
            cache_entry = _trace_cache_dir() / run_hash
            if cache_entry.exists():
                import shutil
                shutil.rmtree(cache_entry, ignore_errors=True)
                click.echo(click.style(f"  Trace-cache entry {run_hash} purged.", fg="red"))
            else:
                click.echo(f"  Cache entry {run_hash} not found (already gone?).")


# ─── run sub-group ──────────────────────────────────────────────────────────

@group.group("run")
def run_group() -> None:
    """Inspect benchmark run records."""


@run_group.command("show")
@click.argument("run_hash", metavar="HASH")
@click.option(
    "--search", "-s", "search_paths",
    multiple=True, metavar="PATH",
    help="Directory to scan for .run_ref files (repeatable). "
         "Defaults to CWD + $MAS_BENCHMARK_ROOT.",
)
def run_show_cmd(run_hash: str, search_paths: tuple[str, ...]) -> None:
    """Show details of a trace-cache entry and which experiments reference it.

    HASH is the 20-character run hash (e.g. ``2c2fea40b8f520dd4979``).

    Scans all .run_ref files in the search scope to identify which
    experiment output dirs point to this cached run.

    \b
    Examples:
      mas-ctl benchmark run show 2c2fea40b8f520dd4979
      mas-ctl benchmark run show 2c2fea40b8f520dd4979 --search examples/trip-planner
    """
    cache_root = _trace_cache_dir()
    entry = cache_root / run_hash

    click.echo(f"Trace-cache : {cache_root}")
    click.echo(f"Hash        : {run_hash}")
    click.echo()

    # ── cache entry info ────────────────────────────────────────────────────
    if not entry.exists():
        click.echo(click.style("  Cache entry does not exist.", fg="yellow"))
    else:
        click.echo(click.style("Cache entry", bold=True))
        run_json = entry / "run.json"
        if run_json.exists():
            try:
                data = json.loads(run_json.read_text())
                _print_kv("  Prompt    ", data.get("prompt", ""))
                _print_kv("  Model     ", data.get("model", ""))
                _print_kv("  API base  ", data.get("api_base", ""))
                _print_kv("  Item ID   ", data.get("item_id", ""))
                _print_kv("  Run index ", data.get("run_idx", ""))
                _print_kv("  Created   ", data.get("created_at", ""))
            except Exception as exc:
                click.echo(f"  (could not read run.json: {exc})")
        else:
            click.echo("  (no run.json — cache entry may be incomplete)")

        # event count
        events_file = entry / "traces" / "events.jsonl"
        if events_file.exists():
            with open(events_file) as fh:
                n = sum(1 for _ in fh)
            _print_kv("  Events    ", str(n))
        else:
            click.echo("  (no traces/events.jsonl)")

    # ── referencing experiments ─────────────────────────────────────────────
    click.echo()
    click.echo(click.style("Referencing .run_ref files", bold=True))

    resolved_search = (
        [Path(p).expanduser().resolve() for p in search_paths]
        if search_paths
        else _default_search_paths()
    )
    refs = [(p, h) for p, h in _iter_run_refs(resolved_search) if h == run_hash]

    if not refs:
        click.echo("  None found (hash may be an orphan).")
    else:
        for ref_path, _ in sorted(refs):
            run_dir = ref_path.parent
            click.echo(f"  {run_dir}")
            run_info_path = run_dir / "run_info.json"
            if run_info_path.exists():
                try:
                    info = json.loads(run_info_path.read_text())
                    exp = info.get("experiment", "?")
                    scenario = info.get("scenario", "?")
                    item = info.get("item_id", "?")
                    status = info.get("status", "?")
                    elapsed = info.get("elapsed_ms", "?")
                    click.echo(
                        f"    experiment={exp}  scenario={scenario}  "
                        f"item={item}  status={status}  elapsed={elapsed}ms"
                    )
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _human_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n //= 1024
    return f"{n:.0f} TB"


def _print_kv(label: str, value: str) -> None:
    max_len = 60
    v = str(value)
    if len(v) > max_len:
        v = v[:max_len] + "…"
    click.echo(f"{label}: {v}")

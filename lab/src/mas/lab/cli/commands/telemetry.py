"""``mas-lab telemetry`` CLI — convert and push MAS traces to an OTel collector."""
from __future__ import annotations

import json
import sys

import click


@click.group("telemetry")
def telemetry_group() -> None:
    """Telemetry utilities: convert and push traces to an OTel collector."""


@telemetry_group.command("push")
@click.argument("trace_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--endpoint", "-e",
    default="http://localhost:4318",
    show_default=True,
    help="OTLP HTTP collector endpoint (must accept POST /v1/traces JSON).",
)
@click.option(
    "--service-name", "-s",
    default="agent-runtime",
    show_default=True,
    help="service.name resource attribute.",
)
@click.option(
    "--batch-size",
    default=200,
    show_default=True,
    help="Number of spans per HTTP request.",
)
@click.option(
    "--dry-run", is_flag=True,
    help="Convert and print a summary but do not send anything.",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print result as JSON (useful for scripting).",
)
def push_cmd(
    trace_file: str,
    endpoint: str,
    service_name: str,
    batch_size: int,
    dry_run: bool,
    json_out: bool,
) -> None:
    """Convert TRACE_FILE to OTLP and push to an OTel collector.

    TRACE_FILE may be:

    \b
    * MAS events.jsonl  (kind/timestamp/run_id schema — auto-detected)
    * OTel SDK spans.jsonl  (context.trace_id schema — auto-detected)

    Examples:

    \b
        mas-lab telemetry push logs/events.jsonl --endpoint http://otel:4318
        mas-lab telemetry push traces/events.jsonl --dry-run
    """
    from mas.lab.telemetry.otlp_push import push_file

    result = push_file(
        path=trace_file,
        endpoint=endpoint,
        service_name=service_name,
        dry_run=dry_run,
        batch_size=batch_size,
    )

    if json_out:
        click.echo(json.dumps(result, indent=2))
    else:
        status_color = {
            "ok": "green",
            "dry-run": "cyan",
            "error": "red",
        }.get(result["status"], "white")

        click.secho(
            f"[{result['status'].upper()}] {result['spans']} spans"
            f" / {result['batches']} batch(es)",
            fg=status_color,
        )
        click.echo(result["detail"])

    if result["status"] == "error":
        sys.exit(1)


@telemetry_group.command("show")
@click.argument("trace_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--filter", "-f", "event_filter",
    default=None,
    help="Filter events by kind prefix (e.g. 'tool_call', 'memory_', 'llm_call').",
)
@click.option(
    "--format", "out_format",
    type=click.Choice(["text", "json"]),
    default="text",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--limit", "-n",
    type=int,
    default=None,
    help="Show at most N events.",
)
def show_cmd(
    trace_file: str,
    event_filter: str | None,
    out_format: str,
    limit: int | None,
) -> None:
    """Show a summary and events from a TRACE_FILE (events.jsonl).

    Without --filter, prints a session summary (agent count, turn count,
    duration, tool calls, memory accesses).

    With --filter, prints matching events.

    \b
    Examples:
        mas-lab telemetry show logs/events.jsonl
        mas-lab telemetry show logs/events.jsonl --filter tool_call
        mas-lab telemetry show logs/events.jsonl --filter memory_ --format json
    """
    from pathlib import Path
    import json as _json

    events = []
    with open(trace_file) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(_json.loads(line))
            except _json.JSONDecodeError:
                continue

    if not events:
        click.echo("No events found.")
        return

    # Apply filter
    if event_filter:
        events = [
            e for e in events
            if (e.get("kind", "") or e.get("event", "")).startswith(event_filter)
        ]

    if limit is not None:
        events = events[:limit]

    if out_format == "json":
        for e in events:
            click.echo(_json.dumps(e, default=str))
        return

    # Text output: summary if no filter, event list otherwise
    if not event_filter:
        # Session summary
        agents = set()
        kinds: dict[str, int] = {}
        first_ts = None
        last_ts = None
        for e in events:
            agent = e.get("agent_id") or e.get("agent")
            if agent:
                agents.add(agent)
            kind = e.get("kind") or e.get("event") or "unknown"
            kinds[kind] = kinds.get(kind, 0) + 1
            ts = e.get("timestamp")
            if ts:
                if first_ts is None or ts < first_ts:
                    first_ts = ts
                if last_ts is None or ts > last_ts:
                    last_ts = ts

        click.echo(f"Trace: {trace_file}")
        click.echo(f"Events: {len(events)}")
        if agents:
            click.echo(f"Agents: {', '.join(sorted(agents))}")
        if first_ts and last_ts:
            click.echo(f"Time range: {first_ts} → {last_ts}")
        click.echo()
        click.echo("Event breakdown:")
        for kind, count in sorted(kinds.items(), key=lambda x: -x[1]):
            click.echo(f"  {kind:40s} {count:>5d}")
    else:
        for e in events:
            kind = e.get("kind") or e.get("event") or "?"
            agent = e.get("agent_id") or e.get("agent") or ""
            ts = e.get("timestamp", "")
            # Compact one-liner per event
            detail_parts = []
            for key in ("tool", "query", "args", "dp_state", "results_count", "score"):
                if key in e:
                    val = e[key]
                    if isinstance(val, dict):
                        val = _json.dumps(val, default=str)
                    detail_parts.append(f"{key}={val}")
            detail = "  ".join(detail_parts) if detail_parts else ""
            click.echo(f"[{ts}] {kind:30s} agent={agent:20s} {detail}")

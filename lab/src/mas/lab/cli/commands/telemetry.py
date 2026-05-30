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
    "--app-name", "app_name",
    default=None,
    help=(
        "Override service.name resource attribute (takes precedence over --service-name). "
        "Useful to tag a re-exported trace with a distinct app identity, "
        "e.g. 'mas-lab-import-test-001'. Default: no override."
    ),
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
    app_name: str | None,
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

    effective_service_name = app_name if app_name else service_name
    result = push_file(
        path=trace_file,
        endpoint=endpoint,
        service_name=effective_service_name,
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


@telemetry_group.group("apps")
def apps_group() -> None:
    """Application-level queries (ClickHouse OTel)."""


@apps_group.command("list")
@click.option("--host", default=None, help="ClickHouse host (overrides config/env).")
@click.option("--port", type=int, default=None, help="ClickHouse HTTP port (default 8123).")
@click.option("--user", default=None, help="ClickHouse user (overrides config/env).")
@click.option("--password", default=None, help="ClickHouse password (overrides config/env).")
@click.option("--database", default=None, help="ClickHouse database (overrides config/env).")
@click.option("--table", default="otel_traces", show_default=True, help="OTel traces table name.")
@click.option("--start-service", is_flag=True, help="Start the 'clickhouse' service via mas-lab before querying.")
@click.option("--json-output", "json_out", is_flag=True, help="Print result as JSON list.")
def list_apps_cmd(
    host: str | None,
    port: int | None,
    user: str | None,
    password: str | None,
    database: str | None,
    table: str,
    start_service: bool,
    json_out: bool,
) -> None:
    """List ServiceName × application_id pairs from the OTel ClickHouse table.

    Groups spans by ``(ServiceName, application_id)`` and shows counts.
    ``application_id`` is a custom column set by the MAS SDK (distinct from
    ``ServiceName``).  Rows where ``application_id`` is empty or NULL are
    included and displayed as ``(empty)``.

    Connection parameters are resolved: CLI flags → ~/.mas-lab/connections.yaml
    → CLICKHOUSE_* env vars → built-in defaults (localhost:8123).

    \b
    Examples:
        mas-lab telemetry apps list
        mas-lab telemetry apps list --user admin --password admin
        mas-lab telemetry apps list --start-service --json-output
    """
    import base64
    import urllib.error
    import urllib.parse
    import urllib.request

    from mas.lab.connections import ensure_service_running, resolve_clickhouse_conn

    if start_service:
        click.echo("Starting ClickHouse service…")
        try:
            ensure_service_running("clickhouse")
            click.echo("ClickHouse service is up.")
        except RuntimeError as exc:
            click.secho(f"[WARNING] Could not start service: {exc}", fg="yellow", err=True)

    conn = resolve_clickhouse_conn(host=host, port=port, user=user, database=database)
    if password is not None:
        conn["password"] = password

    query = (
        f"SELECT ServiceName, application_id, count() AS n "
        f"FROM {conn['database']}.{table} "
        f"GROUP BY ServiceName, application_id "
        f"ORDER BY ServiceName, application_id "
        f"FORMAT TSV"
    )
    params = urllib.parse.urlencode({"query": query})
    url = f"http://{conn['host']}:{conn['port']}/?{params}"

    req = urllib.request.Request(url)
    if conn["user"] or conn["password"]:
        creds = base64.b64encode(f"{conn['user']}:{conn['password']}".encode()).decode()
        req.add_header("Authorization", f"Basic {creds}")

    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read().decode().strip()
    except urllib.error.URLError as exc:
        click.secho(
            f"[ERROR] Could not connect to ClickHouse at "
            f"{conn['host']}:{conn['port']}: {exc}",
            fg="red",
        )
        click.echo("Tip: run with --start-service, or check your connection config.")
        raise SystemExit(1)

    rows = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) >= 3:
            svc = parts[0]
            raw_app = parts[1]
            app_id = None if raw_app in ("", r"\N") else raw_app
            try:
                n = int(parts[2])
            except ValueError:
                n = 0
            rows.append({"service_name": svc, "application_id": app_id, "count": n})

    if json_out:
        click.echo(json.dumps(rows, indent=2))
    else:
        if rows:
            svc_w   = max(len("SERVICE_NAME"),   max(len(r["service_name"]) for r in rows))
            app_w   = max(len("APPLICATION_ID"), max(len(r["application_id"] or "(empty)") for r in rows))
            count_w = max(len("COUNT"),           max(len(str(r["count"])) for r in rows))
            click.echo(
                f"  {'SERVICE_NAME':<{svc_w}}  {'APPLICATION_ID':<{app_w}}  {'COUNT':>{count_w}}"
            )
            click.echo(f"  {'-'*svc_w}  {'-'*app_w}  {'-'*count_w}")
            for r in rows:
                app_id_disp = r["application_id"] if r["application_id"] is not None else "(empty)"
                click.echo(f"  {r['service_name']:<{svc_w}}  {app_id_disp:<{app_w}}  {r['count']:>{count_w}}")
        else:
            click.secho(
                f"No rows found in {table} — table may be empty or not yet created.",
                fg="yellow",
            )


# ---------------------------------------------------------------------------
# mas-lab telemetry dump
# ---------------------------------------------------------------------------

def _ns_to_isoformat(ns: int) -> str:
    """Convert Unix nanoseconds to ISO-8601 string (microsecond precision)."""
    import datetime
    us = ns // 1000
    dt = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(microseconds=us)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


def _ch_status_to_sdk(code: str) -> str:
    """Map ClickHouse OTel StatusCode strings to SDK status_code strings."""
    code = code.upper()
    if "OK" in code:
        return "OK"
    if "ERROR" in code:
        return "ERROR"
    return "UNSET"


def _ch_row_to_sdk_span(row: dict) -> dict:
    """Convert one ClickHouse otel_traces row to otel_sdk_spans.jsonl format."""
    start_ns = int(row["StartNs"])
    duration  = int(row.get("Duration", 0))
    end_ns    = start_ns + duration

    trace_id  = "0x" + row["TraceId"].lower()
    span_id   = "0x" + row["SpanId"].lower()
    parent_id = ("0x" + row["ParentSpanId"].lower()) if row.get("ParentSpanId") else None

    attrs = dict(row.get("SpanAttributes") or {})
    resource_attrs = dict(row.get("ResourceAttributes") or {})
    resource_attrs.setdefault("service.name", row.get("ServiceName", ""))

    return {
        "name": row["SpanName"],
        "context": {
            "trace_id": trace_id,
            "span_id":  span_id,
            "trace_state": "[]",
        },
        "kind":      f"SpanKind.INTERNAL",
        "parent_id": parent_id,
        "start_time": _ns_to_isoformat(start_ns),
        "end_time":   _ns_to_isoformat(end_ns),
        "status": {
            "status_code": _ch_status_to_sdk(row.get("StatusCode", "")),
        },
        "attributes": attrs,
        "events":  [],
        "links":   [],
        "resource": {
            "attributes": resource_attrs,
            "schema_url": "",
        },
    }


# ---------------------------------------------------------------------------
# Shared ClickHouse connection options (reused by list-sessions / list-traces)
# ---------------------------------------------------------------------------

def _ch_conn_options(fn):
    """Decorator: attach standard ClickHouse connection options to a command."""
    for opt in reversed([
        click.option("--host",     default=None, help="ClickHouse host."),
        click.option("--port",     type=int, default=None, help="ClickHouse HTTP port."),
        click.option("--user",     default=None, help="ClickHouse user."),
        click.option("--password", default=None, help="ClickHouse password."),
        click.option("--database", default=None, help="ClickHouse database."),
        click.option("--table",    default="otel_traces", show_default=True,
                     help="OTel traces table."),
        click.option("--json-output", "json_out", is_flag=True,
                     help="Print result as JSON."),
    ]):
        fn = opt(fn)
    return fn


def _ch_request(conn: dict, query: str) -> str:
    """Run a ClickHouse query and return the raw response body."""
    import base64
    import urllib.error
    import urllib.parse
    import urllib.request

    params = urllib.parse.urlencode({"query": query})
    url = f"http://{conn['host']}:{conn['port']}/?{params}"
    req = urllib.request.Request(url)
    if conn.get("user") or conn.get("password"):
        creds = base64.b64encode(
            f"{conn['user']}:{conn['password']}".encode()
        ).decode()
        req.add_header("Authorization", f"Basic {creds}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode()
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            click.secho(
                f"[ERROR] ClickHouse auth failed at {conn['host']}:{conn['port']}"
                f" (user={conn['user']!r}). Set CLICKHOUSE_PASSWORD or pass --password.",
                fg="red",
            )
        else:
            click.secho(f"[ERROR] ClickHouse HTTP {exc.code}: {exc}", fg="red")
        raise SystemExit(1)
    except urllib.error.URLError as exc:
        click.secho(
            f"[ERROR] Cannot connect to ClickHouse at {conn['host']}:{conn['port']}: {exc}",
            fg="red",
        )
        raise SystemExit(1)


# ---------------------------------------------------------------------------
# mas-lab telemetry list-sessions
# ---------------------------------------------------------------------------

@telemetry_group.group("sessions")
def sessions_group() -> None:
    """Session-level queries (ClickHouse OTel)."""


@sessions_group.command("list")
@click.option("--app-name", default=None, help="Filter by ServiceName.")
@click.option(
    "--attr-key", default="mas.session.id", show_default=True,
    help="SpanAttribute key holding the session ID (e.g. 'session.id').",
)
@click.option("--limit", default=20, show_default=True, help="Max rows to return.")
@_ch_conn_options
def list_sessions_cmd(
    app_name: str | None,
    attr_key: str,
    limit: int,
    host: str | None,
    port: int | None,
    user: str | None,
    password: str | None,
    database: str | None,
    table: str,
    json_out: bool,
) -> None:
    """List sessions available in the OTel ClickHouse table.

    Groups spans by the session attribute key (default: mas.session.id) and
    shows span count and last-seen timestamp per session.

    \b
    Examples:
        mas-lab telemetry sessions list
        mas-lab telemetry sessions list --app-name noa-trip-planner-mas --attr-key session.id
        mas-lab telemetry sessions list --limit 5 --json-output
    """
    from mas.lab.connections import resolve_clickhouse_conn

    conn = resolve_clickhouse_conn(host=host, port=port, user=user, database=database)
    if password is not None:
        conn["password"] = password

    app_filter = f" AND ServiceName = '{app_name}'" if app_name else ""
    db_table = f"{conn['database']}.{table}"
    safe_key = attr_key.replace("'", "\\'")

    query = (
        f"SELECT SpanAttributes['{safe_key}'] AS sid, ServiceName, "
        f"count() AS n, max(Timestamp) AS last "
        f"FROM {db_table} "
        f"WHERE SpanAttributes['{safe_key}'] != ''{app_filter} "
        f"GROUP BY sid, ServiceName ORDER BY last DESC "
        f"LIMIT {limit} FORMAT JSONEachRow"
    )

    body = _ch_request(conn, query)
    rows = [json.loads(line) for line in body.splitlines() if line.strip()]

    if json_out:
        click.echo(json.dumps(rows, indent=2))
        return

    if not rows:
        click.secho(
            f"No sessions found (attr_key='{attr_key}') in {db_table}.",
            fg="yellow",
        )
        return

    click.echo(
        f"Found {len(rows)} session(s) in {conn['host']}:{conn['port']}"
        f"/{db_table} [attr={attr_key}]:"
    )
    for row in rows:
        click.echo(
            f"  [{row['last'][:19]}]  {row['sid']:<50}  "
            f"n={row['n']}  app={row['ServiceName']}"
        )


# ---------------------------------------------------------------------------
# mas-lab telemetry list-traces
# ---------------------------------------------------------------------------

@telemetry_group.group("traces")
def traces_group() -> None:
    """Trace-level queries (ClickHouse OTel)."""


@traces_group.command("list")
@click.option("--app-name", default=None, help="Filter by ServiceName.")
@click.option("--limit", default=20, show_default=True, help="Max rows to return.")
@_ch_conn_options
def list_traces_cmd(
    app_name: str | None,
    limit: int,
    host: str | None,
    port: int | None,
    user: str | None,
    password: str | None,
    database: str | None,
    table: str,
    json_out: bool,
) -> None:
    """List distinct trace IDs in the OTel ClickHouse table.

    Use --app-name to scope to one application.  The TraceId can be passed
    directly to ``mas-lab telemetry dump --by trace``.

    \b
    Examples:
        mas-lab telemetry traces list
        mas-lab telemetry traces list --app-name test-export-prod
        mas-lab telemetry traces list --limit 5 --json-output
    """
    from mas.lab.connections import resolve_clickhouse_conn

    conn = resolve_clickhouse_conn(host=host, port=port, user=user, database=database)
    if password is not None:
        conn["password"] = password

    app_filter = f" WHERE ServiceName = '{app_name}'" if app_name else ""
    db_table = f"{conn['database']}.{table}"

    query = (
        f"SELECT TraceId, ServiceName, count() AS n, max(Timestamp) AS last "
        f"FROM {db_table}{app_filter} "
        f"GROUP BY TraceId, ServiceName ORDER BY last DESC "
        f"LIMIT {limit} FORMAT JSONEachRow"
    )

    body = _ch_request(conn, query)
    rows = [json.loads(line) for line in body.splitlines() if line.strip()]

    if json_out:
        click.echo(json.dumps(rows, indent=2))
        return

    if not rows:
        click.secho(f"No traces found in {db_table}.", fg="yellow")
        return

    click.echo(
        f"Found {len(rows)} trace(s) in {conn['host']}:{conn['port']}/{db_table}:"
    )
    for row in rows:
        click.echo(
            f"  [{row['last'][:19]}]  {row['TraceId']}  "
            f"n={row['n']}  app={row['ServiceName']}"
        )


@telemetry_group.command("dump")
@click.argument("session_id")
@click.option(
    "--by", "query_by",
    type=click.Choice(["session", "run", "trace"]),
    default="session",
    show_default=True,
    help=("Query key: 'session' → SpanAttributes['mas.session.id'], "
          "'run' → SpanAttributes['mas.run.id'], "
          "'trace' → TraceId column (hex, with or without 0x prefix)."),
)
@click.option("--app-name", default=None, help="Optional ServiceName filter.")
@click.option(
    "-o", "--output", "output_path",
    required=True,
    help="Output file path for otel_sdk_spans.jsonl.",
)
@click.option("--host",     default=None, help="ClickHouse host (overrides config/env).")
@click.option("--port",     type=int, default=None, help="ClickHouse HTTP port.")
@click.option("--user",     default=None, help="ClickHouse user.")
@click.option("--password", default=None, help="ClickHouse password.")
@click.option("--database", default=None, help="ClickHouse database.")
@click.option("--table",    default="otel_traces", show_default=True, help="OTel traces table.")
@click.option("--json-output", "json_out", is_flag=True, help="Print summary as JSON.")
def dump_cmd(
    session_id: str,
    query_by: str,
    app_name: str | None,
    output_path: str,
    host: str | None,
    port: int | None,
    user: str | None,
    password: str | None,
    database: str | None,
    table: str,
    json_out: bool,
) -> None:
    """Dump OTel spans for SESSION_ID from ClickHouse → otel_sdk_spans.jsonl.

    SESSION_ID is matched against SpanAttributes['mas.session.id'] by default.
    Use --by run to match against SpanAttributes['mas.run.id'] instead.
    Use --by trace to match against the TraceId column directly (hex string,
    with or without the 0x prefix).

    Connection parameters are resolved: CLI flags → ~/.mas-lab/connections.yaml
    → CLICKHOUSE_* env vars → built-in defaults (localhost:8123).

    \b
    Examples:
        mas-lab telemetry dump 3e376241-163b-4f78-babf-4b6b054d734f \\
            -o /tmp/session.otel.jsonl
        mas-lab telemetry dump my-session/run1 --by run \\
            -o /tmp/run.otel.jsonl
        mas-lab telemetry dump a53108f7aabbccdd0011223344556677 --by trace \\
            -o /tmp/trace.otel.jsonl
    """
    import base64
    import urllib.error
    import urllib.parse
    import urllib.request
    from pathlib import Path

    from mas.lab.connections import resolve_clickhouse_conn

    conn = resolve_clickhouse_conn(host=host, port=port, user=user, database=database)
    if password is not None:
        conn["password"] = password

    db_table = f"{conn['database']}.{table}"
    safe_sid = session_id.replace("'", "\\'")
    app_filter = f" AND ServiceName = '{app_name}'" if app_name else ""

    if query_by == "trace":
        # Normalise: strip leading 0x, pad to 32 hex chars
        trace_hex = safe_sid.lower().lstrip("0x").zfill(32)
        where_clause = f"TraceId = '{trace_hex}'{app_filter}"
        attr_key = "TraceId"
    else:
        attr_key = "mas.session.id" if query_by == "session" else "mas.run.id"
        where_clause = f"SpanAttributes['{attr_key}'] = '{safe_sid}'{app_filter}"

    query = (
        f"SELECT "
        f"toUnixTimestamp64Nano(Timestamp) AS StartNs, "
        f"Duration, TraceId, SpanId, ParentSpanId, SpanName, SpanKind, "
        f"ServiceName, ResourceAttributes, SpanAttributes, StatusCode "
        f"FROM {db_table} "
        f"WHERE {where_clause} "
        f"ORDER BY StartNs "
        f"FORMAT JSONEachRow"
    )

    params  = urllib.parse.urlencode({"query": query})
    url     = f"http://{conn['host']}:{conn['port']}/?{params}"
    req     = urllib.request.Request(url)
    if conn.get("user") or conn.get("password"):
        creds = base64.b64encode(
            f"{conn['user']}:{conn['password']}".encode()
        ).decode()
        req.add_header("Authorization", f"Basic {creds}")

    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read().decode()
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            click.secho(
                f"[ERROR] ClickHouse authentication failed at "
                f"{conn['host']}:{conn['port']} (user={conn['user']!r}).\n"
                f"  → Set CLICKHOUSE_PASSWORD env var or pass --password.\n"
                f"  → For prod: mas-lab services start --service clickhouse --profile prod",
                fg="red",
            )
        else:
            click.secho(
                f"[ERROR] ClickHouse HTTP {exc.code} at "
                f"{conn['host']}:{conn['port']}: {exc}",
                fg="red",
            )
        raise SystemExit(1)
    except urllib.error.URLError as exc:
        click.secho(
            f"[ERROR] Could not connect to ClickHouse at "
            f"{conn['host']}:{conn['port']}: {exc}\n"
            f"  → Is the service running? Try: mas-lab services start --service clickhouse",
            fg="red",
        )
        raise SystemExit(1)

    rows = [json.loads(line) for line in body.splitlines() if line.strip()]

    if not rows:
        click.secho(
            f"[WARN] No spans found for {attr_key}='{session_id}' in {db_table}.",
            fg="yellow",
        )
        if json_out:
            click.echo(json.dumps({"status": "empty", "spans": 0, "path": None}))
        raise SystemExit(1)

    spans = [_ch_row_to_sdk_span(row) for row in rows]

    spans = [_ch_row_to_sdk_span(row) for row in rows]

    out = Path(output_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        for span in spans:
            fh.write(json.dumps(span, ensure_ascii=False) + "\n")

    result = {
        "status":    "ok",
        "spans":     len(spans),
        "path":      str(out),
        "session_id": session_id,
        "query_by":  attr_key,
    }

    if json_out:
        click.echo(json.dumps(result, indent=2))
    else:
        click.secho(
            f"[OK] {len(spans)} spans → {out}",
            fg="green",
        )


# ---------------------------------------------------------------------------
# mas-lab telemetry verify
# ---------------------------------------------------------------------------

@telemetry_group.command("verify")
@click.argument("spans_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--fail/--no-fail",
    default=False,
    help="Exit with code 1 if any check fails.",
)
@click.option("--json-output", "json_out", is_flag=True, help="Print report as JSON.")
def verify_cmd(
    spans_file: str,
    fail: bool,
    json_out: bool,
) -> None:
    """Validate structure of an otel_sdk_spans.jsonl file.

    Checks performed:

    \b
      1. file_not_empty       — at least one span
      2. required_fields      — every span has name, context.span_id,
                                context.trace_id, start_time, end_time
      3. mas_boundary_present — at least one span with mas.boundary attribute
      4. root_span_present    — at least one span without a parent (session root)
      5. single_trace         — all spans share the same trace_id

    \b
    Examples:
        mas-lab telemetry verify /tmp/session.otel.jsonl
        mas-lab telemetry verify /tmp/session.otel.jsonl --fail --json-output
    """
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict = {}

    # Load spans
    spans = []
    with open(spans_file, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                spans.append(json.loads(line))
            except json.JSONDecodeError as exc:
                errors.append(f"line {lineno}: invalid JSON — {exc}")

    stats["total_spans"] = len(spans)

    # 1. Non-empty
    if not spans:
        errors.append("file_not_empty: no spans found")
    else:
        # 2. Required fields
        required_span_fields = ["name", "start_time", "end_time"]
        required_ctx_fields  = ["span_id", "trace_id"]
        bad_spans = []
        for i, s in enumerate(spans):
            missing = [f for f in required_span_fields if not s.get(f)]
            ctx = s.get("context") or {}
            missing += [f"context.{f}" for f in required_ctx_fields if not ctx.get(f)]
            if missing:
                bad_spans.append(f"span[{i}] ({s.get('name', '?')}): missing {missing}")
        if bad_spans:
            errors.append(f"required_fields: {len(bad_spans)} spans missing fields")
            for b in bad_spans[:5]:
                errors.append(f"  {b}")

        # 3. MAS boundary attribute
        mas_spans = [s for s in spans if s.get("attributes", {}).get("mas.boundary")]
        stats["mas_spans"] = len(mas_spans)
        if not mas_spans:
            warnings.append(
                "mas_boundary_present: no span has mas.boundary attribute "
                "— trace may not be a MAS trace"
            )

        # 4. Root span
        roots = [s for s in spans if not s.get("parent_id")]
        stats["root_spans"] = len(roots)
        if not roots:
            errors.append("root_span_present: no root span found (all spans have parent_id)")

        # 5. Single trace
        trace_ids = {
            (s.get("context") or {}).get("trace_id")
            for s in spans
            if (s.get("context") or {}).get("trace_id")
        }
        stats["trace_ids"] = len(trace_ids)
        if len(trace_ids) > 1:
            warnings.append(
                f"single_trace: {len(trace_ids)} distinct trace_ids found "
                f"— dump may contain multiple runs"
            )

        # Collect agents
        agents = sorted({
            s.get("attributes", {}).get("mas.agent.id", "")
            for s in spans
            if s.get("attributes", {}).get("mas.agent.id")
        })
        stats["agents"] = agents

    ok = len(errors) == 0
    report = {
        "file":     spans_file,
        "ok":       ok,
        "errors":   errors,
        "warnings": warnings,
        "stats":    stats,
    }

    if json_out:
        click.echo(json.dumps(report, indent=2))
    else:
        status_color = "green" if ok else "red"
        status_label = "OK" if ok else "FAILED"
        click.secho(f"[{status_label}] {spans_file}", fg=status_color)
        click.echo(f"  spans       : {stats.get('total_spans', 0)}")
        if "mas_spans" in stats:
            click.echo(f"  mas spans   : {stats['mas_spans']}")
        if "agents" in stats:
            click.echo(f"  agents      : {', '.join(stats['agents']) or '—'}")
        if "trace_ids" in stats:
            click.echo(f"  trace ids   : {stats['trace_ids']}")
        if errors:
            click.secho("  Errors:", fg="red")
            for e in errors:
                click.secho(f"    ✗ {e}", fg="red")
        if warnings:
            click.secho("  Warnings:", fg="yellow")
            for w in warnings:
                click.secho(f"    ⚠ {w}", fg="yellow")

    if fail and not ok:
        raise SystemExit(1)

# ---------------------------------------------------------------------------
# mas-lab telemetry validate
# ---------------------------------------------------------------------------

@telemetry_group.command("validate")
@click.argument("spans_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--spec", "spec_file", default=None,
    help="Custom .spanspec.yaml file (default: built-in openclaw spec).",
)
@click.option(
    "--level",
    type=click.Choice(["L1", "L2", "L3", "L4", "all"]),
    default="all",
    show_default=True,
    help="Report violations only for this conformance level (all = every level).",
)
@click.option(
    "--strict", is_flag=True,
    help="Treat warnings as errors (exit non-zero when warnings present).",
)
@click.option("--json-output", "json_out", is_flag=True, help="Print report as JSON.")
def validate_cmd(
    spans_file: str,
    spec_file: str | None,
    level: str,
    strict: bool,
    json_out: bool,
) -> None:
    """Validate OTel SDK spans against the OpenClaw SpanSpec.

    SPANS_FILE may be:

    \b
    * OTel SDK spans JSONL  (context.trace_id schema — produced by MasOtelConverter)
    * MAS events.jsonl      (auto-converted to spans before validation)

    Four conformance levels are checked (ascending strictness):

    \b
      L1  genai-semconv  OTel GenAI semantic conventions
      L2  claris         Claris / observe-sdk (required for UI)
      L3  openclaw       OpenClaw MAS observability
      L4  full           All recommended fields (complete KG)

    A span set is *passing* at level L when all required attributes are present.
    A span set is *full* when required + recommended attributes are present.

    \b
    Examples:
        mas-lab telemetry validate spans.jsonl
        mas-lab telemetry validate events.jsonl --level L2 --strict
        mas-lab telemetry validate spans.jsonl --spec custom.spanspec.yaml --json-output
    """
    import tempfile

    from mas.lab.telemetry.validator import SpanValidator

    # Auto-detect format: if the file looks like MAS events, convert first.
    spans_path = spans_file
    _tmpfile = None
    with open(spans_file) as fh:
        first_line = fh.readline().strip()
    try:
        first_obj = json.loads(first_line) if first_line else {}
    except json.JSONDecodeError:
        first_obj = {}

    if "kind" in first_obj and "context" not in first_obj:
        # MAS events format → convert to OTel SDK spans
        try:
            from mas.library.standard.plugins.observability.otel.converter import (
                MasOtelConverter,
            )
        except ImportError:
            click.secho(
                "[ERROR] mas-library-standard is required to auto-convert MAS events. "
                "Pass OTel SDK spans directly, or install library-standard.",
                fg="red",
            )
            raise SystemExit(1)
        _tmpfile = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False)
        _tmpfile.close()
        click.echo(f"  Auto-converting MAS events → OTel spans ({_tmpfile.name})")
        MasOtelConverter.replay_file(spans_file, _tmpfile.name, app_name="validate")
        spans_path = _tmpfile.name

    try:
        validator = SpanValidator(spec_file)
        report = validator.validate_file(spans_path)
    finally:
        if _tmpfile:
            import os
            try:
                os.unlink(_tmpfile.name)
            except OSError:
                pass

    if json_out:
        click.echo(json.dumps(report.summary(), indent=2))
        has_errors   = bool(report.errors())
        has_warnings = bool(report.warnings())
        if has_errors or (strict and has_warnings):
            raise SystemExit(1)
        return

    # ── Text output ────────────────────────────────────────────────────
    _LEVEL_NAMES = {
        "L1": "genai-semconv",
        "L2": "claris",
        "L3": "openclaw",
        "L4": "full",
    }
    _CONF_COLOR = {"failing": "red", "passing": "yellow", "full": "green"}
    _CONF_ICON  = {"failing": "✗", "passing": "~", "full": "✓"}

    all_levels = ["L1", "L2", "L3", "L4"]
    check_levels = all_levels if level == "all" else [level]

    # Header
    click.echo(f"\nValidating : {spans_file}")
    click.echo(f"Spec       : {report.spec_file}")
    click.echo(f"Spans      : {report.total_spans}")

    types_all = sorted(report.known_span_types | report.unknown_span_types)
    if types_all:
        click.echo(f"Span types : {', '.join(types_all)}")
    if report.unknown_span_types:
        click.secho(
            f"Unknown    : {', '.join(sorted(report.unknown_span_types))}",
            fg="yellow",
        )

    # Conformance table
    click.echo("\nConformance:")
    for lvl in all_levels:
        conf  = report.conformance(lvl)
        icon  = _CONF_ICON[conf]
        color = _CONF_COLOR[conf]
        nerr  = len(report.errors(lvl))
        nwrn  = len(report.warnings(lvl))
        suffix = f"  {nerr} error(s), {nwrn} warning(s)" if (nerr or nwrn) else "  clean"
        click.secho(
            f"  {icon} {lvl}  {_LEVEL_NAMES[lvl]:<18s}  {conf.upper():<8s}{suffix}",
            fg=color,
        )

    # Violations for requested levels
    violations = [
        v for v in report.violations
        if level == "all" or v.level == level
    ]
    errors   = [v for v in violations if v.severity == "error"]
    warnings = [v for v in violations if v.severity == "warning"]

    if errors:
        click.echo(f"\nErrors ({len(errors)}):")
        for v in errors:
            click.secho(
                f"  [{v.level}/{v.span_name or '*'}] {v.attribute or v.rule}: {v.message}",
                fg="red",
            )
            if v.trace_id or v.span_id:
                click.echo(f"    → trace={v.trace_id}  span={v.span_id}")

    if warnings:
        click.echo(f"\nWarnings ({len(warnings)}):")
        for v in warnings:
            click.secho(
                f"  [{v.level}/{v.span_name or '*'}] {v.attribute or v.rule}: {v.message}",
                fg="yellow",
            )
            if v.trace_id or v.span_id:
                click.echo(f"    → trace={v.trace_id}  span={v.span_id}")

    if not violations:
        click.secho("\nNo violations found.", fg="green")

    click.echo()

    # Exit code
    has_errors   = bool(report.errors())
    has_warnings = bool(report.warnings())
    if has_errors or (strict and has_warnings):
        raise SystemExit(1)
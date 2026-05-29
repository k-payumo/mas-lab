"""``mas-lab oxp`` CLI — query the Claris OXP (OpenXP) API.

Wraps the Claris API at https://claris-api.outshift-gls.cisco.com/api/v1/.

Usage examples::

    mas-lab oxp apps list
    mas-lab oxp sessions list --app noa-trip-planner-mas
    mas-lab oxp sessions list --app noa-trip-planner-mas --start 2025-01-01 --end 2025-06-01
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Optional

import click

_DEFAULT_API_BASE = "https://claris-api.outshift-gls.cisco.com/api/v1"
_API_KEY_ENV = "CLARIS_API_KEY"


def _make_session(api_key: Optional[str], verify_ssl: bool = False) -> "requests.Session":  # type: ignore[name-defined]
    try:
        import requests
        import urllib3
    except ImportError:
        click.echo("Error: 'requests' is not installed. Run: uv add requests", err=True)
        sys.exit(1)
    if not verify_ssl:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    s = requests.Session()
    s.verify = verify_ssl
    if api_key:
        s.headers["Authorization"] = f"Bearer {api_key}"
    s.headers["Accept"] = "application/json"
    return s


def _get(session, url: str, params: Optional[dict] = None) -> dict:
    resp = session.get(url, params=params, timeout=30)
    try:
        resp.raise_for_status()
    except Exception as exc:
        body = ""
        try:
            body = resp.text[:400]
        except Exception:
            pass
        click.echo(f"Error {resp.status_code}: {exc}\n{body}", err=True)
        sys.exit(1)
    return resp.json()


def _parse_dt(value: str, name: str) -> int:
    """Parse an ISO-8601 date or datetime string → Unix timestamp (seconds)."""
    fmts = [
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d",
    ]
    for fmt in fmts:
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    click.echo(
        f"Error: cannot parse --{name} '{value}'. "
        "Use ISO-8601 format, e.g. '2025-01-01' or '2025-01-01T00:00:00'.",
        err=True,
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# CLI group
# ---------------------------------------------------------------------------

@click.group("oxp")
@click.option(
    "--api-base",
    default=_DEFAULT_API_BASE,
    show_default=True,
    envvar="CLARIS_API_BASE",
    help="Base URL for the Claris OXP API.",
)
@click.option(
    "--api-key",
    default=None,
    envvar=_API_KEY_ENV,
    help=f"Bearer token for the Claris API (env: {_API_KEY_ENV}). "
         "Leave empty if the API is accessible without authentication.",
)
@click.option(
    "--verify-ssl/--no-verify-ssl", "verify_ssl",
    default=False,
    help="Verify TLS certificate (default: disabled for internal Cisco certs).",
)
@click.pass_context
def oxp_group(ctx: click.Context, api_base: str, api_key: Optional[str], verify_ssl: bool) -> None:
    """Query the Claris OXP API (applications, sessions)."""
    ctx.ensure_object(dict)
    ctx.obj["api_base"] = api_base.rstrip("/")
    ctx.obj["api_key"] = api_key or os.environ.get(_API_KEY_ENV)
    ctx.obj["verify_ssl"] = verify_ssl


# ---------------------------------------------------------------------------
# mas-lab oxp apps list
# ---------------------------------------------------------------------------

@oxp_group.group("apps")
def apps_group() -> None:
    """Application-level queries (Claris OXP API)."""


@apps_group.command("list")
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print raw JSON response.",
)
@click.pass_context
def apps_cmd(ctx: click.Context, json_out: bool) -> None:
    """List all applications registered in the Claris OXP platform.

    Calls: GET /api/v1/ui/applications
    """
    base: str = ctx.obj["api_base"]
    api_key: Optional[str] = ctx.obj["api_key"]
    verify_ssl: bool = ctx.obj["verify_ssl"]

    session = _make_session(api_key, verify_ssl=verify_ssl)
    url = f"{base}/ui/applications"
    data = _get(session, url)

    if json_out:
        click.echo(json.dumps(data, indent=2))
        return

    apps = data if isinstance(data, list) else data.get("applications", data.get("data", []))
    if not apps:
        click.echo("No applications found.")
        return

    click.echo(f"  {'NAME':<40}  {'PERF':>6}  {'AGENTS'}")
    click.echo("  " + "-" * 80)
    for app in apps:
        name  = app.get("applicationName") or app.get("name") or ""
        perf  = app.get("overallPerformance", {})
        pval  = f"{perf.get('value', ''):.1f}%" if perf.get("value") is not None else ""
        agents = ", ".join(app.get("agents") or [])
        click.echo(f"  {name:<40}  {pval:>6}  {agents}")


# ---------------------------------------------------------------------------
# mas-lab oxp sessions list
# ---------------------------------------------------------------------------

@oxp_group.group("sessions")
def sessions_group() -> None:
    """Session-level queries (Claris OXP API)."""


@sessions_group.command("list")
@click.option(
    "--app", "app_name",
    required=True,
    metavar="APP_NAME",
    help="Application name to list sessions for.",
)
@click.option(
    "--start",
    default=None,
    metavar="DATETIME",
    help="Filter start time (ISO-8601, e.g. '2025-01-01' or '2025-06-01T00:00:00').",
)
@click.option(
    "--end",
    default=None,
    metavar="DATETIME",
    help="Filter end time (ISO-8601).",
)
@click.option(
    "--json-output", "json_out", is_flag=True,
    help="Print raw JSON response.",
)
@click.pass_context
def sessions_cmd(
    ctx: click.Context,
    app_name: str,
    start: Optional[str],
    end: Optional[str],
    json_out: bool,
) -> None:
    """List sessions for an application.

    Calls: GET /api/v1/applications/{APP_NAME}/sessions
    """
    base: str = ctx.obj["api_base"]
    api_key: Optional[str] = ctx.obj["api_key"]
    verify_ssl: bool = ctx.obj["verify_ssl"]

    session = _make_session(api_key, verify_ssl=verify_ssl)
    url = f"{base}/applications/{app_name}/sessions"

    params: dict = {}
    if start:
        params["start_time"] = _parse_dt(start, "start")
    if end:
        params["end_time"] = _parse_dt(end, "end")

    data = _get(session, url, params=params or None)

    if json_out:
        click.echo(json.dumps(data, indent=2))
        return

    sessions = (
        data if isinstance(data, list)
        else data.get("sessions", data.get("data", []))
    )
    if not sessions:
        click.echo(f"No sessions found for app '{app_name}'.")
        return

    click.echo(f"{'SESSION ID':<50}  {'START':<20}  {'END':<20}  STATUS")
    click.echo("-" * 110)
    for s in sessions:
        sid    = s.get("session_id") or s.get("sessionId") or s.get("id") or ""
        start_ = s.get("start_time") or s.get("startTime") or ""
        end_   = s.get("end_time")   or s.get("endTime")   or ""
        status = s.get("status") or ""
        click.echo(f"{str(sid):<50}  {str(start_):<20}  {str(end_):<20}  {status}")

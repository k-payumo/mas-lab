"""mas-ctl session — inspect and manage agent sessions.

Usage::

    mas-ctl session list [AGENT_ID] [--state-dir DIR]
    mas-ctl session show AGENT_ID SESSION_ID [--last N]
    mas-ctl session delete AGENT_ID SESSION_ID
    mas-ctl session export AGENT_ID SESSION_ID [-o FILE]
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import click


_DEFAULT_STATE_DIR = os.path.join(os.path.expanduser("~"), ".mas")


def _humanize_ts(ts: float) -> str:
    """Convert epoch to local human-readable datetime."""
    if not ts or ts < 1:
        return "—"
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _get_store(state_dir: str):
    """Lazy-import and create a FileSessionStore."""
    from mas.library.openclaw.oc_mem_session_store import FileSessionStore
    return FileSessionStore(state_dir=state_dir, auto_save=False, auto_load=False)


@click.group()
def group() -> None:
    """Session management: list, inspect, delete, export agent sessions."""


# =====================================================================
# list
# =====================================================================

@group.command("list")
@click.argument("agent_id", required=False, default=None)
@click.option(
    "--state-dir",
    type=click.Path(file_okay=False),
    default=_DEFAULT_STATE_DIR,
    show_default=True,
    help="Root state directory.",
)
@click.option("--json-output", "as_json", is_flag=True, help="Output as JSON.")
def list_sessions(agent_id: str | None, state_dir: str, as_json: bool) -> None:
    """List sessions for an agent (or discover all agents with sessions).

    When AGENT_ID is omitted, lists all agents that have session data.
    """
    state = Path(state_dir)

    if not state.exists():
        click.echo(f"State directory not found: {state}", err=True)
        raise SystemExit(1)

    if agent_id is None:
        # Discover agents
        agents_dir = state / "agents"
        if not agents_dir.is_dir():
            click.echo("No agent sessions found.")
            return
        agents = sorted(
            d.name for d in agents_dir.iterdir()
            if d.is_dir() and (d / "sessions").is_dir()
        )
        if not agents:
            click.echo("No agent sessions found.")
            return
        if as_json:
            click.echo(json.dumps({"agents": agents}, indent=2))
        else:
            click.echo(f"Agents with sessions ({len(agents)}):\n")
            for a in agents:
                # Count sessions
                sess_dir = agents_dir / a / "sessions"
                count = sum(1 for f in sess_dir.glob("*.json") if f.name != "sessions.json")
                click.echo(f"  {a}  ({count} session{'s' if count != 1 else ''})")
        return

    # List sessions for a specific agent
    store = _get_store(state_dir)
    index = store.list_sessions(agent_id)

    if not index:
        click.echo(f"No sessions for agent '{agent_id}'.")
        return

    if as_json:
        click.echo(json.dumps(index, indent=2, default=str))
    else:
        click.echo(f"Sessions for '{agent_id}' ({len(index)}):\n")
        click.echo(f"  {'SESSION ID':<36}  {'MESSAGES':>8}  {'UPDATED'}")
        click.echo(f"  {'─' * 36}  {'─' * 8}  {'─' * 24}")
        for sid, meta in sorted(index.items(), key=lambda kv: kv[1].get("updated_at", 0), reverse=True):
            msg_count = meta.get("message_count", "?")
            updated = _humanize_ts(meta.get("updated_at", 0))
            click.echo(f"  {sid:<36}  {msg_count:>8}  {updated}")


# =====================================================================
# show
# =====================================================================

@group.command()
@click.argument("agent_id")
@click.argument("session_id")
@click.option("--last", "-n", type=int, default=0, help="Show only last N messages (0=all).")
@click.option(
    "--state-dir",
    type=click.Path(file_okay=False),
    default=_DEFAULT_STATE_DIR,
    show_default=True,
)
@click.option("--json-output", "as_json", is_flag=True, help="Output as JSON.")
def show(agent_id: str, session_id: str, last: int, state_dir: str, as_json: bool) -> None:
    """Show the conversation transcript for a session."""
    store = _get_store(state_dir)
    record = store.load_session(agent_id, session_id)

    if not record.messages:
        click.echo(f"Session '{session_id}' is empty (no messages).")
        return

    messages = record.messages
    if last > 0:
        messages = messages[-last:]

    if as_json:
        click.echo(json.dumps({
            "agent_id": agent_id,
            "session_id": session_id,
            "message_count": len(record.messages),
            "showing": len(messages),
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "messages": messages,
        }, indent=2, default=str))
        return

    click.echo(f"Session: {session_id}  (agent: {agent_id})")
    click.echo(f"Created: {_humanize_ts(record.created_at)}")
    click.echo(f"Updated: {_humanize_ts(record.updated_at)}")
    click.echo(f"Messages: {len(record.messages)} total" +
               (f" (showing last {last})" if last > 0 else ""))
    click.echo()

    role_icons = {"system": "⚙️", "user": "👤", "assistant": "🤖", "tool": "🔧"}
    for i, msg in enumerate(messages):
        role = msg.get("role", "?")
        icon = role_icons.get(role, "•")
        content = msg.get("content", "")
        ts = msg.get("ts")
        ts_str = f"  [{_humanize_ts(ts)}]" if ts else ""
        # Truncate long content for display
        lines = content.split("\n") if isinstance(content, str) else [str(content)]
        first_line = lines[0][:120] + ("…" if len(lines[0]) > 120 else "")
        click.echo(f"  {icon} {role:<10} {first_line}{ts_str}")
        if len(lines) > 1:
            for line in lines[1:5]:
                click.echo(f"             {line[:120]}")
            if len(lines) > 5:
                click.echo(f"             … ({len(lines) - 5} more lines)")


# =====================================================================
# delete
# =====================================================================

@group.command()
@click.argument("agent_id")
@click.argument("session_id")
@click.option(
    "--state-dir",
    type=click.Path(file_okay=False),
    default=_DEFAULT_STATE_DIR,
    show_default=True,
)
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt.")
def delete(agent_id: str, session_id: str, state_dir: str, yes: bool) -> None:
    """Delete a session permanently."""
    if not yes:
        click.confirm(
            f"Delete session '{session_id}' for agent '{agent_id}'?",
            abort=True,
        )

    store = _get_store(state_dir)
    deleted = store.delete_session(agent_id, session_id)
    if deleted:
        click.echo(f"Deleted session '{session_id}'.")
    else:
        click.echo(f"Session '{session_id}' not found.", err=True)
        raise SystemExit(1)


# =====================================================================
# export
# =====================================================================

@group.command()
@click.argument("agent_id")
@click.argument("session_id")
@click.option("-o", "--output", "output_file", type=click.Path(), default=None,
              help="Output file (default: stdout).")
@click.option(
    "--state-dir",
    type=click.Path(file_okay=False),
    default=_DEFAULT_STATE_DIR,
    show_default=True,
)
@click.option("--format", "fmt", type=click.Choice(["json", "jsonl", "markdown"]),
              default="json", help="Export format.")
def export(agent_id: str, session_id: str, output_file: str | None,
           state_dir: str, fmt: str) -> None:
    """Export a session transcript to file or stdout."""
    store = _get_store(state_dir)
    record = store.load_session(agent_id, session_id)

    if not record.messages:
        click.echo(f"Session '{session_id}' is empty.", err=True)
        raise SystemExit(1)

    if fmt == "json":
        text = json.dumps(record.to_dict(), indent=2, ensure_ascii=False, default=str)
    elif fmt == "jsonl":
        lines = [json.dumps(msg, ensure_ascii=False, default=str) for msg in record.messages]
        text = "\n".join(lines)
    elif fmt == "markdown":
        parts = [f"# Session: {session_id}\n", f"**Agent**: {agent_id}\n"]
        role_headers = {"system": "### System", "user": "### User",
                        "assistant": "### Assistant", "tool": "### Tool"}
        for msg in record.messages:
            role = msg.get("role", "unknown")
            header = role_headers.get(role, f"### {role}")
            parts.append(f"\n{header}\n\n{msg.get('content', '')}\n")
        text = "\n".join(parts)
    else:
        text = ""

    if output_file:
        Path(output_file).write_text(text, encoding="utf-8")
        click.echo(f"Exported {len(record.messages)} messages to {output_file}")
    else:
        click.echo(text)

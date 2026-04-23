"""``mas-lab mcp`` — browse and operate MCP tool servers spawned from ToolBundle manifests.

Subcommands
-----------
  serve   Start a MCP server from a ``kind: ToolBundle`` YAML manifest.
  tools   List tools exposed by a running MCP server.
  call    Call a specific tool on a running MCP server.

Examples
--------
  # Spawn a server from a manifest
  mas-lab mcp serve sre-tools.yaml --port 9090

  # In another terminal, browse it
  mas-lab mcp tools --endpoint http://localhost:9090

  # Call a tool with JSON params
  mas-lab mcp call check-service-health \\
      --params '{"service_name": "payments"}' \\
      --endpoint http://localhost:9090
"""
from __future__ import annotations

import json
import sys
from typing import Optional
from urllib import request as urllib_request
from urllib.error import URLError

import click


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _post(endpoint: str, path: str, body: dict) -> dict:
    url = endpoint.rstrip("/") + path
    data = json.dumps(body).encode("utf-8")
    req = urllib_request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib_request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except URLError as exc:
        click.echo(
            f"[mcp] Cannot reach {url}: {exc.reason if hasattr(exc, 'reason') else exc}",
            err=True,
        )
        sys.exit(1)


# ---------------------------------------------------------------------------
# Group
# ---------------------------------------------------------------------------


@click.group("mcp")
def mcp_group() -> None:
    """MCP server utilities — serve, browse, and call ToolBundle tools."""


# ---------------------------------------------------------------------------
# serve
# ---------------------------------------------------------------------------


@mcp_group.command("serve")
@click.argument("bundle", type=click.Path(exists=True, dir_okay=False, readable=True))
@click.option("--port", "-p", default=9090, show_default=True, help="Listen port")
@click.option("--host", default="localhost", show_default=True,
              help="Bind address (use 0.0.0.0 in containers)")
@click.option("--lazy", is_flag=True, default=False,
              help="Lazy-load tool classes on first call")
def serve_cmd(bundle: str, port: int, host: str, lazy: bool) -> None:
    """Start a MCP server from a ``kind: ToolBundle`` YAML manifest.

    The server exposes:

    \b
      POST /tools/list           — list all tools (MCP protocol)
      POST /tools/call           — call a tool by name
      POST /tools/schema/<name>  — per-tool JSON Schema
      GET  /health               — health check

    Example:
      mas-lab mcp serve sre-tools.yaml --port 9090
    """
    try:
        from mas.lab.mcp_server import MCPBundleServer
    except ImportError as exc:
        click.echo(
            f"[mcp] agent-runtime is not installed or broken: {exc}", err=True
        )
        sys.exit(1)

    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    server = MCPBundleServer(bundle, host=host, port=port, lazy_load=lazy)
    server.serve_forever()


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------


@mcp_group.command("tools")
@click.option("--endpoint", "-e", default="http://localhost:9090", show_default=True,
              help="MCP server base URL")
@click.option("--json", "output_json", is_flag=True, default=False,
              help="Output raw JSON")
def tools_cmd(endpoint: str, output_json: bool) -> None:
    """List tools available on a running MCP server.

    Example:
      mas-lab mcp tools --endpoint http://localhost:9090
    """
    result = _post(endpoint, "/tools/list", {})
    if output_json:
        click.echo(json.dumps(result, indent=2))
        return

    tools = result.get("tools", [])
    if not tools:
        click.echo("(no tools found)")
        return

    for entry in tools:
        name = entry.get("name", "?")
        description = entry.get("description", "")
        schema = entry.get("inputSchema", {})
        props = schema.get("properties", {})
        required = set(schema.get("required", []))

        click.echo(f"\n  \033[1m{name}\033[0m")
        if description:
            click.echo(f"    {description}")
        if props:
            click.echo("    Parameters:")
            for param, info in props.items():
                req_marker = " *" if param in required else ""
                ptype = info.get("type", "any")
                pdesc = info.get("description", "")
                default = info.get("default")
                default_str = f"  (default: {default!r})" if default is not None else ""
                click.echo(f"      {param}{req_marker}  [{ptype}]{default_str}  {pdesc}")
    click.echo()


# ---------------------------------------------------------------------------
# call
# ---------------------------------------------------------------------------


@mcp_group.command("call")
@click.argument("tool_name")
@click.option("--params", "-P", default="{}", show_default=True,
              help="JSON-encoded argument dict")
@click.option("--param", "-p", "param_pairs", multiple=True,
              metavar="KEY=VALUE",
              help="Individual param (key=value); repeatable. Raw string values.")
@click.option("--endpoint", "-e", default="http://localhost:9090", show_default=True,
              help="MCP server base URL")
@click.option("--json", "output_json", is_flag=True, default=False,
              help="Output raw JSON response")
def call_cmd(
    tool_name: str,
    params: str,
    param_pairs: tuple,
    endpoint: str,
    output_json: bool,
) -> None:
    """Call a tool on a running MCP server.

    Params can be supplied as a JSON string (--params) or as individual
    key=value pairs (--param).  Key=value pairs take precedence over --params
    for the same key.

    Example:
    \b
      mas-lab mcp call check-service-health --param service_name=payments
      mas-lab mcp call check-service-health \\
          --params '{"service_name": "payments", "timeout_seconds": 10}'
    """
    # Parse --params JSON
    try:
        arguments: dict = json.loads(params)
    except json.JSONDecodeError as exc:
        click.echo(f"[mcp] --params is not valid JSON: {exc}", err=True)
        sys.exit(1)

    # Overlay individual --param key=value pairs (string values only)
    for pair in param_pairs:
        if "=" not in pair:
            click.echo(f"[mcp] --param must be key=value, got: {pair!r}", err=True)
            sys.exit(1)
        k, v = pair.split("=", 1)
        # Attempt JSON decode so --param timeout_seconds=10 gives an int
        try:
            arguments[k] = json.loads(v)
        except json.JSONDecodeError:
            arguments[k] = v

    body = {"tool_name": tool_name, "arguments": arguments}
    result = _post(endpoint, "/tools/call", body)

    if output_json:
        click.echo(json.dumps(result, indent=2))
        return

    status = result.get("status", "?")
    if status == "ok":
        click.echo(f"[{tool_name}] OK")
        click.echo(json.dumps(result.get("result", {}), indent=2))
    elif status == "mock":
        click.echo(f"[{tool_name}] MOCK (no implementation loaded on server)")
    elif status == "error":
        click.echo(f"[{tool_name}] ERROR: {result.get('error')}", err=True)
        sys.exit(1)
    else:
        click.echo(json.dumps(result, indent=2))

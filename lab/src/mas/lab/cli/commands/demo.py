"""Click wrapper for ``mas-lab demo``."""
from __future__ import annotations

import click


@click.command("demo")
@click.argument("use_case", required=False, default=None, metavar="USE_CASE")
@click.option("--scenario", "-s", default=None,
              help="Scenario to load on startup (default: baseline).")
@click.option("--port", "-p", type=int, default=8088, show_default=True,
              help="UI server port.")
@click.pass_context
def demo_cmd(ctx: click.Context, use_case: str | None, scenario: str | None, port: int) -> None:
    """Launch the interactive UI for a given use case (e.g. sre-triage)."""
    verbose: int = ctx.obj.get("verbose", 0)
    ws = ctx.obj.get("workspace")

    # Apply workspace defaults when the user did not supply them.
    if ws and getattr(ws, "found", False):
        if not use_case:
            use_case = ws.get("mas_lab", "use_case")
        if not scenario:
            scenario = ws.get("mas_lab", "scenario")
        if port == 8088:
            _p = ws.get("mas_lab", "demo_port")
            if _p:
                port = int(_p)

    from types import SimpleNamespace
    from mas.lab.cli_demo import demo_command

    args = SimpleNamespace(
        use_case=use_case,
        scenario=scenario,
        port=port,
        verbose=verbose,
        workspace=ws,  # forward to avoid double-loading in demo_command
    )
    raise SystemExit(demo_command(args))

"""mas-ctl click CLI — ``app`` is the single entry point.

Import this module to use mas-ctl as a library::

    from mas.ctl.cli import app
    from click.testing import CliRunner

    runner = CliRunner()
    result = runner.invoke(app, ["run-mas", "--prompt", "..."])
"""
from __future__ import annotations

import logging

import click

from mas.ctl.cli.commands import run, flavour, infra, secrets, benchmark, plot, contracts, debug, session


@click.group()
@click.option("-v", "--verbose", count=True, default=0,
              help="Verbosity: -v exchange log, -vv debug, -vvv full")
@click.pass_context
def app(ctx: click.Context, verbose: int) -> None:
    """MAS Controller — orchestrate multi-agent systems from declarative configs."""
    ctx.ensure_object(dict)
    ctx.obj["verbose"] = verbose

    # Logging
    try:
        from mas.runtime.logging_setup import setup_logging
        setup_logging(verbosity=verbose)
    except ImportError:
        level = (logging.DEBUG if verbose >= 2
                 else logging.INFO if verbose >= 1
                 else logging.WARNING)
        logging.basicConfig(level=level, format="%(message)s")

    # Workspace config — loaded once, shared via ctx.obj
    try:
        from mas.runtime.workspace_config import WorkspaceConfig
        ctx.obj["workspace"] = WorkspaceConfig.load()
    except ImportError:
        ctx.obj["workspace"] = None

    # .env loading is deferred to _runner.auto_load_env() so that the --env
    # CLI argument is honoured and no double-load occurs.


app.add_command(run.run_mas,         name="run-mas")
app.add_command(flavour.group,       name="flavour")
app.add_command(infra.group,         name="infra")
app.add_command(contracts.group,     name="contracts")
app.add_command(secrets.group,       name="secrets")
app.add_command(benchmark.group,     name="benchmark")
app.add_command(plot.group,          name="bench")
app.add_command(debug.group,         name="debug")
app.add_command(session.group,       name="session")


# Backward-compatible callable
def main() -> None:
    app()



if __name__ == "__main__":
    app()

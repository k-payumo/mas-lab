"""mas-lab click CLI — ``app`` is the single entry point.

Import and use programmatically::

    from mas.lab.cli import app
    from click.testing import CliRunner

    result = CliRunner().invoke(app, ["eval-ioc", "logs/run.jsonl", "--json"])
"""
from __future__ import annotations

import logging

import click
from dotenv import find_dotenv, load_dotenv

from mas.lab.cli.commands import serve, check, benchmark, eval_ioc, eval_output, export, plot, telemetry, run, config as _config_mod, validate as _validate_mod, pipe as _pipe_mod, mcp as _mcp_mod, oxp as _oxp_mod
from mas.lab.cli.extensions import register_extension_components



@click.group()
@click.option("-v", "--verbose", count=True, default=0,
              help="Verbosity: -v exchange log, -vv debug, -vvv full")
@click.pass_context
def app(ctx: click.Context, verbose: int) -> None:
    """MAS Lab — evaluation, experimentation, and benchmarking tools.

    \b
    Command groups:
      benchmark     Run experiments, list results, manage steps
      plot          Generate trajectory and communication diagrams
      eval-ioc      Score a trace against the 7 IoC cognitive challenges
      eval-output   Score MAS output quality using MCE LLM-as-judge metrics
      graph         Normalize traces into knowledge graphs (kg.json)
      run           Execute processors and pipelines
      pipe          Stream-oriented processing

    \b
    Utilities:
      check         Validate a MAS configuration
      check-run     Execute a MAS and validate the output (smoke test)
      config        Show resolved paths and environment configuration
      export        Export run data
      mcp           MCP server operations
      serve         Start the benchmark UI server
      telemetry     Push traces to OTel collector
      validate      Validate YAML manifests

        \b
        Optional extensions (loaded if installed):
            demo, services, graph, ...

    \b
    Global options:
      -v            Show exchange log
      -vv           Debug output
      -vvv          Full trace output
    """
    ctx.ensure_object(dict)
    ctx.obj["verbose"] = verbose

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

    load_dotenv(find_dotenv(usecwd=True))


app.add_command(serve.serve_cmd,        name="serve")
app.add_command(check.check_cmd,        name="check")
app.add_command(check.check_run_cmd,    name="check-run")
app.add_command(check.check_config_cmd, name="check-config")
app.add_command(benchmark.group,        name="benchmark")
app.add_command(eval_ioc.eval_ioc_cmd,       name="eval-ioc")
app.add_command(eval_output.eval_output_cmd, name="eval-output")
app.add_command(export.export_cmd,           name="export")
app.add_command(plot.plot_group,             name="plot")
app.add_command(telemetry.telemetry_group,   name="telemetry")
app.add_command(run.run_group,               name="run")
app.add_command(_config_mod.config_cmd,      name="config")
app.add_command(_validate_mod.validate_cmd,  name="validate")
app.add_command(_pipe_mod.pipe_group,        name="pipe")
app.add_command(_mcp_mod.mcp_group,          name="mcp")
app.add_command(_oxp_mod.oxp_group,          name="oxp")

# Tutorial sub-CLI (optional — requires mas-lab-tutorial installed)
try:
    from mas.lab.tutorial.cli import tutorial_cli
    app.add_command(tutorial_cli, name="tutorial")
except ImportError:
    pass

# Register optional command groups from installed extension packages.
register_extension_components(app)


def main() -> None:
    app()


if __name__ == "__main__":
    app()

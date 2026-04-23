"""run-mas click command."""
from __future__ import annotations

import sys
from pathlib import Path

import click


@click.command()
@click.argument("manifest", required=False, default=None, metavar="MANIFEST")
@click.option("--query", "-q", "queries", multiple=True, metavar="TEXT",
              help="Query to run (repeatable for multi-turn: -q 'first' -q 'second')")
@click.option("--prompt", "-p", "prompt_text", default=None, metavar="TEXT",
              help="Alias for --query (single prompt, reads stdin when omitted)")
@click.option("--flavour", "-f", default=None, metavar="NAME_OR_PATH",
              help="Deployment flavour name or path to a flavour YAML")
@click.option("--env", "-e", default=None, metavar="FILE",
              help="Path to a .env file (e.g. .env.openai)")
@click.option("--patch", "patch_list", multiple=True, metavar="NAME_OR_PATH",
              help="Apply a named or path-specified patch (repeatable, applied in order).  "
                   "Example: --patch observe-sdk --patch my-patches/custom.yaml")
@click.option("--overlay", "-o", "overlay_list", multiple=True, metavar="PATH",
              help="Apply an overlay file (repeatable, loaded as patches).  "
                   "Alias for --patch for agent-runtime parity.")
@click.option("--no-log", is_flag=True, default=False,
              help="Disable JSONL event recording for this run")
@click.option("--input-format", "input_format", default="auto",
              type=click.Choice(
                  ["auto", "openclaw", "mas-yaml", "mas-directory",
                   "agent-yaml", "agent-md", "agent-directory", "legacy-json"],
                  case_sensitive=False,
              ),
              help="Input format hint.  'auto' (default) detects the format "
                   "from the MANIFEST path.  Use 'openclaw' to force loading "
                   "as an OpenClaw workspace directory.")
@click.option("--session-id", "session_id", default=None, metavar="ID",
              help="Resume an existing session by ID. Creates a new session when omitted.")
@click.option("--interactive", "-i", is_flag=True, default=False,
              help="Run in interactive (multi-turn) mode: prompt for input after each response.")
@click.option("--infra-ref", "infra_refs_cli", multiple=True, metavar="REF",
              help="Infrastructure reference (repeatable: --infra-ref team:llm-proxy).  "
                   "Merged into the flavour before running.")
@click.option("-v", "--verbose", "cmd_verbose", count=True, default=0,
              help="Verbosity: -v exchange log, -vv debug, -vvv full")
@click.pass_context
def run_mas(ctx: click.Context, manifest, queries, prompt_text, flavour, env,
            patch_list, overlay_list, no_log, input_format, session_id,
            interactive, infra_refs_cli, cmd_verbose) -> None:
    """Run a MAS from a manifest, directory, or OpenClaw workspace.

    MANIFEST can be a mas.yaml file, a JSON config, a directory containing
    mas.yaml, an agent manifest (AGENT.md / agent.yaml), or an OpenClaw
    workspace directory.  The format is auto-detected unless --input-format
    is specified.

    When MANIFEST is omitted, defaults to the value in mas-workspace.yaml,
    or mas.yaml in the current working directory.
    """
    ws = ctx.obj.get("workspace")
    verbose = max(ctx.obj.get("verbose", 0), cmd_verbose)

    # If the user passed -v on the subcommand (not the group), reconfigure logging.
    if cmd_verbose and cmd_verbose > ctx.obj.get("verbose", 0):
        try:
            from mas.runtime.logging_setup import setup_logging
            setup_logging(verbosity=verbose)
        except ImportError:
            import logging as _logging
            level = (_logging.DEBUG if verbose >= 2
                     else _logging.INFO if verbose >= 1
                     else _logging.WARNING)
            _logging.basicConfig(level=level, format="%(message)s", force=True)

    # Merge -q/--query and -p/--prompt into a single prompt.
    # Multiple -q flags are joined as a multi-turn sequence (future);
    # for now we join them into one prompt.
    prompt: str | None = None
    if queries:
        prompt = "\n".join(queries)
    elif prompt_text:
        prompt = prompt_text

    # Track whether --env was explicitly provided on the CLI.
    # Workspace-config env defaults are treated as optional (warn if missing).
    env_from_cli: bool = env is not None

    # Patches: workspace defaults first, then --overlay + --patch (CLI extends, not replaces).
    patches: list[str] = []
    infra_refs: list[str] = []
    runs_dir = None
    if ws and ws.found:
        if manifest is None:
            p = ws.resolve_path("mas_ctl", "manifest")
            manifest = str(p) if p else None
        if flavour is None:
            flavour = ws.get("mas_ctl", "flavour")
        if env is None:
            p = ws.resolve_path("mas_ctl", "env")
            env = str(p) if p else None
            env_from_cli = False  # workspace default, not a hard requirement
        # runs_dir: where run session folders land (~/.mas/runs by default)
        runs_dir = ws.get("mas_ctl", "runs_dir")
        # Workspace-default patches are prepended; CLI --patch flags are appended.
        ws_patches = ws.get("mas_ctl", "patches") or []
        if isinstance(ws_patches, str):
            ws_patches = [ws_patches]
        patches = list(ws_patches) + list(overlay_list) + list(patch_list)
        # Infra refs: workspace defaults + CLI --infra-ref flags.
        ws_infra = ws._data.get("infra_refs") or []
        if isinstance(ws_infra, str):
            ws_infra = [ws_infra]
        infra_refs = list(ws_infra) + list(infra_refs_cli)
    else:
        patches = list(overlay_list) + list(patch_list)
        infra_refs = list(infra_refs_cli)

    from mas.ctl._runner import execute_run_mas
    sys.exit(execute_run_mas(
        manifest=manifest,
        prompt=prompt,
        flavour=flavour,
        env=env,
        env_required=env_from_cli,
        no_log=no_log,
        verbose=verbose,
        runs_dir=runs_dir,
        patches=patches or None,
        infra_refs=infra_refs or None,
        input_format=input_format,
        session_id=session_id,
        interactive=interactive,
    ))

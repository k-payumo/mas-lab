"""infra group — inspect infrastructure bundle files."""
from __future__ import annotations

import sys
import click


@click.group()
def group() -> None:
    """Inspect infrastructure bundle YAML files referenced by the active flavour."""


@group.command("list")
def list_cmd() -> None:
    """List all infra YAML files in scope (derived from flavour infra_refs)."""
    from mas.ctl.cli_config import cmd_infra_list
    sys.exit(cmd_infra_list())


@group.command("show")
@click.argument("name", required=False, default=None)
def show_cmd(name: str | None) -> None:
    """Print an infra bundle YAML and all its included sub-files.

    NAME can be a file name (e.g. base.yaml), a path, or a stem (e.g. base).
    Defaults to the first infra_ref of the active flavour when omitted.
    """
    from mas.ctl.cli_config import cmd_infra_show
    sys.exit(cmd_infra_show(name=name))

"""flavour group — manage deployment flavour files."""
from __future__ import annotations

import sys
import click


@click.group()
def group() -> None:
    """Manage deployment flavours (list, show, set default)."""


@group.command("list")
def list_cmd() -> None:
    """List all available flavour files (project and bundled)."""
    from mas.ctl.cli_config import cmd_flavour_list
    sys.exit(cmd_flavour_list())


@group.command("show")
@click.argument("name", required=False, default=None)
def show_cmd(name: str | None) -> None:
    """Print the content of a flavour YAML file.

    NAME defaults to the current workspace default (mas-workspace.yaml).
    NAME may also be an explicit path to a flavour YAML.
    """
    from mas.ctl.cli_config import cmd_flavour_show
    sys.exit(cmd_flavour_show(name=name))


@group.command("set")
@click.argument("name")
def set_cmd(name: str) -> None:
    """Set the default flavour in mas-workspace.yaml (updates both mas_ctl and mas.lab)."""
    from mas.ctl.cli_config import cmd_flavour_set
    sys.exit(cmd_flavour_set(name=name))

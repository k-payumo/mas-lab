"""secrets group — manage secret environment variables for a project."""
from __future__ import annotations

import sys
import click


@click.group()
def group() -> None:
    """Manage secret environment variables (api_key_env references in flavour / infra)."""


@group.command("list")
@click.option("--flavour", "-f", default=None,
              help="Flavour to inspect (default: workspace default)")
def list_cmd(flavour: str | None) -> None:
    """List all required api_key_env keys and show whether each is currently set."""
    from mas.ctl.cli_config import cmd_secrets_list
    sys.exit(cmd_secrets_list(flavour=flavour))


@group.command("check")
@click.option("--flavour", "-f", default=None,
              help="Flavour to inspect (default: workspace default)")
def check_cmd(flavour: str | None) -> None:
    """Exit non-zero if any required secret is missing from the environment."""
    from mas.ctl.cli_config import cmd_secrets_check
    sys.exit(cmd_secrets_check(flavour=flavour))


@group.command("set")
@click.argument("key")
@click.argument("value")
@click.option("--env", "-e", default=None, metavar="FILE",
              help="Path to .env file (default: resolved from mas-workspace.yaml)")
def set_cmd(key: str, value: str, env: str | None) -> None:
    """Write KEY=VALUE to the project .env file.

    Creates the file if it does not exist.  Updates the existing line if KEY
    is already present.
    """
    from mas.ctl.cli_config import cmd_secrets_set
    sys.exit(cmd_secrets_set(key=key, value=value, env=env))


@group.command("unset")
@click.argument("key")
@click.option("--env", "-e", default=None, metavar="FILE",
              help="Path to .env file (default: resolved from mas-workspace.yaml)")
def unset_cmd(key: str, env: str | None) -> None:
    """Remove KEY from the project .env file."""
    from mas.ctl.cli_config import cmd_secrets_unset
    sys.exit(cmd_secrets_unset(key=key, env=env))

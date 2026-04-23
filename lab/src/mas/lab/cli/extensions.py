"""Dynamic CLI extension loader for optional ``mas-lab`` command groups.

Core ``mas-lab`` keeps OSS commands only. Enterprise / optional commands are
provided by installable packages through entry points.

Entry point contract:

- Group: ``mas.lab.cli.commands``
- Value: a Click command object (or a zero-arg callable returning one)
"""
from __future__ import annotations

import logging
from importlib.metadata import entry_points
from typing import Any

import click

logger = logging.getLogger(__name__)

_EP_GROUP = "mas.lab.cli.commands"


def _resolve_command(obj: Any) -> click.Command | None:
    """Resolve an entry-point target into a Click command."""
    if isinstance(obj, click.Command):
        return obj
    if callable(obj):
        try:
            candidate = obj()
        except TypeError:
            return None
        if isinstance(candidate, click.Command):
            return candidate
    return None


def register_extension_commands(app: click.Group) -> list[str]:
    """Load and register optional command groups from entry points.

    Returns the list of command names registered successfully.
    """
    registered: list[str] = []

    try:
        eps = entry_points()
        selected = eps.select(group=_EP_GROUP)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Could not enumerate CLI extensions: %s", exc)
        return registered

    for ep in selected:
        try:
            target = ep.load()
            cmd = _resolve_command(target)
            if cmd is None:
                logger.warning(
                    "Skipping CLI extension '%s': target is not a Click command",
                    ep.name,
                )
                continue
            if cmd.name in app.commands:
                logger.warning(
                    "Skipping CLI extension '%s': command '%s' already registered",
                    ep.name,
                    cmd.name,
                )
                continue
            app.add_command(cmd)
            registered.append(cmd.name)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Failed to load CLI extension '%s': %s", ep.name, exc)

    return registered

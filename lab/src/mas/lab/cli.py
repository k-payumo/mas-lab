"""CLI entry point — delegates to the Click-based implementation in ``mas.lab.cli``.

The ``mas-lab`` console script calls ``app()`` from this module.
All sub-commands are defined in :mod:`mas.lab.cli.commands`.
The argparse implementation in :mod:`mas.lab._cli_legacy` is kept for
reference but is no longer wired to the entry point.
"""
from mas.lab.cli import app

__all__ = ["app"]

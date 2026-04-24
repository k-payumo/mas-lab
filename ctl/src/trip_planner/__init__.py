"""Packaged trip-planner sample app shipped with mas-ctl."""

from __future__ import annotations

import importlib.resources
from pathlib import Path


def root() -> Path:
    """Return the filesystem root of the packaged trip-planner sample app."""
    return Path(importlib.resources.files(__package__))

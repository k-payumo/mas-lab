"""Packaged user-emulation MAS statemachine sample app shipped with mas-ctl."""

from __future__ import annotations

import importlib.resources
from pathlib import Path


def root() -> Path:
    """Return the filesystem root of the packaged user-emulation sample app."""
    return Path(importlib.resources.files(__package__))
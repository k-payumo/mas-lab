"""Entry point for MAS CLI.

Run as module:
    uv run python -m mas.runtime.cli
    
    # Or directly (if installed)
    mas-cli --help

Examples:
    # Submit job
    uv run python -m mas.runtime.cli submit "triage incident" --scenario baseline
    
    # Check status
    uv run python -m mas.runtime.cli status <job-id>
    
    # Watch events
    uv run python -m mas.runtime.cli watch <job-id>
"""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())

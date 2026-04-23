# cli

This directory is the thin CLI layer for mas-ctl.

It should stay small.

Responsibilities:

- define commands and options
- load workspace defaults once
- call library functions from `mas.ctl._runner`, `mas.ctl.runtime`, or helpers

Non-responsibilities:

- no business logic for orchestration
- no ad hoc manifest mutation
- no hidden runtime policy

Files:

- `__init__.py` — click app root
- `commands/` — individual command modules
# cli commands

Each file in this directory defines one top-level command group or command.

Files:

- `run.py` — run a MAS from declarative inputs
- `flavour.py` — inspect or set flavour defaults
- `infra.py` — inspect infrastructure bundles
- `secrets.py` — inspect or edit secret references in env files
- `benchmark.py` — benchmark execution helpers
- `plot.py` — visualization helpers for benchmark outputs

Rule of thumb:

- if you need to add behavior that could be reused outside the terminal, add it
  to the library first and call it from here
- if a command becomes hard to test without click, too much logic is in the CLI
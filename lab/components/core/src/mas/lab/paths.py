"""Canonical path resolution for mas-lab data directories.

All runtime data lives under a single root that defaults to ``~/.mas-lab``.

Resolution priority (highest to lowest) for every resolver:

1. **explicit** — value passed by the caller (from CLI flag or YAML field).
2. **env var**  — component-specific override (``MAS_TRACE_CACHE``, …)
   or the global ``MAS_DATA_ROOT`` shift.
3. **default**  — ``~/.mas-lab/<sub-dir>``

Callers should combine CLI and YAML values before calling::

    path = paths.trace_cache(explicit=cli_flag or yaml_field)

This gives the full chain:  CLI > YAML > env > default.

Usage::

    from mas.lab import paths

    run_manager = BenchmarkRunManager(benchmarks_root=paths.benchmark_root())
    cache = paths.trace_cache(explicit=exp.trace_cache_dir)

Agent-runtime receives ``run_output_dir`` from mas-lab so its per-run logs
automatically inherit from whichever root mas-lab resolved.
"""
from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Public env-var names — import these instead of repeating the strings
# ---------------------------------------------------------------------------
MAS_DATA_ROOT_ENV = "MAS_DATA_ROOT"
MAS_BENCHMARK_ROOT_ENV = "MAS_BENCHMARK_ROOT"
MAS_LAB_OUTPUT_ENV = "MAS_LAB_OUTPUT"
MAS_TRACE_CACHE_ENV = "MAS_TRACE_CACHE"
MAS_RUNS_ROOT_ENV = "MAS_RUNS_ROOT"

_HARDCODED_ROOT: Path = Path.home() / ".mas-lab"


# ---------------------------------------------------------------------------
# Resolvers
# ---------------------------------------------------------------------------

def _resolve(
    explicit: "Path | None",
    env_var: str,
    default: "Path",
) -> "Path":
    """Core resolver: explicit > env > default."""
    if explicit is not None:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get(env_var)
    if env:
        return Path(env).expanduser().resolve()
    return default


def data_root(explicit: "Path | None" = None) -> Path:
    """Return the mas-lab data root directory.

    Priority: explicit > ``MAS_DATA_ROOT`` > ``~/.mas-lab``
    """
    return _resolve(explicit, MAS_DATA_ROOT_ENV, _HARDCODED_ROOT)


def benchmark_root(explicit: "Path | None" = None) -> Path:
    """Return the benchmark runs root directory.

    Priority: explicit > ``MAS_BENCHMARK_ROOT`` > ``{data_root}/benchmarks``
    """
    return _resolve(explicit, MAS_BENCHMARK_ROOT_ENV, data_root() / "benchmarks")


def trace_cache(explicit: "Path | None" = None) -> Path:
    """Return the content-addressed trace store root directory.

    Priority: explicit > ``MAS_TRACE_CACHE`` > ``{data_root}/trace-cache``

    Pass *explicit* = ``cli_value or yaml_value`` to get
    the full ``CLI > YAML > env > default`` chain.
    """
    return _resolve(explicit, MAS_TRACE_CACHE_ENV, data_root() / "trace-cache")


def runs_root(explicit: "Path | None" = None) -> Path:
    """Return the agent-runtime runs root directory.

    Priority: explicit > ``MAS_RUNS_ROOT`` > ``{data_root}/runs``

    Note: must stay in sync with ``mas.runtime.run_session._DEFAULT_RUNS_ROOT``.
    """
    return _resolve(explicit, MAS_RUNS_ROOT_ENV, data_root() / "runs")


def lab_output(explicit: "Path | None" = None) -> Path:
    """Return the global lab output fallback directory.

    Priority: explicit > ``MAS_LAB_OUTPUT`` > ``{data_root}/lab-output``

    Note: when a ``lab-config.yaml`` is active its own ``output_dir`` takes
    precedence over this global default — this is purely the fallback used
    when no lab config is found.
    """
    return _resolve(explicit, MAS_LAB_OUTPUT_ENV, data_root() / "lab-output")


def source_tag(
    *,
    specific_env: str | None = None,
    lab_config: bool = False,
) -> str:
    """Human-readable source label for display in ``mas-lab config``.

    Parameters
    ----------
    specific_env:
        The component-specific env var name to check first
        (e.g. ``MAS_BENCHMARK_ROOT``).
    lab_config:
        ``True`` when the path was resolved from a ``lab-config.yaml``.
    """
    if specific_env and os.environ.get(specific_env):
        return specific_env
    if lab_config:
        return "lab-config.yaml"
    if os.environ.get(MAS_DATA_ROOT_ENV):
        return MAS_DATA_ROOT_ENV
    return "default"

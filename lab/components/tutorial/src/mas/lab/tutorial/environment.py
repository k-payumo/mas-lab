"""Environment setup for tutorial/content command execution.

Ensures that subprocesses (commands in tutorial steps) run with:
1. The correct virtualenv activated (PATH + VIRTUAL_ENV)
2. PYTHONPATH including all local component sources
3. Working directory resolved relative to scenario location
4. Fixture directories discoverable via MAS_LAB_FIXTURES

This module is used by TutorialEngine to build the env dict passed to
subprocess.run(). It detects the active venv or locates one automatically.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional


def resolve_venv() -> Optional[Path]:
    """Find the best virtualenv to use for command execution.

    Priority:
    1. .venv in the repo root (where mas-lab is installed editable)
    2. Currently active venv (VIRTUAL_ENV env var)
    3. .venv in mas-framework (shared workspace venv)
    4. sys.prefix if it looks like a venv

    Rationale: repo-local venv has the correct entry points installed;
    the activated venv might be a different project's.
    """
    # 1. Walk up from this file to find a repo-level .venv
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / ".venv"
        if (candidate / "bin" / "python").exists():
            return candidate
        # Stop at filesystem root
        if ancestor == ancestor.parent:
            break

    # 2. Currently active venv
    venv = os.environ.get("VIRTUAL_ENV")
    if venv and Path(venv).exists():
        return Path(venv)

    # 3. mas-framework shared venv (common workspace setup)
    mas_fw = Path.home() / "repos" / "mas-framework" / ".venv"
    if (mas_fw / "bin" / "python").exists():
        return mas_fw

    # 4. sys.prefix if it's a venv
    prefix = Path(sys.prefix)
    if (prefix / "bin" / "python").exists() and prefix != Path("/usr"):
        return prefix

    return None


def resolve_fixtures(scenario_dir: Path, working_dir: Path) -> Optional[Path]:
    """Find the fixtures directory for the current scenario.

    Searches:
    1. working_dir/fixtures/
    2. scenario_dir/fixtures/
    3. Any sibling lab dir (e.g. labs/xxx.lab/fixtures/)
    """
    for base in [working_dir, scenario_dir]:
        fix = base / "fixtures"
        if fix.is_dir():
            return fix
    # Look in parent labs/ structure
    for parent in [scenario_dir, working_dir]:
        if parent.name.endswith(".lab"):
            fix = parent / "fixtures"
            if fix.is_dir():
                return fix
    return None


def build_exec_env(
    *,
    scenario_dir: Optional[Path] = None,
    working_dir: Optional[Path] = None,
    extra_env: Optional[dict[str, str]] = None,
    extra_pythonpath: Optional[list[Path]] = None,
    temp_dir: Optional[Path] = None,
) -> dict[str, str]:
    """Build a complete environment dict for subprocess command execution.

    This is the single source of truth for how commands are run in
    tutorials, article generation, and content export.

    ``temp_dir`` is the per-tutorial temp directory created by
    ``TutorialEngine``.  It is exposed to subprocesses as ``MAS_TEMP``
    so that YAML commands can write output to ``$MAS_TEMP/foo.json``
    without hard-coding a system path.

    Returns a dict suitable for subprocess.run(env=...).
    """
    env = dict(os.environ)

    # Resolve venv and prepend its bin/ to PATH
    venv = resolve_venv()
    if venv:
        venv_bin = str(venv / "bin")
        path_parts = env.get("PATH", "").split(os.pathsep)
        # Ensure venv bin is FIRST in PATH
        if venv_bin not in path_parts:
            path_parts.insert(0, venv_bin)
        else:
            # Move it to front
            path_parts.remove(venv_bin)
            path_parts.insert(0, venv_bin)
        env["PATH"] = os.pathsep.join(path_parts)
        env["VIRTUAL_ENV"] = str(venv)
        # Remove any PYTHONHOME that might conflict
        env.pop("PYTHONHOME", None)

    # Build PYTHONPATH — only add extra paths, not component sources.
    # Component src/ dirs use the same `mas.lab` namespace as the installed
    # package and would shadow mas.lab.cli etc. in subprocess commands.
    # Components are only needed for in-process rendering, not subprocess exec.
    pythonpath_parts: list[str] = []

    # Add extra paths first (highest priority)
    if extra_pythonpath:
        pythonpath_parts.extend(str(p) for p in extra_pythonpath)

    # Existing PYTHONPATH — filter out any paths that contain mas/lab namespace
    # packages (they conflict with the installed mas-lab package in the venv)
    existing = env.get("PYTHONPATH", "")
    if existing:
        for p in existing.split(os.pathsep):
            abs_p = Path(p).resolve() if not Path(p).is_absolute() else Path(p)
            # Skip if this path has a mas/lab/ directory (namespace conflict)
            if (abs_p / "mas" / "lab").is_dir():
                continue
            pythonpath_parts.append(p)

    # Deduplicate while preserving order
    seen: set[str] = set()
    deduped: list[str] = []
    for p in pythonpath_parts:
        if p not in seen:
            seen.add(p)
            deduped.append(p)

    if deduped:
        env["PYTHONPATH"] = os.pathsep.join(deduped)
    else:
        # Remove PYTHONPATH entirely — avoids namespace conflicts
        env.pop("PYTHONPATH", None)

    # Fixtures
    if scenario_dir and working_dir:
        fixtures = resolve_fixtures(scenario_dir, working_dir)
        if fixtures:
            env["MAS_LAB_FIXTURES"] = str(fixtures)

    # Auto-discover shipped mas-data fixture root.
    # If a mas-data/ directory exists alongside the scenario or working dir,
    # point MAS_DATA_ROOT to it so all mas-lab path resolvers (trace-cache,
    # labs, runs …) use the committed fixture tree instead of ~/.mas-lab.
    if "MAS_DATA_ROOT" not in env:
        for _base in filter(None, [working_dir, scenario_dir]):
            _md = _base / "mas-data"
            if _md.is_dir():
                env["MAS_DATA_ROOT"] = str(_md)
                break

    # Merge extra env (scenario-level env: block)
    if extra_env:
        env.update(extra_env)

    # Per-tutorial temp dir — exposed as MAS_TEMP for commands in YAML.
    # Must come after extra_env so an explicit env: MAS_TEMP: ... in YAML
    # can still override it.
    if temp_dir and "MAS_TEMP" not in env:
        env["MAS_TEMP"] = str(temp_dir)

    return env

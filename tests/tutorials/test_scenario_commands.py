"""Parametric smoke tests for tutorial scenario YAML commands.

Design: each scenario YAML is the test spec — COMMAND steps with
``expected_exit_code`` and optional ``expected_output`` drive the assertions.
Add a new scenario YAML entry to ``_SCENARIOS`` to include it automatically.

Mode filtering
--------------
Steps declare which execution modes they support via ``allowed_modes``:
- ``offline``  — no network or LLM required
- ``online``   — requires a live LLM / network
- ``cached``   — can use cached LLM responses

By default (CI / offline) only steps that list ``offline`` (or have no
``allowed_modes`` key at all) are executed.  Set the env var
``TUTORIAL_ONLINE=1`` to also run ``online``-only steps.

Run from the outshift-open/mas-lab repo root:

    pytest tests/tutorials/test_scenario_commands.py -v
    pytest tests/tutorials/test_scenario_commands.py -v -k norm-verify
    pytest tests/tutorials/test_scenario_commands.py -v -k tuto-03
    TUTORIAL_ONLINE=1 pytest tests/tutorials/test_scenario_commands.py -v -k tuto-01
"""
from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

# Set TUTORIAL_ONLINE=1 to include steps that require a live LLM / network.
_ONLINE_MODE: bool = os.environ.get("TUTORIAL_ONLINE", "").strip().lower() in (
    "1", "true", "yes",
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]

# Ensure `mas-lab` resolves to the CLI from the Python that is running pytest,
# not whatever `mas-lab` happens to be first on the system PATH.
_VENV_BIN = Path(sys.executable).parent
_TEST_ENV: dict[str, str] | None = None

def _test_env() -> dict[str, str]:
    """Build an env dict that prepends the active venv bin to PATH (lazy, cached)."""
    global _TEST_ENV
    if _TEST_ENV is None:
        import os
        env = os.environ.copy()
        env["PATH"] = f"{_VENV_BIN}:{env.get('PATH', '')}"
        _TEST_ENV = env
    return _TEST_ENV

# Each entry: (scenario_yaml_path, working_dir, scenario_id)
_SCENARIOS = [
    (
        REPO_ROOT / "docs/tutorials/01-building-an-agent/demo/scenario.yaml",
        REPO_ROOT,          # working_dir is relative to repo root (as declared in YAML)
        "tuto-01",
    ),
    (
        REPO_ROOT / "docs/tutorials/02-creating-a-mas/demo/scenario.yaml",
        REPO_ROOT,          # working_dir is relative to repo root (as declared in YAML)
        "tuto-02",
    ),
    (
        REPO_ROOT / "docs/tutorials/03-experiments-and-analysis/demo/scenario.yaml",
        REPO_ROOT,          # working_dir is relative to repo root (as declared in YAML)
        "tuto-03",
    ),
    (
        REPO_ROOT / "lab/components/tutorial/scenarios/ioc-evaluation.yaml",
        REPO_ROOT,          # working_dir is relative to repo root (as declared in YAML)
        "ioc-eval",
    ),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _CommandCase(NamedTuple):
    scenario_id: str
    section_title: str
    step_title: str
    command: str
    working_dir: Path
    expected_exit_code: int
    expected_output: str   # substring; empty = not checked
    requires: tuple[str, ...] = ()  # Python modules that must be importable
    allowed_modes: tuple[str, ...] = ()  # empty = no restriction


def _step_runnable(step: dict) -> bool:
    """Return True if this step should run in the current mode.

    Rules:
    - No ``allowed_modes`` key → always run (legacy / unrestricted step).
    - Contains ``offline`` → always run.
    - Contains only ``online`` (and/or ``cached``) → skip unless TUTORIAL_ONLINE=1.
    """
    modes = step.get("allowed_modes")
    if not modes:
        return True
    if "offline" in modes:
        return True
    return _ONLINE_MODE


def _collect_command_cases() -> list[_CommandCase]:
    """Load all scenario YAMLs and collect every COMMAND step."""
    cases: list[_CommandCase] = []
    for yaml_path, base_dir, scenario_id in _SCENARIOS:
        if not yaml_path.exists():
            # Scenario file missing — will be reported as a collection warning
            continue
        with open(yaml_path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)

        # Resolve working_dir declared inside the YAML
        working_dir_str = raw.get("working_dir", ".")
        working_dir = (base_dir / working_dir_str).resolve()

        for section in raw.get("sections", []):
            sec_title = section.get("title", section.get("id", "?"))
            for step in section.get("steps", []):
                if step.get("type") != "command":
                    continue
                if not _step_runnable(step):
                    continue
                cases.append(_CommandCase(
                    scenario_id=scenario_id,
                    section_title=sec_title,
                    step_title=step.get("title", step.get("command", "?")[:40]),
                    command=step["command"],
                    working_dir=working_dir,
                    expected_exit_code=step.get("expected_exit_code", 0),
                    expected_output=step.get("expected_output", ""),
                    requires=tuple(step.get("requires", [])),
                    allowed_modes=tuple(step.get("allowed_modes", [])),
                ))
    return cases


_CASES = _collect_command_cases()


def _idfn(case: _CommandCase) -> str:
    # e.g. "norm-verify/Inspecting Traces/Telemetry summary"
    return f"{case.scenario_id}/{case.section_title}/{case.step_title}"


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("case", _CASES, ids=[_idfn(c) for c in _CASES])
def test_scenario_command(case: _CommandCase, tmp_path):
    """Run a COMMAND step from a scenario YAML and check exit code + output."""
    # Skip if required modules are not importable
    for mod in case.requires:
        if importlib.util.find_spec(mod) is None:
            pytest.skip(f"requires {mod}")

    # Normalise multi-line folded YAML command (> operator produces single line)
    command = " ".join(case.command.split())

    result = subprocess.run(
        command,
        shell=True,
        capture_output=True,
        text=True,
        cwd=str(case.working_dir),
        env=_test_env(),
        timeout=60,
    )
    combined = result.stdout + result.stderr

    assert result.returncode == case.expected_exit_code, (
        f"\nCommand: {command}"
        f"\nWorking dir: {case.working_dir}"
        f"\nExit code: {result.returncode} (expected {case.expected_exit_code})"
        f"\nOutput:\n{combined}"
    )

    if case.expected_output:
        assert case.expected_output in combined, (
            f"\nCommand: {command}"
            f"\nExpected substring in output: {case.expected_output!r}"
            f"\nActual output:\n{combined}"
        )


# ---------------------------------------------------------------------------
# Scenario file presence guard (separate from parametrized tests)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("yaml_path,_base,scenario_id", _SCENARIOS, ids=[s[2] for s in _SCENARIOS])
def test_scenario_yaml_exists(yaml_path: Path, _base: Path, scenario_id: str):
    """Each registered scenario YAML must exist."""
    assert yaml_path.exists(), (
        f"Scenario YAML for '{scenario_id}' not found: {yaml_path}"
    )


@pytest.mark.parametrize("yaml_path,_base,scenario_id", _SCENARIOS, ids=[s[2] for s in _SCENARIOS])
def test_scenario_yaml_parses(yaml_path: Path, _base: Path, scenario_id: str):
    """Each registered scenario YAML must parse cleanly."""
    if not yaml_path.exists():
        pytest.skip(f"{yaml_path} not found")
    with open(yaml_path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    assert isinstance(raw, dict), f"Top-level must be a dict, got {type(raw)}"
    assert "sections" in raw, "YAML must have a 'sections' key"
    assert raw.get("name"), "YAML must have a 'name' field"


@pytest.mark.parametrize("yaml_path,_base,scenario_id", _SCENARIOS, ids=[s[2] for s in _SCENARIOS])
def test_scenario_has_commands(yaml_path: Path, _base: Path, scenario_id: str):
    """Each registered scenario YAML must have at least one COMMAND step."""
    if not yaml_path.exists():
        pytest.skip(f"{yaml_path} not found")
    matching = [c for c in _CASES if c.scenario_id == scenario_id]
    assert len(matching) > 0, f"No COMMAND steps found in {yaml_path.name}"


def _scenarios_using_fixture() -> list[tuple[Path, Path, str, Path]]:
    """Return (yaml_path, base_dir, scenario_id, fixture_path) for scenarios that need fixtures."""
    cases: list[tuple[Path, Path, str, Path]] = []
    for yaml_path, base_dir, scenario_id in _SCENARIOS:
        if not yaml_path.exists():
            continue
        with open(yaml_path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
        working_dir = (base_dir / raw.get("working_dir", ".")).resolve()
        fixture = working_dir / "fixtures" / "events.jsonl"
        uses_fixture = any(
            "fixtures/events.jsonl" in step.get("command", "")
            for section in raw.get("sections", [])
            for step in section.get("steps", [])
            if step.get("type") == "command"
        )
        if uses_fixture:
            cases.append((yaml_path, base_dir, scenario_id, fixture))
    return cases


_FIXTURE_SCENARIOS = _scenarios_using_fixture()


@pytest.mark.parametrize(
    "yaml_path,_base,scenario_id,fixture",
    _FIXTURE_SCENARIOS,
    ids=[s[2] for s in _FIXTURE_SCENARIOS],
)
def test_scenario_fixture_exists(
    yaml_path: Path, _base: Path, scenario_id: str, fixture: Path,
):
    """Scenarios that reference fixtures/events.jsonl must ship that file."""
    assert fixture.exists(), (
        f"Fixture events.jsonl not found for scenario '{scenario_id}': {fixture}"
    )

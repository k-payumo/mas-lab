"""Tutorial execution engine — runs steps with caching and state tracking."""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from mas.lab.tutorial.environment import build_exec_env
from mas.lab.tutorial.schema import Scenario, Section, Step, StepType


@dataclass
class StepResult:
    """Result of executing a single step."""

    step: Step
    section_id: str
    output: str = ""
    exit_code: int = 0
    duration_s: float = 0.0
    cached: bool = False
    artifact_data: Any = None
    error: str = ""
    # Raw content of step.output_file (if set), populated after command runs.
    # Used by render_step_html to display an inline artifact viz panel.
    output_file_content: str = ""


@dataclass
class EngineState:
    """Playback state of the tutorial engine."""

    current_index: int = 0          # Global flat index
    total_steps: int = 0
    paused: bool = False
    results: List[StepResult] = field(default_factory=list)
    started_at: float = 0.0

    @property
    def progress_pct(self) -> float:
        if self.total_steps == 0:
            return 0.0
        return (self.current_index / self.total_steps) * 100


class TutorialEngine:
    """Core engine: loads scenario, executes steps, manages cache.

    The engine is renderer-agnostic — it provides hooks for CLI, TUI, or
    web frontends to subscribe to step lifecycle events.
    """

    def __init__(
        self,
        scenario: Scenario,
        *,
        working_dir: Optional[Path] = None,
        cache_dir: Optional[Path] = None,
        live_exec: bool = True,
        env: Optional[Dict[str, str]] = None,
        scenario_dir: Optional[Path] = None,
    ) -> None:
        self.scenario = scenario
        if working_dir:
            self.working_dir = working_dir
        else:
            # Resolve working_dir relative to CWD first; if the result doesn't
            # exist (e.g. user ran from inside the scenarios/ directory and the
            # YAML path is relative to the repo root), fall back to scenario_dir.
            _resolved = Path(scenario.working_dir).resolve()
            if not _resolved.exists() and scenario_dir is not None:
                self.working_dir = scenario_dir.resolve()
            else:
                self.working_dir = _resolved
        self.cache_dir = cache_dir or (self.working_dir / scenario.cache_dir)
        self.live_exec = live_exec
        self.exec_mode = "cached" if live_exec else "offline"  # online | cached | offline
        self.scenario_dir = scenario_dir or self.working_dir

        # ── Per-tutorial temp directory ──────────────────────────────────────
        # Created fresh for every engine instance so parallel tutorials don't
        # share state.  Removed on close() / atexit on a best-effort basis.
        # Exposed to subprocesses as $MAS_TEMP.
        prefix = (
            scenario.temp_dir_prefix
            or re.sub(r"[^a-z0-9-]", "-", scenario.name.lower())[:24]
            or "tutorial"
        )
        self.temp_dir: Path = Path(tempfile.mkdtemp(prefix=f"mas-{prefix}-"))
        self._temp_cleaned: bool = False
        atexit.register(self._cleanup_temp)

        # Build execution environment with proper venv, PYTHONPATH, fixtures
        self.env = build_exec_env(
            scenario_dir=self.scenario_dir,
            working_dir=self.working_dir,
            extra_env={**(scenario.env or {}), **(env or {})},
            temp_dir=self.temp_dir,
        )

        # Seed fixtures into $MAS_TEMP for live mode (so later steps that
        # depend on earlier live steps still work when jumping ahead, or when
        # the live step has not run yet).
        if live_exec and scenario.fixtures_seed:
            self._seed_fixtures()

        self._flat = scenario.flat_steps()

        # Prepend a virtual outline slide as step 0, unless the scenario
        # already starts with a slide (author-provided overview/outline).
        first_step = self._flat[0][2] if self._flat else None
        if scenario.sections and (first_step is None or first_step.type != StepType.SLIDE):
            lines = []
            for i, sec in enumerate(scenario.sections, 1):
                item = f"{i}. **{sec.title}**"
                if sec.description:
                    item += f" — {sec.description}"
                lines.append(item)
            outline_content = "\n".join(lines)
            outline_step = Step(
                type=StepType.SLIDE,
                title="Outline",
                content=outline_content,
            )
            _overview_sec = Section(id="00", title="Overview")
            self._flat.insert(0, (_overview_sec, 0, outline_step))

        self.state = EngineState(total_steps=len(self._flat))

        # Event callbacks (set by renderers)
        self.on_step_start: Optional[Callable[[Section, Step, int], None]] = None
        self.on_step_complete: Optional[Callable[[StepResult], None]] = None
        self.on_section_enter: Optional[Callable[[Section], None]] = None
        self.on_pause: Optional[Callable[[], None]] = None

    # -- Navigation --------------------------------------------------------

    def current_step(self) -> Optional[tuple[Section, int, Step]]:
        if 0 <= self.state.current_index < len(self._flat):
            return self._flat[self.state.current_index]
        return None

    def goto(self, index: int) -> None:
        """Jump to a specific global step index."""
        self.state.current_index = max(0, min(index, len(self._flat) - 1))

    def goto_section(self, section_id: str) -> None:
        """Jump to the first step of a named section."""
        for i, (sec, _, _) in enumerate(self._flat):
            if sec.id == section_id:
                self.state.current_index = i
                return
        raise ValueError(f"Section not found: {section_id}")

    def next(self) -> Optional[StepResult]:
        """Execute current step and advance."""
        current = self.current_step()
        if current is None:
            return None

        section, step_idx, step = current
        result = self._execute_step(section, step)
        self.state.results.append(result)
        self.state.current_index += 1
        return result

    def skip(self) -> None:
        """Skip current step without executing."""
        self.state.current_index += 1

    def prev(self) -> None:
        """Go back one step."""
        self.state.current_index = max(0, self.state.current_index - 1)

    def pause(self) -> None:
        self.state.paused = True
        if self.on_pause:
            self.on_pause()

    def resume(self) -> None:
        self.state.paused = False

    # -- Execution ---------------------------------------------------------

    def _execute_step(self, section: Section, step: Step) -> StepResult:
        """Execute a single step, respecting cache."""
        if self.on_step_start:
            self.on_step_start(section, step, self.state.current_index)

        t0 = time.monotonic()
        result = StepResult(step=step, section_id=section.id)

        if step.type == StepType.COMMAND:
            result = self._run_command(section, step)
        elif step.type == StepType.ARTIFACT:
            result = self._load_artifact(section, step)
        elif step.type in (StepType.NARRATIVE, StepType.SLIDE, StepType.CODE):
            result = StepResult(step=step, section_id=section.id, output=step.content)
        elif step.type == StepType.CHECKPOINT:
            result = StepResult(step=step, section_id=section.id)
            self.pause()

        result.duration_s = time.monotonic() - t0

        if self.on_step_complete:
            self.on_step_complete(result)

        return result

    # -- Temp dir management -----------------------------------------------

    def _seed_fixtures(self) -> None:
        """Copy fixture files declared in ``fixtures_seed`` to ``$MAS_TEMP``.

        In live mode this initialises the temp dir with pre-computed offline
        parity data so that tutorial steps which depend on earlier live steps
        still work even when the user jumps ahead or the live command failed.
        """
        for seed in self.scenario.fixtures_seed:
            if not seed.src:
                continue
            src = self.working_dir / seed.src
            if not src.exists():
                # Also try relative to scenario_dir
                src = self.scenario_dir / seed.src
            if not src.exists():
                continue
            dst_rel = seed.dst or src.name
            dst = self.temp_dir / dst_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                if src.is_dir():
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                else:
                    shutil.copy2(src, dst)
            except OSError:
                pass  # best-effort — don't fail the tutorial

    def _cleanup_temp(self) -> None:
        """Remove the per-tutorial temp directory (best-effort)."""
        if self._temp_cleaned:
            return
        self._temp_cleaned = True
        if self.temp_dir and self.temp_dir.exists():
            try:
                shutil.rmtree(self.temp_dir)
            except OSError:
                pass

    def close(self) -> None:
        """Release resources and clean up the temp directory.

        Called automatically on process exit via atexit.  Can also be called
        explicitly (e.g., on web-server shutdown) for prompt cleanup.
        """
        self._cleanup_temp()

    def __enter__(self) -> "TutorialEngine":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # -- Output-file helpers -----------------------------------------------

    def _expand_temp(self, raw: str) -> str:
        """Expand $MAS_TEMP / ${MAS_TEMP} in a path string."""
        raw = raw.replace("${MAS_TEMP}", str(self.temp_dir))
        raw = raw.replace("$MAS_TEMP", str(self.temp_dir))
        return raw

    def _resolve_output_file(self, step: "Step") -> Optional[Path]:
        """Resolve step.output_file to a readable Path.

        Resolution order:
        1. The actual file at the expanded path (exists after live command ran).
        2. step.output_file_offline (explicit fallback declared in YAML).
        3. Auto-fallback via fixtures_seed: if the dst filename matches the
           output_file basename, use the seed src (e.g. fixtures/kg.json).
        """
        raw = step.output_file
        if not raw:
            return None

        expanded = self._expand_temp(raw)
        path = Path(expanded) if Path(expanded).is_absolute() else self.working_dir / expanded
        if path.exists():
            return path

        # Explicit offline fallback
        if step.output_file_offline:
            fb = self.working_dir / step.output_file_offline
            if fb.exists():
                return fb

        # Auto-fallback: match filename against fixtures_seed dst entries
        target_name = Path(expanded).name
        for seed in self.scenario.fixtures_seed:
            seed_dst = seed.dst or Path(seed.src).name
            if Path(seed_dst).name == target_name:
                src = self.working_dir / seed.src
                if not src.exists():
                    src = self.scenario_dir / seed.src
                if src.exists():
                    return src

        return None

    def _attach_output_file(self, step: "Step", result: StepResult) -> None:
        """Read step.output_file and attach its content to result."""
        path = self._resolve_output_file(step)
        if path:
            try:
                result.output_file_content = path.read_text(encoding="utf-8")
            except OSError:
                pass

    def _run_command(self, section: Section, step: Step) -> StepResult:
        """Run a shell command, with optional caching.

        Behavior depends on exec_mode:
        - 'online': always execute live, then cache result
        - 'cached' (default): use cache if available, else execute live
        - 'offline': use cache only, never execute
        """
        exec_mode = getattr(self, "exec_mode", "cached")

        # Check cache first (unless online mode which always re-executes)
        if step.cache_key and exec_mode != "online":
            cached = self._read_cache(step.cache_key)
            if cached is not None:
                result = StepResult(
                    step=step,
                    section_id=section.id,
                    output=cached,
                    cached=True,
                )
                self._attach_output_file(step, result)
                return result

        if not self.live_exec:
            # Offline: use expected_output from YAML if available
            r = StepResult(
                step=step,
                section_id=section.id,
                output=step.expected_output if step.expected_output
                    else "[live execution disabled — no expected_output in YAML]",
                cached=True,
                error="" if step.expected_output else "no_cache",
            )
            self._attach_output_file(step, r)
            return r

        # Live execution
        try:
            proc = subprocess.run(
                step.command,
                shell=True,
                capture_output=True,
                text=True,
                cwd=str(self.working_dir),
                env=self.env,
                timeout=120,
            )
            # Display: merge stdout+stderr so the user sees the full picture.
            # Cache: stdout-only so that library warnings (e.g. missing optional
            # packages emitted to stderr) don't pollute the shipped fixtures.
            output = proc.stdout + proc.stderr
            cache_output = proc.stdout or output   # fall back to merged if stdout empty
            result = StepResult(
                step=step,
                section_id=section.id,
                output=output,
                exit_code=proc.returncode,
            )

            # Cache only on success AND expected output present (prevents
            # caching empty/wrong results from commands with unmet dependencies)
            if step.cache_key and proc.returncode == step.expected_exit_code:
                if not step.expected_output or step.expected_output in output:
                    self._write_cache(step.cache_key, cache_output)

            self._attach_output_file(step, result)
            return result
        except subprocess.TimeoutExpired:
            return StepResult(
                step=step,
                section_id=section.id,
                error="Command timed out (120s)",
                exit_code=124,
            )
        except Exception as exc:
            return StepResult(
                step=step,
                section_id=section.id,
                error=str(exc),
                exit_code=1,
            )

    def _load_artifact(self, section: Section, step: Step) -> StepResult:
        """Load an artifact file for display.

        ``step.artifact_path`` may contain ``$MAS_TEMP`` which is resolved to
        ``self.temp_dir`` before the path is opened.
        """
        raw_path = step.artifact_path
        if "$MAS_TEMP" in raw_path or "${MAS_TEMP}" in raw_path:
            raw_path = raw_path.replace("${MAS_TEMP}", str(self.temp_dir))
            raw_path = raw_path.replace("$MAS_TEMP", str(self.temp_dir))
        art_path = self.working_dir / raw_path
        if not art_path.exists():
            return StepResult(
                step=step,
                section_id=section.id,
                error=f"Artifact not found: {art_path}",
            )

        try:
            content = art_path.read_text(encoding="utf-8")
            artifact_data = None
            if step.artifact_type == "json":
                artifact_data = json.loads(content)
            elif step.artifact_type == "table":
                artifact_data = content  # CSV or table text
            else:
                artifact_data = content

            return StepResult(
                step=step,
                section_id=section.id,
                output=content[:2000],  # Truncate for display
                artifact_data=artifact_data,
            )
        except Exception as exc:
            return StepResult(
                step=step, section_id=section.id, error=str(exc)
            )

    # -- Cache -------------------------------------------------------------

    def _cache_path(self, key: str) -> Path:
        safe_key = hashlib.sha256(key.encode()).hexdigest()[:16]
        return self.cache_dir / f"{safe_key}.txt"

    def _read_cache(self, key: str) -> Optional[str]:
        p = self._cache_path(key)
        if p.exists() and p.stat().st_size > 0:
            return p.read_text(encoding="utf-8")
        return None

    def _write_cache(self, key: str, content: str) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_path(key).write_text(content, encoding="utf-8")

    # -- Outline -----------------------------------------------------------

    def outline(self) -> List[Dict[str, Any]]:
        """Return the scenario outline for navigation.

        Indices returned here match the STEPS_DATA indices used in the renderer.
        The engine may prepend a virtual overview step at flat index 0; we
        compute the real offset by finding where the first scenario section's
        first step sits in self._flat.
        """
        # Find offset: how many non-scenario steps are prepended (0 or 1)
        offset = 0
        if self._flat:
            first_sec_id = self.scenario.sections[0].id if self.scenario.sections else None
            for flat_idx, (sec, _, _) in enumerate(self._flat):
                if sec.id == first_sec_id:
                    offset = flat_idx
                    break

        result = []
        global_idx = offset
        for section in self.scenario.sections:
            sec_entry = {
                "id": section.id,
                "title": section.title,
                "description": section.description,
                "start_index": global_idx,
                "step_count": len(section.steps),
                "steps": [],
            }
            for step in section.steps:
                sec_entry["steps"].append({
                    "index": global_idx,
                    "type": step.type.value,
                    "title": step.title or step.type.value,
                })
                global_idx += 1
            result.append(sec_entry)
        return result

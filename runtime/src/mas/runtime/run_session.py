"""RunSession — structured, reproducible run folders for MAS executions.

Every `mas-ctl run-mas` call creates one RunSession.  The session
owns a dated, human-readable folder under a configurable runs root:

    <runs_root>/<mas_id>/<YYYYMMDD-HHMMSS>-<scenario>-<uuid8>/
        run.json          # immutable manifest: config, prompt, overlay, flavour
        traces/
            events.jsonl  # structured observability (ObservabilityPlugin output)
        run.log           # captured exchange log (stdout from -v verbosity)
        cache/            # symlink or subdir into per-app LLM cache

The session integrates with MasRuntime via the ``run_output_dir`` constructor
parameter (preferred) or the ``RUN_OUTPUT_DIR`` env var fallback for subprocess
callers (e.g. server.py).  See ``RunSession.as_env()`` for details.

Replay
------
A completed session can be replayed through any EvalContract plugin:

    session = RunSession.open("~/mas-data/runs/sre-triage/20260223-142031-baseline-a3f9b2c0")
    plugin  = IoCEvalPlugin()
    plugin.replay_jsonl(session.telemetry_path)
    print(plugin.get_metrics())

Both the human and the CI pipeline can reproduce the exact same analysis from
the stored JSONL — no live LLM required (provided the LLM cache is populated).
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


# Default runs root:  $MAS_RUNS_ROOT  → ~/.mas/runs
# Try to align with mas.lab.paths.runs_root() when mas-lab is installed;
# fall back to the canonical path (~/.mas/runs) when it is not.
def _resolve_default_runs_root() -> Path:
    env = os.getenv("MAS_RUNS_ROOT", "").strip()
    if env:
        return Path(env).expanduser()
    
    # Use UserConfig if available
    try:
        from mas.runtime.user_config import get_user_config
        user_config = get_user_config()
        return user_config.runs_dir
    except ImportError:
        pass
    
    # Fallback: try mas.lab.paths if installed
    try:
        from mas.lab.paths import runs_root as _ml_runs_root
        return _ml_runs_root()
    except ImportError:
        pass
    
    # Final fallback: ~/.mas/runs (new unified location)
    return Path.home() / ".mas" / "runs"


_DEFAULT_RUNS_ROOT = _resolve_default_runs_root()


class RunSession:
    """Owns the lifecycle of one MAS execution's output folder."""

    def __init__(self, path: Path) -> None:
        self.path = path

    # ------------------------------------------------------------------
    # Factory methods
    # ------------------------------------------------------------------

    @classmethod
    def create(
        cls,
        mas_id: str,
        *,
        scenario: str = "run",
        runs_root: Optional[Path] = None,
        manifest: Optional[Dict[str, Any]] = None,
    ) -> "RunSession":
        """Create a new run session folder and write the run manifest.

        Args:
            mas_id:     The MAS identifier (from mas.yaml spec.id or config key).
            scenario:   Label for folder naming (e.g. "run", "baseline").
                        Defaults to "run" for plain mas-ctl invocations;
                        mas-lab passes the experiment scenario name.
            runs_root:  Root directory for all runs.  Defaults to $MAS_RUNS_ROOT
                        or ./runs.
            manifest:   Extra metadata to record in run.json (config snapshot,
                        prompt, flavour name, etc.).

        Returns:
            RunSession with ``path`` pointing to the freshly created folder.
        """
        root = runs_root or _DEFAULT_RUNS_ROOT
        now  = datetime.now(timezone.utc)
        short_id = uuid.uuid4().hex[:8]
        folder_name = f"{now.strftime('%Y%m%d-%H%M%S')}-{scenario}-{short_id}"
        session_path = root / mas_id / folder_name
        session_path.mkdir(parents=True, exist_ok=True)
        (session_path / "traces").mkdir(exist_ok=True)

        session = cls(session_path)

        # Write immutable run manifest
        run_manifest: Dict[str, Any] = {
            "run_id":    short_id,
            "mas_id":    mas_id,
            "scenario":  scenario,
            "created_at": now.isoformat(),
            "folder":    str(session_path),
            "env":       _collect_env_metadata(),
        }
        if manifest:
            run_manifest.update(manifest)

        session.manifest_path.write_text(
            json.dumps(run_manifest, indent=2, default=str),
            encoding="utf-8",
        )
        return session

    @classmethod
    def open(cls, path: str | Path) -> "RunSession":
        """Open an existing session folder for replay or inspection."""
        p = Path(path)
        if not p.is_dir():
            raise FileNotFoundError(f"RunSession folder not found: {p}")
        return cls(p)

    # ------------------------------------------------------------------
    # Path properties
    # ------------------------------------------------------------------

    @property
    def manifest_path(self) -> Path:
        """run.json — immutable execution manifest."""
        return self.path / "run.json"

    @property
    def telemetry_path(self) -> Path:
        """traces/events.jsonl — structured observability (ObservabilityPlugin)."""
        return self.path / "traces" / "events.jsonl"

    @property
    def log_path(self) -> Path:
        """run.log — captured exchange log (stdout from verbose run)."""
        return self.path / "run.log"

    @property
    def cache_dir(self) -> Path:
        """cache/ — per-run view into the per-app LLM cache."""
        d = self.path / "cache"
        d.mkdir(exist_ok=True)
        return d

    @property
    def run_id(self) -> str:
        """Short UUID used in the folder name."""
        return self.path.name.split("-")[-1]

    # ------------------------------------------------------------------
    # Environment integration
    # ------------------------------------------------------------------

    def as_env(self) -> Dict[str, str]:
        """Return env var overrides for subprocess / legacy callers.

        Prefer passing ``run_output_dir`` directly to the ``MasRuntime``
        constructor instead of updating ``os.environ`` — that avoids
        cross-run contamination in benchmarks that loop over many runs
        in the same process::

            runtime = MasRuntime(
                config, base_path, flavour=flavour,
                run_output_dir=str(session.path),
            )

        Use ``as_env()`` only when spawning a subprocess (e.g. server.py)
        that cannot receive the value through a function parameter.
        """
        return {
            "RUN_OUTPUT_DIR":    str(self.path),   # subprocess / legacy fallback
            "UI_RUN_ID":         self.run_id,
            # Make the LLM cache plugin aware of this run
            "MAS_LLM_CACHE_DIR": str(_app_cache_root_from_session(self)),
        }

    # ------------------------------------------------------------------
    # Manifest helpers
    # ------------------------------------------------------------------

    def read_manifest(self) -> Dict[str, Any]:
        if not self.manifest_path.exists():
            return {}
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def update_manifest(self, extra: Dict[str, Any]) -> None:
        """Merge extra fields into run.json (e.g. final status, duration)."""
        m = self.read_manifest()
        m.update(extra)
        self.manifest_path.write_text(
            json.dumps(m, indent=2, default=str), encoding="utf-8"
        )

    # ------------------------------------------------------------------
    # Listing helpers
    # ------------------------------------------------------------------

    @classmethod
    def list_runs(
        cls,
        mas_id: str,
        runs_root: Optional[Path] = None,
        limit: int = 20,
    ) -> list["RunSession"]:
        """Return the most-recent ``limit`` sessions for a given MAS."""
        root = (runs_root or _DEFAULT_RUNS_ROOT) / mas_id
        if not root.is_dir():
            return []
        sessions = [cls(p) for p in sorted(root.iterdir(), reverse=True) if p.is_dir()]
        return sessions[:limit]

    def __repr__(self) -> str:
        return f"RunSession({self.path})"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _app_cache_root_from_session(session: RunSession) -> Path:
    """Derive the per-app LLM cache root from a session.

    Uses ~/.mas/cache/agents/<mas_id>/ (new unified location).
    Falls back to $MAS_LLM_CACHE_DIR if set.
    """
    override = os.getenv("MAS_LLM_CACHE_DIR", "").strip()
    if override:
        return Path(override)
    
    mas_id = session.path.parent.name  # runs/<mas_id>/<folder>
    
    # Use UserConfig if available
    try:
        from mas.runtime.user_config import get_user_config
        user_config = get_user_config()
        return user_config.cache_dir / "agents" / mas_id
    except ImportError:
        pass
    
    # Fallback to new unified location
    return Path.home() / ".mas" / "cache" / "agents" / mas_id


def _collect_env_metadata() -> Dict[str, Any]:
    """Collect reproducibility metadata written into every ``run.json``.

    Captures Python version, platform, installed package versions for the
    core framework packages, and the current git commit hash.  All fields
    are best-effort: any individual failure is silently skipped so that
    metadata collection never blocks or breaks a run.
    """
    meta: Dict[str, Any] = {
        "python": sys.version,
        "platform": platform.platform(),
    }
    # Package versions — the three co-versioned framework packages.
    try:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as _pkg_ver
        pkgs: Dict[str, str] = {}
        for _name in ("agent-runtime", "mas-lab", "mas-ctl"):
            try:
                pkgs[_name] = _pkg_ver(_name)
            except PackageNotFoundError:
                pass
        if pkgs:
            meta["packages"] = pkgs
    except Exception:  # noqa: BLE001
        pass
    # Git commit — short hash of HEAD, if available.
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if result.returncode == 0:
            meta["git_commit"] = result.stdout.strip()
        # Also capture dirty-working-tree flag so we know if results are
        # reproducible from the recorded commit.
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if dirty.returncode == 0:
            meta["git_dirty"] = bool(dirty.stdout.strip())
    except Exception:  # noqa: BLE001
        pass
    return meta

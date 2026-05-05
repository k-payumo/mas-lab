"""MAS execution engine — the library core behind ``mas-ctl run-mas``.

This module contains only pure Python functions with no dependency on any
CLI framework (argparse, click, etc.).  Import it directly when you want to
drive a MAS run programmatically::

    from mas.ctl._runner import execute_run_mas

    exit_code = execute_run_mas(
        manifest="cognitive-mas/examples/sre-triage/mas.yaml",
        prompt="Payment service P95 latency spiked to 4.2 s",
        flavour="local",
    )

Workspace-config defaults (``mas-workspace.yaml``) are intentionally **not**
applied here — that is the responsibility of the CLI layer.  Callers must pass
resolved values.
"""
from __future__ import annotations

import contextlib
import importlib.resources
import logging
import os
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Input format detection & directory resolution
# ---------------------------------------------------------------------------

def resolve_input(
    path: "str | Path",
    input_format: str = "auto",
) -> tuple["_ResolvedInput", str]:
    """Resolve an input path to a concrete loading strategy.

    Returns
    -------
    (_ResolvedInput, format_label)
        A resolved input descriptor and a human-readable format label.

    The returned ``_ResolvedInput`` carries all information needed to load the
    input through the correct code path (MAS YAML, OC workspace, directory, etc.).
    """
    from mas.runtime.core.input_format import (
        InputFormat,
        detect_input_format,
    )
    path = Path(path).expanduser().resolve()
    hint = InputFormat(input_format)
    detection = detect_input_format(path, hint=hint)

    return _ResolvedInput(
        format=detection.format,
        path=detection.resolved_path,
        detail=detection.detail,
    ), detection.format.value


class _ResolvedInput:
    """Intermediate result of input resolution."""

    __slots__ = ("format", "path", "detail")

    def __init__(self, format: "Any", path: Path, detail: str) -> None:
        self.format = format
        self.path = path
        self.detail = detail


def synthesize_mas_from_openclaw(
    workspace_dir: Path,
    agent_id: str | None = None,
) -> tuple[dict, Path]:
    """Build a MAS-compatible config dict from an OpenClaw workspace.

    For multi-agent workspaces, discovers all agents, parses AGENTS.md
    for delegation topology, and builds a full MAS config.

    Returns
    -------
    (config_dict, base_path)
    """
    from mas.library.openclaw.oc_workspace_loader import (
        discover_agents,
        load_all_agents,
        load_workspace_manifest,
    )

    all_manifests = load_all_agents(workspace_dir)
    if not all_manifests:
        raise FileNotFoundError(f"No agents found in {workspace_dir}")

    # Determine entry agent — prefer the one with delegates_to (broker role),
    # fall back to explicit agent_id or first agent.
    if agent_id:
        entry_manifest = next((m for m in all_manifests if m["id"] == agent_id), None)
        if entry_manifest is None:
            raise FileNotFoundError(
                f"Agent '{agent_id}' not found. Available: {[m['id'] for m in all_manifests]}"
            )
        entry_id = agent_id
    else:
        # Heuristic: the agent that delegates to others is the broker/entry
        brokers = [m for m in all_manifests if m.get("_delegates_to")]
        if brokers:
            entry_manifest = brokers[0]
            entry_id = entry_manifest["id"]
        else:
            entry_manifest = all_manifests[0]
            entry_id = entry_manifest["id"]

    # Build agent configs
    agent_cfgs: list[dict[str, Any]] = []
    for m in all_manifests:
        spec = m.get("spec", {})
        role = spec.get("role", {})
        delegates = m.get("_delegates_to", [])
        acfg: dict[str, Any] = {
            "id": m["id"],
            "role_instructions": role.get("instructions", ""),
            "pattern_framework": "react",
            "skills_enabled": True,
            "_source": "openclaw_workspace",
            "_workspace_root": str(workspace_dir),
        }
        if m["id"] == entry_id:
            acfg["role"] = "broker"
            if delegates:
                acfg["delegates_to"] = delegates
        else:
            acfg["role"] = "specialist"
        agent_cfgs.append(acfg)

    config: dict[str, Any] = {
        "mas": {
            "id": entry_id,
            "entry_agent": entry_id,
            "telemetry": {
                "path": "output/events.jsonl",
            },
        },
        "agents": agent_cfgs,
        "_openclaw_workspace": str(workspace_dir),
        "_openclaw_agent_id": entry_id,
    }

    logger.info(
        "Synthesized MAS config from OpenClaw workspace: %s (%d agents, entry=%s)",
        workspace_dir, len(agent_cfgs), entry_id,
    )
    return config, workspace_dir


# ---------------------------------------------------------------------------
# Config loading helpers
# ---------------------------------------------------------------------------

def load_mas_config(manifest: Path) -> tuple[dict, Path]:
    """Load a MAS config dict from a manifest path.

    * ``.json`` → plain JSON load, ``base_dir = json.parent``.
    * ``.yaml`` → load via YAMLMASLoader.

    Returns:
        ``(config_dict, base_path)`` — ``base_path`` is used by ``MasRuntime``
        for relative-path resolution.
    """
    if manifest.suffix.lower() == ".json":
        from mas.runtime.config import load_config
        return load_config(str(manifest)), manifest

    try:
        from mas.runtime.manifest.loaders import YAMLMASLoader
        mas_manifest = YAMLMASLoader().load_mas(manifest)
        config = dict(mas_manifest._raw)
        return config, manifest
    except Exception as e:
        raise RuntimeError(
            f"Failed to load MAS manifest {manifest}: {e}"
        ) from e


def auto_load_env(
    manifest: Path,
    explicit_env: str | None,
    env_required: bool = True,
) -> None:
    """Load a .env file: explicit path -> CWD/.env -> manifest-dir/.env.

    Args:
        manifest: Path to the manifest file (used to derive the fallback dir).
        explicit_env: Explicit path to a .env file.
        env_required: When True (default for CLI --env flag), raise
            FileNotFoundError if the file is missing.  When False (workspace
            config default), log a warning and continue so that users who have
            not yet created .env.local are not blocked.
    """
    try:
        from mas.runtime.config import load_env_file
    except ImportError:
        return

    if explicit_env:
        env_path = Path(explicit_env)
        if not env_path.exists():
            if not env_required:
                logger.warning(
                    "env file not found (from workspace config): %s -- "
                    "copy .env.example to that path and fill in your API keys.",
                    env_path,
                )
                return
            raise FileNotFoundError(f"env file not found: {env_path}")
        load_env_file(str(env_path), override=True)
        logger.info("Loaded env (explicit): %s", env_path)
        return

    for candidate in [Path.cwd() / ".env", manifest.parent / ".env"]:
        if candidate.exists():
            load_env_file(str(candidate), override=False)
            logger.info("Loaded env (auto): %s", candidate)
            return

    # Walk up toward workspace root (same heuristic as flavour resolution).
    start = manifest.resolve().parent.parent
    current = start
    for _ in range(6):
        candidate = current / ".env"
        if candidate.exists():
            load_env_file(str(candidate), override=False)
            logger.info("Loaded env (walk-up): %s", candidate)
            return
        if (current / ".git").exists() or current.parent == current:
            break
        current = current.parent


def load_bundled_flavour(name: str) -> Any | None:
    """Load a FlavourManifest from the ``mas.library.standard`` package (generic defaults).

    Names with slashes (e.g. ``autonomous/openclaw``) are normalised to
    hyphens (``autonomous-openclaw``) for flat file-system lookup.
    """
    try:
        from mas.runtime.manifest.flavour_manifest import FlavourManifest
        flat_name = name.replace("/", "-")
        resource = importlib.resources.files("mas.library.standard").joinpath("flavours", f"{flat_name}.yaml")
        with contextlib.ExitStack() as stack:
            path = stack.enter_context(importlib.resources.as_file(resource))
            if path.exists():
                flavour = FlavourManifest.load(path)
                logger.info(f"Flavour: {flavour.name} (mas-library-standard default)")
                return flavour
    except Exception as exc:
        logger.debug(f"mas-library-standard flavour '{name}' not available: {exc}")
    return None


def _load_bundled_patch(name: str) -> Any | None:
    """Load a PatchManifest from the ``mas.library.standard`` package."""
    try:
        from mas.runtime.manifest.patch_manifest import PatchManifest
        resource = importlib.resources.files("mas.library.standard").joinpath("patches", f"{name}.yaml")
        with contextlib.ExitStack() as stack:
            path = stack.enter_context(importlib.resources.as_file(resource))
            if path.exists():
                patch = PatchManifest.load(path)
                logger.debug(f"Patch: {patch.name} (mas-library-standard)")
                return patch
    except Exception as exc:
        logger.debug(f"mas-library-standard patch '{name}' not available: {exc}")
    return None


def _find_workspace_root_patch(name: str, above: Path) -> Path | None:
    """Walk up from *above* to find a workspace-level ``patches/<name>.yaml``."""
    current = above
    for _ in range(6):
        candidate = current / "patches" / f"{name}.yaml"
        if candidate.exists():
            return candidate
        if (current / ".git").exists() or current.parent == current:
            break
        current = current.parent
    return None


def load_patch_manifest(name_or_path: str, manifest: Path) -> Any | None:
    """Resolve and load a PatchManifest.

    Resolution order:
    1. *name_or_path* is an existing file path → load directly.
    2. Name → ``<manifest_dir>/patches/<name>.yaml``.
    3. Walk up from ``<manifest_dir>`` for a workspace-root ``patches/<name>.yaml``.
    4. ``mas.library.standard/patches/<name>.yaml`` (generic, bundled).
    5. Nothing found → ``None``.
    """
    try:
        from mas.runtime.manifest.patch_manifest import PatchManifest
    except ImportError:
        return None

    p = Path(name_or_path)
    if p.exists():
        patch = PatchManifest.load(p)
        logger.debug(f"Patch: {patch.name} ({p})")
        return patch

    name = name_or_path

    app_candidate = manifest.parent / "patches" / f"{name}.yaml"
    if app_candidate.exists():
        patch = PatchManifest.load(app_candidate)
        logger.debug(f"Patch: {patch.name} ({app_candidate})")
        return patch

    ws_candidate = _find_workspace_root_patch(name, manifest.parent.parent)
    if ws_candidate:
        patch = PatchManifest.load(ws_candidate)
        logger.debug(f"Patch: {patch.name} ({ws_candidate})")
        return patch

    return _load_bundled_patch(name)


def _find_workspace_root_flavour(name: str, above: Path) -> Path | None:
    """Walk up from *above* to find a workspace-level ``flavours/<name>.yaml``.

    Starts one directory above the manifest dir and climbs until the git root
    (directory containing ``.git``) or filesystem root.  The first matching
    ``flavours/<name>.yaml`` found is returned.  This allows a workspace-root
    ``flavours/`` directory to serve as the shared default for all projects.
    """
    current = above
    for _ in range(6):
        candidate = current / "flavours" / f"{name}.yaml"
        if candidate.exists():
            return candidate
        if (current / ".git").exists() or current.parent == current:
            break
        current = current.parent
    return None


def load_flavour_manifest(flavour_arg: str | None, manifest: Path) -> Any | None:
    """Resolve and load a FlavourManifest.

    Resolution order:
    1. *flavour_arg* is an existing file path → load directly.
    2. *flavour_arg* is a name (default ``"local"``) → look for
       ``<manifest_dir>/flavours/<name>.yaml``.
    3. Walk up from ``<manifest_dir>`` to find a workspace-root
       ``flavours/<name>.yaml`` (stops at the ``.git`` root).
    4. ``mas.library.standard/flavours/<name>.yaml`` (generic, no infra_refs).
    5. Nothing found → ``None`` (per-agent config drives LLM).

    Projects can override any library flavour by placing their own
    ``flavours/<name>.yaml`` next to their ``mas.yaml``, or by providing
    a workspace-root ``flavours/<name>.yaml`` shared across all projects.
    """
    try:
        from mas.runtime.manifest.flavour_manifest import FlavourManifest
    except ImportError:
        return None

    name = flavour_arg or "local"

    if flavour_arg:
        p = Path(flavour_arg)
        if p.exists():
            flavour = FlavourManifest.load(p)
            logger.info(f"Flavour: {flavour.name} ({p})")
            return flavour

    app_candidate = manifest.parent / "flavours" / f"{name}.yaml"
    if app_candidate.exists():
        flavour = FlavourManifest.load(app_candidate)
        logger.info(f"Flavour: {flavour.name} ({app_candidate})")
        return flavour

    # Walk up toward the workspace root looking for a shared flavours/ dir
    ws_candidate = _find_workspace_root_flavour(name, manifest.parent.parent)
    if ws_candidate:
        flavour = FlavourManifest.load(ws_candidate)
        logger.info(f"Flavour: {flavour.name} ({ws_candidate})")
        return flavour

    return load_bundled_flavour(name)


def _merge_infra_refs_into_flavour(
    flavour_obj: Any | None,
    refs: "list[str]",
    manifest_path: Path,
) -> Any | None:
    """Merge CLI / workspace ``infra_refs`` into an effective flavour.

    Called after MAS-level infra_refs so that CLI flags take highest priority.
    """
    try:
        from mas.runtime.manifest.flavour_manifest import (
            FlavourManifest as _FM,
            _resolve_infra_ref,
        )
        from mas.runtime.manifest.infra_manifest import InfraManifest as _IM

        _loaded = []
        for ref in refs:
            try:
                _infra_path = _resolve_infra_ref(ref, manifest_path)
                _loaded.append(_IM.load(_infra_path))
                logger.debug("CLI/workspace infra_ref loaded: %s", ref)
            except Exception as exc:
                logger.warning("infra_ref '%s' failed: %s", ref, exc)

        if not _loaded:
            return flavour_obj

        if flavour_obj is None:
            flavour_obj = _FM(name="cli-infra")
        _existing = getattr(flavour_obj, "infra", None)
        _to_merge = ([_existing] if _existing else []) + _loaded
        flavour_obj.infra = _IM.merge(*_to_merge) if len(_to_merge) > 1 else _to_merge[0]

        # Inherit proxy settings where the flavour left them unset
        infra = flavour_obj.infra
        if not flavour_obj.llm.api_base and infra.proxy.api_base:
            flavour_obj.llm.api_base = infra.proxy.api_base
        if flavour_obj.llm.api_key_env == "OPENAI_API_KEY" and infra.proxy.api_key_env:
            flavour_obj.llm.api_key_env = infra.proxy.api_key_env
        if not flavour_obj.llm.model and infra.models.defaults.llm:
            flavour_obj.llm.model = infra.models.defaults.llm

        # Merge tool_providers from infra (infra defaults, flavour overrides)
        if infra.tool_providers:
            merged_tp = dict(infra.tool_providers)
            merged_tp.update(flavour_obj.tool_providers)
            flavour_obj.tool_providers = merged_tp

        logger.info("CLI/workspace infra_refs merged: %s", refs)
        return flavour_obj
    except Exception as exc:
        logger.warning("CLI/workspace infra_refs injection failed: %s", exc)
        return flavour_obj


# ---------------------------------------------------------------------------
# Core execution
# ---------------------------------------------------------------------------

def execute_run_mas(
    manifest: "str | Path | None" = None,
    prompt: str | None = None,
    flavour: str | None = None,
    env: str | None = None,
    env_required: bool = True,
    no_log: bool = False,
    verbose: int = 0,
    runs_dir: "str | Path | None" = None,
    patches: "list[str] | None" = None,
    infra_refs: "list[str] | None" = None,
    input_format: str = "auto",
    session_id: str | None = None,
    interactive: bool = False,
) -> int:
    """Run a MAS to completion and return an exit code (0 = success, 1 = error).

    All arguments are fully resolved values — workspace config defaults
    **must** be applied by the caller before invoking this function.

    Args:
        manifest: Path to ``mas.yaml``, a legacy JSON config, or a
            directory (OpenClaw workspace, MAS project, or agent directory).
            Defaults to ``mas.yaml`` in the current working directory.
        prompt: User prompt for the entry agent.  Reads stdin when ``None``.
        flavour: Flavour name or explicit path to a flavour YAML.
        env: Path to a ``.env`` file.  Auto-discovered when ``None``.
        no_log: Suppress JSONL event recording when ``True``.
        verbose: Verbosity level (0 = quiet, 1 = exchange log, 2+ = debug).
        runs_dir: Root directory for run session folders.  Overrides
            ``$MAS_RUNS_ROOT`` and the built-in default ``~/.mas/runs``.
        patches: Ordered list of patch names or file paths to apply.
            Patches are applied in order after the flavour and MAS config
            are loaded.  ``kind: Patch`` with ``target.kind: Flavour`` patches
            the flavour; ``MAS`` / ``any`` patches the MAS config dict.
        input_format: Input format hint.  ``"auto"`` (default) detects
            automatically; explicit values: ``"openclaw"``, ``"mas-yaml"``,
            ``"mas-directory"``, ``"agent-yaml"``, ``"agent-md"``,
            ``"agent-directory"``, ``"legacy-json"``.
        session_id: Resume an existing session by ID.  When ``None``, a new
            session is created automatically.
        interactive: When ``True``, run in multi-turn mode: prompt for user
            input after each response until the user sends ``/quit`` or
            presses Ctrl-D.

    Returns:
        ``0`` on success, ``1`` on any error.
    """
    manifest_path = Path(manifest) if manifest else Path.cwd() / "mas.yaml"

    # ── Directory / format-aware input resolution ─────────────────────────
    #
    # When the input is a directory (or the user explicitly requests a
    # non-file format), we resolve the input first and may take a
    # specialised code path (e.g. OpenClaw workspace → synthesised config).
    from mas.runtime.core.input_format import InputFormat

    _resolved = None
    try:
        _resolved, _fmt_label = resolve_input(manifest_path, input_format)
        logger.info("Input format: %s (%s)", _fmt_label, _resolved.detail)
    except (FileNotFoundError, ValueError) as exc:
        # Fall through to legacy path if we can't detect — the existing
        # error handling below will report the issue.
        logger.debug("Input format detection failed: %s", exc)

    if _resolved and _resolved.format == InputFormat.OPENCLAW_WORKSPACE:
        return _run_openclaw_workspace(
            workspace_dir=_resolved.path,
            prompt=prompt,
            flavour=flavour,
            env=env,
            env_required=env_required,
            no_log=no_log,
            verbose=verbose,
            runs_dir=runs_dir,
            patches=patches,
        )

    if _resolved and _resolved.format == InputFormat.MAS_DIRECTORY:
        # resolved_path points to the mas.yaml inside the directory
        manifest_path = _resolved.path

    if _resolved and _resolved.format in (
        InputFormat.AGENT_YAML,
        InputFormat.AGENT_MARKDOWN,
        InputFormat.AGENT_DIRECTORY,
    ):
        return _run_single_agent(
            agent_path=_resolved.path,
            prompt=prompt,
            flavour=flavour,
            env=env,
            env_required=env_required,
            no_log=no_log,
            verbose=verbose,
            runs_dir=runs_dir,
        )

    # ── Standard MAS file path (YAML / JSON) ─────────────────────────────
    auto_load_env(manifest_path, env, env_required=env_required)

    if not manifest_path.exists():
        logger.error("manifest not found: %s", manifest_path)
        return 1

    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip() or None

    try:
        config, base_path = load_mas_config(manifest_path)
    except Exception as e:
        logger.error("loading config: %s", e)
        return 1

    mas_id = config.get("mas", {}).get("id", manifest_path.stem)
    entry = config.get("mas", {}).get("entry_agent", "?")
    logger.info(
        "MAS=%s  entry=%s  prompt=%r",
        mas_id, entry, (prompt or "")[:80],
    )

    flavour_obj = load_flavour_manifest(flavour, manifest_path)

    # ---- Merge CLI / workspace infra_refs into the flavour -------------------
    if infra_refs:
        flavour_obj = _merge_infra_refs_into_flavour(flavour_obj, infra_refs, manifest_path)

    # ---- Apply patches -------------------------------------------------------
    # Load all requested patches once, then apply them in declaration order.
    # Flavour patches are applied first (modifying flavour_obj), then MAS/any
    # patches are applied to the config dict.
    _patches = []
    for name_or_path in (patches or []):
        pm = load_patch_manifest(name_or_path, manifest_path)
        if pm is None:
            logger.warning("Patch not found (skipped): %s", name_or_path)
        else:
            _patches.append(pm)
            logger.info("Patch loaded: %s (target=%s)", pm.name, pm.target_kind)

    if _patches:
        # 1. Flavour patches: re-instantiate flavour from merged _raw dict.
        try:
            from mas.runtime.manifest.flavour_manifest import FlavourManifest as _FM
            flavour_name = flavour_obj.name if flavour_obj else "local"
            for pm in _patches:
                if pm.matches("flavour", flavour_name):
                    if flavour_obj is None:
                        flavour_obj = _FM(name="patch-base")
                    raw = dict(flavour_obj._raw)
                    pm.apply(raw)
                    flavour_obj = _FM.from_dict(raw)
                    logger.info("Applied patch '%s' → Flavour '%s'", pm.name, flavour_name)
        except Exception as _pe:
            logger.warning("Flavour patch failed (%s) — continuing", _pe)

        # 2. MAS/any patches: merge into the config dict.
        _mas_id_for_pm = (config.get("mas") or {}).get("id") or mas_id
        for pm in _patches:
            if pm.matches("mas", _mas_id_for_pm):
                pm.apply(config)
                logger.info("Applied patch '%s' → MAS config", pm.name)
    session = None
    try:
        from mas.runtime.run_session import RunSession
        _runs_root = Path(runs_dir).expanduser() if runs_dir else None
        session = RunSession.create(
            mas_id=mas_id,
            runs_root=_runs_root,
            manifest={
                "prompt":       prompt,
                "flavour":      flavour_obj.name if flavour_obj else None,
                "mas_yaml":     str(manifest_path),
                "verbosity":    verbose,
                "session_id":   session_id,
                "interactive":  interactive,
            },
        )
        os.environ.update(session.as_env())
        # Propagate session_id so plugins (FileSessionStore) can resume
        if session_id:
            os.environ["MAS_SESSION_ID"] = session_id
        logger.info("run folder: %s", session.path)
    except Exception as exc:
        logger.warning(f"RunSession creation failed (continuing without it): {exc}")

    # --- Optional log tee ----------------------------------------------------
    @contextlib.contextmanager
    def _maybe_tee_log():
        if session is None or verbose == 0:
            yield
            return
        log_file = session.log_path.open("w", encoding="utf-8")
        orig_out, orig_err = sys.stdout, sys.stderr

        class _Tee:
            def __init__(self, real, f):
                self._real, self._f = real, f
            def write(self, s):
                self._real.write(s); self._f.write(s)
            def flush(self):
                self._real.flush(); self._f.flush()
            def __getattr__(self, n):
                return getattr(self._real, n)

        sys.stdout = _Tee(orig_out, log_file)
        sys.stderr = _Tee(orig_err, log_file)
        try:
            yield
        finally:
            sys.stdout, sys.stderr = orig_out, orig_err
            log_file.close()

    if no_log:
        os.environ["MAS_NO_LOG"] = "1"

    # --- Run -----------------------------------------------------------------
    import time as _time
    t0 = _time.time()
    runtime = None
    status = "error"

    with _maybe_tee_log():
        try:
            from mas.runtime.runtime import MasRuntime
            runtime = MasRuntime(config, str(base_path), flavour=flavour_obj)

            if interactive:
                # Multi-turn interactive loop
                turn = 0
                current_prompt = prompt
                while True:
                    if current_prompt is None and turn == 0:
                        try:
                            current_prompt = input("You: ")
                        except (EOFError, KeyboardInterrupt):
                            break
                    if not current_prompt:
                        break

                    result = runtime.run(prompt=current_prompt)
                    content = result.get("content", str(result))
                    logger.info("\n🤖 %s\n", content)
                    turn += 1

                    # Prompt for next turn
                    try:
                        current_prompt = input("You: ")
                    except (EOFError, KeyboardInterrupt):
                        logger.info("\nSession ended by user.")
                        break
                    if current_prompt.strip().lower() in ("/quit", "/exit", "/q"):
                        logger.info("Session ended.")
                        break
                status = "success"
            else:
                # Single-turn execution (original behavior)
                result = runtime.run(prompt=prompt)
                content = result.get("content", str(result))
                logger.info("\n── RESULT ──\n%s\n", content)
                status = "success"
        except Exception as e:
            logger.exception("MAS execution failed: %s", e)
            if session:
                session.update_manifest({
                    "status": status,
                    "error": str(e),
                    "duration_secs": round(_time.time() - t0, 2),
                })
            return 1

    # --- Post-run ------------------------------------------------------------
    live_eval = getattr(runtime, "_live_eval", None)
    metrics = live_eval.get_metrics() if live_eval else {}

    if metrics:
        logger.info("── EVAL METRICS ──")
        for name, mv in metrics.items():
            detail = f"  # {mv.detail}" if getattr(mv, "detail", "") else ""
            logger.info("  %s: %.3f%s", name, mv.value, detail)

    if session:
        update: dict = {
            "status": status,
            "duration_secs": round(_time.time() - t0, 2),
        }
        if metrics:
            update["metrics"] = {
                k: {"value": v.value, "detail": getattr(v, "detail", "")}
                for k, v in metrics.items()
            }
        session.update_manifest(update)
        if not no_log:
            logger.info("traces: %s", session.telemetry_path)

    return 0


# ---------------------------------------------------------------------------
# Specialised runners for non-MAS input formats
# ---------------------------------------------------------------------------

def _run_openclaw_workspace(
    workspace_dir: Path,
    prompt: str | None,
    flavour: str | None,
    env: str | None,
    env_required: bool,
    no_log: bool,
    verbose: int,
    runs_dir: "str | Path | None",
    patches: "list[str] | None",
) -> int:
    """Run a single-agent MAS synthesised from an OpenClaw workspace.

    Uses the ``autonomous/openclaw`` flavour (unless overridden) and routes
    through ``MasRuntime`` for full observability parity.
    """
    auto_load_env(workspace_dir / "mas.yaml", env, env_required=env_required)

    try:
        config, base_path = synthesize_mas_from_openclaw(workspace_dir)
    except (FileNotFoundError, ValueError) as exc:
        logger.error("OpenClaw workspace load failed: %s", exc)
        return 1

    # Flavour: default to autonomous/openclaw, allow override
    effective_flavour = flavour or "autonomous/openclaw"
    flavour_obj = load_flavour_manifest(effective_flavour, base_path / "mas.yaml")

    if flavour_obj is None:
        # autonomous/openclaw is a built-in registry flavour, not a file.
        # The MasRuntime will use per-agent config when flavour_obj is None.
        # Mark config so the runtime knows what flavour to apply.
        for a in config.get("agents", []):
            a["_flavour_hint"] = effective_flavour
        logger.info("Flavour: %s (built-in registry)", effective_flavour)

    agent_id = config["_openclaw_agent_id"]

    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip() or None

    session = None
    try:
        from mas.runtime.run_session import RunSession
        _runs_root = Path(runs_dir).expanduser() if runs_dir else None
        session = RunSession.create(
            mas_id=agent_id,
            runs_root=_runs_root,
            manifest={
                "prompt":       prompt,
                "source":       "openclaw_workspace",
                "workspace":    str(workspace_dir),
                "flavour":      effective_flavour,
                "verbosity":    verbose,
            },
        )
        os.environ.update(session.as_env())
        logger.info("run folder: %s", session.path)
    except Exception as exc:
        logger.warning("RunSession creation failed (continuing without it): %s", exc)

    if no_log:
        os.environ["MAS_NO_LOG"] = "1"

    import time as _time
    t0 = _time.time()
    runtime = None
    status = "error"

    try:
        from mas.runtime.runtime import MasRuntime
        runtime = MasRuntime(config, str(base_path), flavour=flavour_obj)
        result = runtime.run(prompt=prompt)
        content = result.get("content", str(result))
        logger.info("\n── RESULT ──\n%s\n", content)
        status = "success"
    except Exception as e:
        logger.exception("OpenClaw workspace execution failed: %s", e)
        if session:
            session.update_manifest({
                "status": status,
                "error": str(e),
                "duration_secs": round(_time.time() - t0, 2),
            })
        return 1

    if session:
        session.update_manifest({
            "status": status,
            "duration_secs": round(_time.time() - t0, 2),
        })

    return 0


def _run_single_agent(
    agent_path: Path,
    prompt: str | None,
    flavour: str | None,
    env: str | None,
    env_required: bool,
    no_log: bool,
    verbose: int,
    runs_dir: "str | Path | None",
) -> int:
    """Run a single agent from a YAML/Markdown manifest via AgentBuilder.

    This bypasses MasRuntime and drives the agent directly through the
    builder pipeline, which is the natural entry point for single-agent
    manifests (``AGENT.md``, ``agent.yaml``, or an agent directory).
    """
    auto_load_env(agent_path, env, env_required=env_required)

    try:
        from mas.runtime.assembly.builder import AgentBuilder
        builder = AgentBuilder.from_manifest(
            str(agent_path),
            flavour=flavour,
        )
    except Exception as exc:
        logger.error("Agent manifest load failed: %s", exc)
        return 1

    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip() or None

    if no_log:
        os.environ["MAS_NO_LOG"] = "1"

    import time as _time
    t0 = _time.time()

    try:
        agent = builder.build()
        result = agent.run(prompt=prompt or "")
        content = result.get("content", str(result)) if isinstance(result, dict) else str(result)
        logger.info("\n── RESULT ──\n%s\n", content)
    except Exception as e:
        logger.exception("Agent execution failed: %s", e)
        return 1

    logger.info("Completed in %.1fs", _time.time() - t0)
    return 0

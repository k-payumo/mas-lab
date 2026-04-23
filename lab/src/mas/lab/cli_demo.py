"""Demo command for mas-lab.

Launches the interactive UI for a named use case:
    mas-lab demo sre-triage
    mas-lab demo sre-triage --scenario baseline --port 8088
    mas-lab demo path/to/custom-example/configs

Use-case discovery is driven by ``example_paths`` declared in
``mas-workspace.yaml`` (nearest ancestor) or ``~/.mas-lab/config.yaml``
(personal global override).  No directory names are hard-coded.

Example workspace config::

    # mas-workspace.yaml
    mas.lab:
      example_paths:
        - cognitive-mas/examples   # relative to this file
        - examples                   # another search root
        - ~/my-external-labs       # absolute path with ~ expansion

Global user config follows the same format at ``~/.mas-lab/config.yaml``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from mas.runtime.workspace_config import WorkspaceConfig


# ---------------------------------------------------------------------------
# Global config location
# ---------------------------------------------------------------------------

_GLOBAL_CONFIG = Path.home() / ".mas-lab" / "config.yaml"


# ---------------------------------------------------------------------------
# Path resolution helpers
# ---------------------------------------------------------------------------

def _load_search_paths(ws: Optional["WorkspaceConfig"]) -> list[Path]:
    """Return ordered list of directories to search for named use cases.

    Resolution order (highest priority first):

    1. ``mas.lab.example_paths`` in the nearest ``mas-workspace.yaml``
    2. ``mas.lab.example_paths`` in ``~/.mas-lab/config.yaml``
    3. Built-in default: ``examples/`` relative to CWD (when it exists)

    Each entry may be an absolute path or a path relative to the config
    file's directory; ``~`` is expanded.  Non-existent directories are
    silently skipped.
    """
    paths: list[Path] = []

    def _expand(raw_list, base_dir: Optional[Path]) -> list[Path]:
        result: list[Path] = []
        for raw in raw_list or []:
            p = Path(str(raw)).expanduser()
            if not p.is_absolute() and base_dir:
                p = base_dir / p
            p = p.resolve()
            if p.is_dir() and p not in result:
                result.append(p)
        return result

    # 1. Workspace config (nearest mas-workspace.yaml)
    if ws and getattr(ws, "found", False):
        raw = ws.get("mas_lab", "example_paths") or []
        if isinstance(raw, str):
            raw = [raw]
        paths.extend(_expand(raw, ws._path))  # type: ignore[attr-defined]

    # 2. Global user config (~/.mas-lab/config.yaml)
    if _GLOBAL_CONFIG.exists():
        try:
            import yaml  # type: ignore[import-untyped]
            data = yaml.safe_load(_GLOBAL_CONFIG.read_text(encoding="utf-8")) or {}
            raw = (data.get("mas_lab") or {}).get("example_paths") or []
            if isinstance(raw, str):
                raw = [raw]
            paths.extend(_expand(raw, _GLOBAL_CONFIG.parent))
        except Exception:
            pass

    # 3. Built-in fallback: examples/ relative to CWD
    default = (Path.cwd() / "examples").resolve()
    if default.is_dir() and default not in paths:
        paths.append(default)

    return paths


def _resolve_use_case(name_or_path: str, search_paths: list[Path]) -> Optional[Path]:
    """Resolve *name_or_path* to an absolute scenarios directory.

    Resolution order:

    1. If it's an existing directory path → return it directly, preferring
       ``overlays/`` over ``configs/`` when present.
    2. For each directory in *search_paths* try, in order:

       * ``<dir>/<name>.lab/``  ← preferred (``.lab`` extension)
       * ``<dir>/<name>/``

       Within each candidate folder, prefer ``overlays/`` over ``configs/``
       over the folder itself.

    Returns the path to the scenarios directory, or ``None`` if not found.
    """
    # 1. Direct path (absolute or relative to CWD)
    candidate = Path(name_or_path).expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if candidate.is_dir():
        for subdir in ("overlays", "configs"):
            if (candidate / subdir).is_dir():
                return (candidate / subdir).resolve()
        return candidate.resolve()

    # 2. Named use case — walk search paths, .lab preferred
    for search_dir in search_paths:
        for folder_name in (f"{name_or_path}.lab", name_or_path):
            folder = search_dir / folder_name
            if not folder.is_dir():
                continue
            for subdir in ("overlays", "configs"):
                if (folder / subdir).is_dir():
                    return (folder / subdir).resolve()
            return folder.resolve()

    return None


def _list_available_use_cases(search_paths: list[Path]) -> list[str]:
    """Return deduplicated sorted list of use-case names across *search_paths*.

    Folders whose name ends in ``.lab`` are listed without the suffix.
    Only directories that contain an ``overlays/`` or ``configs/``
    subdirectory are included.  The first occurrence of a name wins
    (earlier search paths have higher priority).
    """
    seen: set[str] = set()
    result: list[str] = []

    for search_dir in search_paths:
        try:
            entries = sorted(search_dir.iterdir())
        except PermissionError:
            continue
        for d in entries:
            if not d.is_dir():
                continue
            name = d.name
            display = name[:-4] if name.endswith(".lab") else name
            if display in seen:
                continue
            if (d / "configs").is_dir() or (d / "overlays").is_dir():
                seen.add(display)
                result.append(display)

    return result


def _find_lab_yaml(
    use_case_name: str,
    configs_dir: Path,
    search_paths: list[Path],
) -> Optional[Path]:
    """Find a ``lab-config.yaml`` / ``lab.yaml`` companion file.

    Search order:

    1. ``<search_dir>/<name>.lab/``  for each directory in *search_paths*
       (then ``<search_dir>/<name>/`` as fallback)
    2. ``<configs_dir>/../``  (sibling of the resolved configs/overlays dir)

    Both ``lab-config.yaml`` and ``lab.yaml`` are accepted; first found wins.
    """
    LAB_FILENAMES = ("lab-config.yaml", "lab.yaml")

    # 1. Search paths (.lab directories preferred over plain directories)
    for search_dir in search_paths:
        for folder_name in (f"{use_case_name}.lab", use_case_name):
            lab_dir = search_dir / folder_name
            for fname in LAB_FILENAMES:
                candidate = lab_dir / fname
                if candidate.exists():
                    return candidate.resolve()

    # 2. Fallback: sibling of the configs/overlays directory
    for fname in LAB_FILENAMES:
        candidate = configs_dir.parent / fname
        if candidate.exists():
            return candidate.resolve()

    return None


# ---------------------------------------------------------------------------
# Command entry point
# ---------------------------------------------------------------------------

def demo_command(args) -> int:
    """Handle ``mas-lab demo [use_case] [--scenario ...] [--port ...]``.

    Sets the required environment variables then delegates to the controller
    server which hosts both the UI and the MAS execution backend.
    """
    # Workspace config may be injected by the Click context (args.workspace)
    # to avoid double-loading; otherwise discover from CWD.
    ws = getattr(args, "workspace", None)
    if ws is None:
        try:
            from mas.runtime.workspace_config import WorkspaceConfig
            ws = WorkspaceConfig.load()
        except ImportError:
            ws = None

    search_paths = _load_search_paths(ws)

    # Resolve configs directory -------------------------------------------
    if args.use_case:
        configs_dir = _resolve_use_case(args.use_case, search_paths)
        if configs_dir is None:
            available = _list_available_use_cases(search_paths)
            print(f"❌ Use case not found: '{args.use_case}'")
            if search_paths:
                print(f"\n  Searched: {', '.join(str(p) for p in search_paths)}")
            if available:
                print("\nAvailable use cases:")
                for uc in available:
                    print(f"  mas-lab demo {uc}")
            else:
                print("\nUsage:")
                print("  mas-lab demo <name>           # named use case")
                print("  mas-lab demo path/to/configs  # direct configs directory")
                print()
                print("Add example_paths to mas-workspace.yaml to register search roots:")
                print("  mas.lab:")
                print("    example_paths:")
                print("      - my-examples/")
            return 1
    else:
        # Default: show available use cases
        available = _list_available_use_cases(search_paths)
        if available:
            print("Usage: mas-lab demo <use_case> [--scenario SCENARIO] [--port PORT]")
            print()
            print("Available use cases:")
            for uc in available:
                print(f"  mas-lab demo {uc}")
        else:
            print("Usage: mas-lab demo <use_case>")
            print("  Provide either a use-case name or a path to a configs directory.")
            print()
            if search_paths:
                print(f"  Searched: {', '.join(str(p) for p in search_paths)}")
            print("  Configure search roots in mas-workspace.yaml:")
            print("    mas.lab:")
            print("      example_paths:")
            print("        - my-examples/")
        return 1

    # List available scenarios in that configs directory
    from mas.lab.lab.config import discover_scenario_stems
    scenarios = discover_scenario_stems(configs_dir)
    scenario = args.scenario or (scenarios[0] if scenarios else "baseline")

    # Detect companion lab.yaml -------------------------------------------
    use_case_name = args.use_case or configs_dir.parent.name
    lab_yaml = _find_lab_yaml(use_case_name, configs_dir, search_paths)
    lab_cfg = None

    if lab_yaml:
        # Load the LabConfig to override scenarios / default scenario / port.
        try:
            from mas.lab.lab.config import LabConfig
            lab_cfg = LabConfig.from_yaml(lab_yaml)
            # Let the lab.yaml drive the configs dir (it may differ from the
            # CLI-resolved path, e.g. when launched with just the use-case name).
            if lab_cfg.mas:
                configs_dir = lab_cfg.mas.configs_dir
            ids = lab_cfg.scenario_ids()
            if ids:
                scenarios = ids
            if not args.scenario and lab_cfg.mas:
                scenario = lab_cfg.mas.base_scenario
            default_port = lab_cfg.ui.port if lab_cfg.ui.port is not None else args.port
        except Exception as exc:
            print(f"⚠️  Warning: could not load lab.yaml ({exc}), using defaults")
            lab_yaml = None
            lab_cfg = None
            default_port = args.port
        else:
            os.environ["MAS_LAB_CONFIG"] = str(lab_yaml)
    else:
        default_port = args.port

    # Set environment variables for the controller server -------------------
    os.environ["MAS_CONFIG_DIR"] = str(configs_dir)
    os.environ["MAS_SCENARIO"] = scenario
    os.environ["UI_PORT"] = str(args.port if args.port != 8088 else default_port)

    # Use output directory: prefer from LabConfig, then sibling of configs dir.
    use_case_dir = configs_dir.parent
    output_dir = lab_cfg.output_dir if lab_cfg is not None else (use_case_dir / "output")
    output_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("UI_FEED_PATH", str(output_dir))
    os.environ.setdefault("UI_RUN_ID_FILE", str(output_dir / "current_run_id.txt"))

    # Print banner ----------------------------------------------------------
    use_case_label = args.use_case or configs_dir.parent.name
    print()
    print("=" * 60)
    print(f"  MAS Lab Demo — {use_case_label}")
    print("=" * 60)
    print(f"  Config dir : {configs_dir}")
    print(f"  Scenario   : {scenario}")
    if len(scenarios) > 1:
        print(f"  Scenarios  : {', '.join(scenarios)}")
    if lab_yaml:
        print(f"  Lab config : {lab_yaml}")
    print(f"  UI         : http://localhost:{os.environ['UI_PORT']}")
    print()
    print("  Press Ctrl+C to stop")
    print()

    # Launch chat server on a companion port --------------------------------
    chat_port = port + 1
    chat_httpd = None
    try:
        from mas.runtime.plugins.chat_server import start_chat_server
        chat_httpd, _chat_thread, _chat_server = start_chat_server(
            port=chat_port,
            default_rooms=["general", "agents", "debug"],
        )
        print(f"  Chat UI    : http://localhost:{chat_port}/chat")
    except (ImportError, OSError) as exc:
        print(f"  ⚠️  Chat server not available ({exc})")

    # Launch unified server (benchmark + demo/controller adapters on one port) --
    from mas.lab.studio.server import BenchmarkUIServer, ControllerAdapter

    port = int(os.environ["UI_PORT"])
    try:
        ctrl_adapter = ControllerAdapter(
            lab_config_path=lab_yaml,
            use_case=args.use_case,
            output_dir=output_dir,
            start_ws=True,
        )
    except Exception as exc:
        print(f"⚠️  Warning: controller adapter init failed ({exc}), running without demo features")
        ctrl_adapter = None

    server = BenchmarkUIServer(port=port, controller_adapter=ctrl_adapter)
    try:
        server.serve(open_browser=True)
    except KeyboardInterrupt:
        print("\n✓ Demo stopped")
    return 0

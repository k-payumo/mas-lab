"""Config management commands for mas-ctl.

Provides the ``flavour``, ``infra``, and ``secrets`` top-level subcommands::

    mas-ctl flavour list
    mas-ctl flavour show [NAME]
    mas-ctl flavour set <NAME>

    mas-ctl infra list
    mas-ctl infra show [NAME_OR_PATH]

    mas-ctl secrets list
    mas-ctl secrets check
    mas-ctl secrets set KEY VALUE
    mas-ctl secrets unset KEY

Discovery rules
---------------
Flavours are resolved in the same order as ``run-mas --flavour``:
  1. ``{manifest_dir}/flavours/<name>.yaml``   (project-specific, highest priority)
  2. ``{workspace_root}/flavours/<name>.yaml`` (workspace-level shared flavours)
  3. ``mas.library.standard/flavours/<name>.yaml``       (mas-library-standard package generic defaults)

Infra files are located by following the ``infra_refs`` declared in the
resolved flavour.  An explicit path can be given on the CLI.

Secrets are derived by scanning the resolved flavour (and its referenced infra
files) for every ``api_key_env`` field.  The ``.env`` file used for ``set`` /
``unset`` is discovered the same way as ``run-mas``: workspace config
``mas_ctl.env`` → ``{workspace_dir}/.env`` → ``{cwd}/.env``.
"""
from __future__ import annotations

import importlib.resources
import os
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _load_yaml(path: Path) -> dict:
    import yaml
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _dump_yaml(data: dict) -> str:
    import yaml
    return yaml.dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)


def _ws() -> Any:
    """Return a WorkspaceConfig (never None)."""
    try:
        from mas.runtime.workspace_config import WorkspaceConfig
        return WorkspaceConfig.load()
    except ImportError:
        from dataclasses import dataclass

        @dataclass
        class _Empty:
            found = False
            def get(self, *a, **kw): return None
            def resolve_path(self, *a, **kw): return None

        return _Empty()


def _workspace_dir() -> Path | None:
    """Return the directory containing mas-workspace.yaml, or None."""
    ws = _ws()
    if ws.found:
        # WorkspaceConfig stores _path as its config directory
        return ws._path  # type: ignore[attr-defined]
    return None


def _resolve_flavour(name_or_path: str | None = None) -> tuple[Path | None, dict]:
    """Return (path, data) for the resolved flavour YAML, or (None, {}) if not found."""
    ws = _ws()
    name = name_or_path or ws.get("mas_ctl", "flavour") or "local"

    # Explicit path
    if name_or_path:
        p = Path(name_or_path)
        if p.exists():
            return p, _load_yaml(p)

    wdir = _workspace_dir()

    # Project-specific flavour next to mas.yaml
    if wdir:
        candidate = wdir / "flavours" / f"{name}.yaml"
        if candidate.exists():
            return candidate, _load_yaml(candidate)

    # Walk up to find a workspace-root flavours/ directory
    if wdir:
        current = wdir.parent
        for _ in range(6):
            candidate = current / "flavours" / f"{name}.yaml"
            if candidate.exists():
                return candidate, _load_yaml(candidate)
            if (current / ".git").exists() or current.parent == current:
                break
            current = current.parent

    # mas-library-standard package (canonical generic flavours — no infra_refs)
    # Normalise slash-separated names to hyphens (autonomous/openclaw → autonomous-openclaw)
    flat_name = name.replace("/", "-")
    try:
        resource = importlib.resources.files("mas.library.standard").joinpath("flavours", f"{flat_name}.yaml")
        import contextlib
        with contextlib.ExitStack() as stack:
            path = stack.enter_context(importlib.resources.as_file(resource))
            if path.exists():
                return path, _load_yaml(path)
    except Exception:
        pass

    return None, {}


def _collect_flavour_dirs() -> list[tuple[str, Path]]:
    """Collect (source_label, directory) pairs that may contain flavour YAMLs."""
    dirs: list[tuple[str, Path]] = []

    wdir = _workspace_dir()
    if wdir:
        p = wdir / "flavours"
        if p.is_dir():
            dirs.append(("project", p))

    # Walk up to workspace root looking for a shared flavours/ dir
    if wdir:
        current = wdir.parent
        for _ in range(6):
            p = current / "flavours"
            if p.is_dir() and ("project", p) not in dirs:
                dirs.append(("workspace", p))
                break
            if (current / ".git").exists() or current.parent == current:
                break
            current = current.parent

    # mas-library-standard package (canonical generic defaults)
    try:
        resource = importlib.resources.files("mas.library.standard").joinpath("flavours")
        import contextlib
        with contextlib.ExitStack() as stack:
            path = stack.enter_context(importlib.resources.as_file(resource))
            if path.is_dir():
                dirs.append(("mas-library-standard", path))
    except Exception:
        pass

    return dirs


def _collect_infra_files(flavour_data: dict, flavour_path: Path | None = None) -> list[Path]:
    """Return all infra YAML paths referenced by a flavour's infra_refs.

    Supports both relative paths (legacy) and library references such as
    ``team:base`` resolved via ``manifest_libraries`` in ``mas-workspace.yaml``.
    """
    refs = flavour_data.get("spec", {}).get("infra_refs", [])
    base = flavour_path.parent if flavour_path else (_workspace_dir() or Path.cwd())
    paths: list[Path] = []
    for ref in refs:
        try:
            p = _resolve_manifest_lib_ref(ref, flavour_path or base)
        except Exception:
            # Fallback to simple relative resolution so CLI never crashes
            p = Path(ref) if Path(ref).is_absolute() else (base / ref).resolve()
        if p.exists():
            paths.append(p)
    return paths


def _resolve_manifest_lib_ref(ref: str, flavour_path: Path) -> Path:
    """Resolve an infra_ref (relative path or ``lib:sub/path``) to an absolute path.

    Resolution order:
    1. ``manifest_libraries`` in ``mas-workspace.yaml`` (workspace override).
    2. Package-bundled ``libs/`` inside ``mas.ctl`` (auto-registered).
    3. Legacy relative path join from the flavour file's directory.
    """
    if ":" in ref and "://" not in ref and not Path(ref).is_absolute():
        lib_name, _, sub_path = ref.partition(":")
        if not sub_path.endswith(".yaml"):
            sub_path = sub_path + ".yaml"

        # 1. manifest_libraries in workspace config.
        try:
            from mas.runtime.workspace_config import WorkspaceConfig  # noqa: PLC0415
            ws_start = flavour_path.parent if flavour_path.is_file() else flavour_path
            ws = WorkspaceConfig.load(start=ws_start)
        except ImportError:
            ws = _ws()
        lib_roots: dict = getattr(ws, "_data", {}).get("manifest_libraries", {})
        ws_path = getattr(ws, "_path", None)
        if lib_name in lib_roots and ws_path is not None:
            return (ws_path / lib_roots[lib_name] / sub_path).resolve()

        # 2. Package-bundled libs/ (mas.ctl ships infra libs/, etc.)
        import contextlib, importlib.resources  # noqa: E401
        with contextlib.suppress(Exception):
            resource = importlib.resources.files("mas.ctl") / "libs" / lib_name / sub_path
            with importlib.resources.as_file(resource) as p:
                if p.exists():
                    return Path(p)

    base_dir = flavour_path.parent if flavour_path.is_file() else flavour_path
    p = Path(ref)
    return p if p.is_absolute() else (base_dir / ref).resolve()


def _collect_api_key_env_refs(data: dict, visited: set[str] | None = None) -> list[str]:
    """Recursively collect all ``api_key_env`` values in a YAML dict tree."""
    if visited is None:
        visited = set()
    keys: list[str] = []
    if not isinstance(data, dict):
        return keys
    for k, v in data.items():
        if k == "api_key_env" and isinstance(v, str):
            if v not in visited:
                visited.add(v)
                keys.append(v)
        elif isinstance(v, dict):
            keys.extend(_collect_api_key_env_refs(v, visited))
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    keys.extend(_collect_api_key_env_refs(item, visited))
    return keys


def _collect_all_secret_keys(flavour_name_or_path: str | None = None) -> list[str]:
    """Return deduplicated list of api_key_env names from flavour + all infra refs."""
    fpath, flavour_data = _resolve_flavour(flavour_name_or_path)
    all_data = [flavour_data]
    for infra_path in _collect_infra_files(flavour_data, fpath):
        try:
            infra_data = _load_yaml(infra_path)
            all_data.append(infra_data)
            # Recurse into includes
            for inc in infra_data.get("spec", {}).get("includes", []):
                inc_path = (infra_path.parent / inc).resolve()
                if inc_path.exists():
                    all_data.append(_load_yaml(inc_path))
        except Exception:
            pass

    seen: set[str] = set()
    result: list[str] = []
    for d in all_data:
        for k in _collect_api_key_env_refs(d, seen):
            result.append(k)
    return result


def _env_file_path(explicit: str | None = None) -> Path:
    """Resolve the .env file path: explicit → workspace config → workspace dir → cwd."""
    if explicit:
        return Path(explicit)
    ws = _ws()
    ws_env = ws.resolve_path("mas_ctl", "env")
    if ws_env:
        return ws_env
    wdir = _workspace_dir()
    if wdir:
        return wdir / ".env"
    return Path(".env")


def _read_env_file(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8").splitlines()


def _write_env_file(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


# ---------------------------------------------------------------------------
# flavour subcommands
# ---------------------------------------------------------------------------

def cmd_flavour_list() -> int:
    dirs = _collect_flavour_dirs()
    if not dirs:
        print("No flavour directories found.")
        return 0

    current = _ws().get("mas_ctl", "flavour") or "local"
    seen: set[str] = set()
    rows: list[tuple[str, str, str, str]] = []

    for source, directory in dirs:
        for yaml_file in sorted(directory.glob("*.yaml")):
            name = yaml_file.stem
            if name in seen:
                continue
            seen.add(name)
            try:
                data = _load_yaml(yaml_file)
                desc = data.get("metadata", {}).get("description", "").strip().split("\n")[0][:60]
            except Exception:
                desc = ""
            active = "* " if name == current else "  "
            rows.append((active, name, source, desc))

    if not rows:
        print("No flavour files found.")
        return 0

    name_w = max(len(r[1]) for r in rows)
    src_w = max(len(r[2]) for r in rows)
    print(f"\n  {'NAME':<{name_w}}  {'SOURCE':<{src_w}}  DESCRIPTION")
    print(f"  {'-'*name_w}  {'-'*src_w}  {'-'*40}")
    for active, name, source, desc in rows:
        print(f"{active} {name:<{name_w}}  {source:<{src_w}}  {desc}")
    print(f"\n  (* = active default from mas-workspace.yaml)\n")
    return 0


def cmd_flavour_show(name: str | None = None) -> int:
    path, data = _resolve_flavour(name)
    if path is None:
        n = name or _ws().get("mas_ctl", "flavour") or "local"
        print(f"❌  Flavour '{n}' not found.", file=sys.stderr)
        return 1
    print(f"# {path}\n")
    print(_dump_yaml(data))
    return 0


def cmd_flavour_set(name: str) -> int:
    # Validate the name resolves to something
    path, _ = _resolve_flavour(name)
    if path is None:
        print(f"⚠️  Warning: no flavour file found for '{name}' — setting anyway.", file=sys.stderr)

    ws_path = _find_workspace_yaml()
    if ws_path is None:
        print(
            "❌  No mas-workspace.yaml found.  Run this command from a project directory "
            "that contains a mas-workspace.yaml file.",
            file=sys.stderr,
        )
        return 1

    _update_workspace_key(ws_path, ["mas_ctl", "flavour"], name)
    _update_workspace_key(ws_path, ["mas_lab", "flavour"], name)
    print(f"✓  Default flavour set to '{name}' in {ws_path}")
    return 0


# ---------------------------------------------------------------------------
# infra subcommands
# ---------------------------------------------------------------------------

def _find_infra_dir() -> Path | None:
    """Return the directory of the first infra bundle referenced by the workspace flavour."""
    fpath, flavour_data = _resolve_flavour()
    paths = _collect_infra_files(flavour_data, fpath)
    if paths:
        return paths[0].parent
    return None


def cmd_infra_list() -> int:
    # Search: infra dir from flavour refs, plus workspace infra key
    candidates: list[Path] = []

    ws = _ws()
    ws_infra = ws.resolve_path("mas_ctl", "infra")
    if ws_infra and ws_infra.parent.is_dir():
        candidates.append(ws_infra.parent)

    infra_dir = _find_infra_dir()
    if infra_dir and infra_dir not in candidates:
        candidates.append(infra_dir)

    if not candidates:
        print("No infra directories found (check mas-workspace.yaml infra: key or flavour infra_refs).")
        return 0

    rows: list[tuple[str, str, str]] = []
    seen: set[Path] = set()
    for directory in candidates:
        for yaml_file in sorted(directory.glob("*.yaml")):
            if yaml_file in seen:
                continue
            seen.add(yaml_file)
            try:
                data = _load_yaml(yaml_file)
                kind = data.get("kind", "")
                desc = data.get("metadata", {}).get("description", "").strip().split("\n")[0][:60]
            except Exception:
                kind, desc = "", ""
            rows.append((yaml_file.name, kind, desc))

    if not rows:
        print("No infra YAML files found.")
        return 0

    name_w = max(len(r[0]) for r in rows)
    kind_w = max(len(r[1]) for r in rows)
    print(f"\n  {'FILE':<{name_w}}  {'KIND':<{kind_w}}  DESCRIPTION")
    print(f"  {'-'*name_w}  {'-'*kind_w}  {'-'*40}")
    for fname, kind, desc in rows:
        print(f"  {fname:<{name_w}}  {kind:<{kind_w}}  {desc}")
    print()
    return 0


def cmd_infra_show(name: str | None = None) -> int:
    # Try explicit path first
    if name:
        p = Path(name)
        if p.exists():
            _print_infra_file(p)
            return 0

    # Try resolving by name in infra dir
    infra_dir = _find_infra_dir()
    ws = _ws()
    ws_infra_dir = None
    e = ws.resolve_path("mas_ctl", "infra")
    if e:
        ws_infra_dir = e.parent

    for directory in filter(None, [infra_dir, ws_infra_dir]):
        if name:
            candidates = [directory / name, directory / f"{name}.yaml"]
        else:
            candidates = sorted(directory.glob("*.yaml"))  # type: ignore[assignment]
        for candidate in candidates:
            if Path(candidate).exists():
                _print_infra_file(Path(candidate))
                return 0

    print(f"❌  Infra file '{name}' not found.", file=sys.stderr)
    return 1


def _print_infra_file(path: Path) -> None:
    """Print a YAML infra file, also printing included sub-files."""
    data = _load_yaml(path)
    print(f"# {path}\n")
    print(_dump_yaml(data))
    includes = data.get("spec", {}).get("includes", [])
    for inc in includes:
        inc_path = (path.parent / inc).resolve()
        if inc_path.exists():
            print(f"\n# └── included: {inc_path}\n")
            print(_dump_yaml(_load_yaml(inc_path)))


# ---------------------------------------------------------------------------
# patch subcommands
# ---------------------------------------------------------------------------

def _collect_patch_dirs() -> list[tuple[str, Path]]:
    """Return labelled (source, directory) pairs for patch discovery.

    Search order (highest priority last — mirrored in display):
    1. Workspace-root ``patches/`` (walk up from manifest dir)
    2. Project-local ``patches/`` next to the manifest
    3. ``mas-library-standard`` bundled patches
    """
    ws = _ws()
    dirs: list[tuple[str, Path]] = []

    wdir = _workspace_dir()

    # 1. Project-local: patches/ next to the manifest path in workspace config
    if wdir:
        local_patches = wdir / "patches"
        if local_patches.is_dir():
            dirs.append(("project", local_patches))

    # 2. Walk up for a workspace-root patches/ dir
    if wdir:
        current = wdir.parent
        for _ in range(6):
            candidate = current / "patches"
            if candidate.is_dir() and candidate not in [d for _, d in dirs]:
                dirs.append(("workspace", candidate))
                break
            if (current / ".git").exists() or current.parent == current:
                break
            current = current.parent

    # 3. mas-library-standard bundled patches
    try:
        import contextlib, importlib.resources  # noqa: E401
        resource = importlib.resources.files("mas.library.standard").joinpath("patches")
        with contextlib.suppress(Exception):
            with importlib.resources.as_file(resource) as p:
                if p.is_dir():
                    dirs.append(("mas-library-standard", p))
    except Exception:
        pass

    return dirs


def _resolve_patch(name_or_path: str | None = None) -> tuple[Path | None, dict]:
    """Return (path, data) for the resolved patch YAML, or (None, {}) if not found."""
    if name_or_path is None:
        return None, {}

    # Explicit path
    p = Path(name_or_path)
    if p.exists():
        return p, _load_yaml(p)

    name = name_or_path
    for _, directory in _collect_patch_dirs():
        candidate = directory / f"{name}.yaml"
        if candidate.exists():
            return candidate, _load_yaml(candidate)

    return None, {}


def cmd_patch_list() -> int:
    dirs = _collect_patch_dirs()
    if not dirs:
        print("No patch directories found.")
        return 0

    ws_patches = _ws().get("mas_ctl", "patches") or []
    active_set: set[str] = set(ws_patches if isinstance(ws_patches, list) else [ws_patches])

    seen: set[str] = set()
    rows: list[tuple[str, str, str, str]] = []
    for source, directory in dirs:
        for yaml_file in sorted(directory.glob("*.yaml")):
            name = yaml_file.stem
            if name in seen:
                continue
            seen.add(name)
            try:
                data = _load_yaml(yaml_file)
                spec = data.get("spec") or {}
                target = (spec.get("target") or {})
                target_kind = target.get("kind") or "any"
                desc = (data.get("metadata") or {}).get("description", "").strip().split("\n")[0][:50]
            except Exception:
                target_kind, desc = "?", ""
            active = "* " if name in active_set else "  "
            rows.append((active, name, target_kind, source, desc))

    if not rows:
        print("No patch files found.")
        return 0

    name_w = max(len(r[1]) for r in rows)
    kind_w = max(len(r[2]) for r in rows)
    src_w  = max(len(r[3]) for r in rows)
    print(f"\n  {'NAME':<{name_w}}  {'TARGET':<{kind_w}}  {'SOURCE':<{src_w}}  DESCRIPTION")
    print(f"  {'-'*name_w}  {'-'*kind_w}  {'-'*src_w}  {'-'*40}")
    for active, name, kind, source, desc in rows:
        print(f"{active} {name:<{name_w}}  {kind:<{kind_w}}  {source:<{src_w}}  {desc}")
    print(f"\n  (* = active in mas-workspace.yaml patches list)\n")
    return 0


def cmd_patch_show(name: str | None = None) -> int:
    path, data = _resolve_patch(name)
    if path is None:
        print(f"❌  Patch '{name}' not found.", file=sys.stderr)
        return 1
    print(f"# {path}\n")
    print(_dump_yaml(data))
    return 0


# ---------------------------------------------------------------------------
# secrets subcommands
# ---------------------------------------------------------------------------

def cmd_secrets_list(flavour: str | None = None) -> int:
    keys = _collect_all_secret_keys(flavour)
    if not keys:
        print("No api_key_env references found in the resolved flavour / infra files.")
        return 0

    print(f"\n  {'KEY':<40}  STATUS")
    print(f"  {'-'*40}  {'-'*10}")
    for key in keys:
        val = os.environ.get(key)
        status = "set" if val else "UNSET"
        masked = f"{'*'*8}{val[-4:]}" if val else "-"
        print(f"  {key:<40}  {status:<10}  {masked}")
    print()
    return 0


def cmd_secrets_check(flavour: str | None = None) -> int:
    keys = _collect_all_secret_keys(flavour)
    missing = [k for k in keys if not os.environ.get(k)]
    if missing:
        print(f"❌  Missing required secrets ({len(missing)}/{len(keys)}):")
        for k in missing:
            print(f"     {k}")
        print(
            f"\n   Set them with:  mas-ctl secrets set KEY VALUE\n"
            f"   Or load a .env: mas-ctl run-mas --env /path/to/.env"
        )
        return 1
    if not keys:
        print("No api_key_env references found.")
    else:
        print(f"✓  All {len(keys)} required secret(s) are set.")
    return 0


def cmd_secrets_set(key: str, value: str, env: str | None = None) -> int:
    env_path = _env_file_path(env)

    lines = _read_env_file(env_path)
    # Replace if key exists, otherwise append
    prefix = f"{key}="
    new_line = f"{key}={value}"
    replaced = False
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            lines[i] = new_line
            replaced = True
            break
    if not replaced:
        lines.append(new_line)

    _write_env_file(env_path, lines)
    action = "updated" if replaced else "added"
    print(f"✓  {action} {key} in {env_path}")
    return 0


def cmd_secrets_unset(key: str, env: str | None = None) -> int:
    env_path = _env_file_path(env)

    lines = _read_env_file(env_path)
    prefix = f"{key}="
    new_lines = [l for l in lines if not l.startswith(prefix)]
    if len(new_lines) == len(lines):
        print(f"⚠️   Key '{key}' not found in {env_path}")
        return 0

    _write_env_file(env_path, new_lines)
    print(f"✓  Removed {key} from {env_path}")
    return 0


# ---------------------------------------------------------------------------
# Workspace YAML helpers
# ---------------------------------------------------------------------------

def _find_workspace_yaml() -> Path | None:
    """Return the path to mas-workspace.yaml, or None."""
    from pathlib import Path as _P
    current = _P.cwd().resolve()
    for directory in [current, *current.parents]:
        candidate = directory / "mas-workspace.yaml"
        if candidate.exists():
            return candidate
        if (directory / ".git").exists():
            break
    return None


def _update_workspace_key(ws_path: Path, key_path: list[str], value: Any) -> None:
    """Set a nested key in mas-workspace.yaml, preserving all other content."""
    import yaml
    data: dict = yaml.safe_load(ws_path.read_text(encoding="utf-8")) or {}
    node = data
    for k in key_path[:-1]:
        node = node.setdefault(k, {})
    node[key_path[-1]] = value
    ws_path.write_text(
        yaml.dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Parser registration
# ---------------------------------------------------------------------------

def register_subcommands(subparsers) -> None:
    """Register ``flavour``, ``infra``, and ``secrets`` onto *subparsers*."""

    # ── flavour ──────────────────────────────────────────────────────────────
    fla = subparsers.add_parser("flavour", help="Manage deployment flavours")
    fla_sub = fla.add_subparsers(dest="flavour_cmd")

    fla_sub.add_parser("list", help="List all available flavour files")

    fla_show = fla_sub.add_parser("show", help="Print the content of a flavour file")
    fla_show.add_argument(
        "name", nargs="?", default=None,
        help="Flavour name or path (default: current workspace default)",
    )

    fla_set = fla_sub.add_parser("set", help="Set the default flavour in mas-workspace.yaml")
    fla_set.add_argument("name", help="Flavour name (e.g. local, mock, openai)")

    # ── infra ─────────────────────────────────────────────────────────────────
    inf = subparsers.add_parser("infra", help="Inspect infrastructure bundle files")
    inf_sub = inf.add_subparsers(dest="infra_cmd")

    inf_sub.add_parser("list", help="List all infra YAML files in scope")

    inf_show = inf_sub.add_parser("show", help="Print an infra bundle and its includes")
    inf_show.add_argument(
        "name", nargs="?", default=None,
        help="Infra bundle file name or path (default: first infra_ref of current flavour)",
    )

    # ── secrets ──────────────────────────────────────────────────────────────
    sec = subparsers.add_parser("secrets", help="Manage secret environment variables for a project")
    sec_sub = sec.add_subparsers(dest="secrets_cmd")

    sec_list = sec_sub.add_parser("list", help="List all api_key_env keys and whether they are set")
    sec_list.add_argument(
        "--flavour", "-f", default=None,
        help="Flavour to inspect (default: workspace default)",
    )

    sec_check = sec_sub.add_parser(
        "check", help="Exit non-zero if any required secret is missing"
    )
    sec_check.add_argument(
        "--flavour", "-f", default=None,
        help="Flavour to inspect (default: workspace default)",
    )

    sec_set = sec_sub.add_parser("set", help="Write KEY=VALUE to the project .env file")
    sec_set.add_argument("key", help="Environment variable name (e.g. OPENAI_API_KEY)")
    sec_set.add_argument("value", help="Value to write")
    sec_set.add_argument(
        "--env", "-e", default=None, metavar="FILE",
        help="Path to .env file (default: resolved from mas-workspace.yaml)",
    )

    sec_unset = sec_sub.add_parser("unset", help="Remove a key from the project .env file")
    sec_unset.add_argument("key", help="Environment variable name to remove")
    sec_unset.add_argument(
        "--env", "-e", default=None, metavar="FILE",
        help="Path to .env file (default: resolved from mas-workspace.yaml)",
    )

    # ── patch ─────────────────────────────────────────────────────────────────
    pat = subparsers.add_parser("patch", help="Inspect available patches")
    pat_sub = pat.add_subparsers(dest="patch_cmd")

    pat_sub.add_parser("list", help="List all available patch files (project + mas-library-standard)")

    pat_show = pat_sub.add_parser("show", help="Print the content of a patch file")
    pat_show.add_argument(
        "name", nargs="?", default=None,
        help="Patch name or path",
    )


def dispatch(args) -> int | None:
    """Dispatch a parsed ``args`` object to the appropriate config command.

    Returns an integer exit code, or ``None`` when the command is not handled
    here (caller should fall through to its own dispatcher).
    """
    cmd = getattr(args, "command", None)

    if cmd == "flavour":
        sub = getattr(args, "flavour_cmd", None)
        if sub == "list":   return cmd_flavour_list()
        if sub == "show":   return cmd_flavour_show(name=getattr(args, "name", None))
        if sub == "set":    return cmd_flavour_set(name=args.name)
        # No subcommand — print help
        print("Usage: mas-ctl flavour {list|show|set}")
        return 0

    if cmd == "infra":
        sub = getattr(args, "infra_cmd", None)
        if sub == "list":   return cmd_infra_list()
        if sub == "show":   return cmd_infra_show(name=getattr(args, "name", None))
        print("Usage: mas-ctl infra {list|show}")
        return 0

    if cmd == "secrets":
        sub = getattr(args, "secrets_cmd", None)
        if sub == "list":   return cmd_secrets_list(flavour=getattr(args, "flavour", None))
        if sub == "check":  return cmd_secrets_check(flavour=getattr(args, "flavour", None))
        if sub == "set":    return cmd_secrets_set(key=args.key, value=args.value, env=getattr(args, "env", None))
        if sub == "unset":  return cmd_secrets_unset(key=args.key, env=getattr(args, "env", None))
        print("Usage: mas-ctl secrets {list|check|set|unset}")
        return 0

    if cmd == "patch":
        sub = getattr(args, "patch_cmd", None)
        if sub == "list":   return cmd_patch_list()
        if sub == "show":   return cmd_patch_show(name=getattr(args, "name", None))
        print("Usage: mas-ctl patch {list|show}")
        return 0

    return None  # not handled

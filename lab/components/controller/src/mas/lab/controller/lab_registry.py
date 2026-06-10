"""Unified lab registry — single point of contact for controller + UI discovery.

Extends the runtime object registry (``mas.registry``, plugin URN registry) with
lab-specific resources: libraries, experiments, pipelines, datasets, MAS apps,
and pipeline step types.
"""
from __future__ import annotations

import contextlib
import importlib.resources
import logging
import os
from importlib.metadata import entry_points as _entry_points
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)


def _library_description(path: Path) -> str:
    for candidate in (path / "lab.yaml", path / "mas.yaml", path / "README.md"):
        if candidate.exists():
            try:
                if candidate.suffix == ".yaml":
                    data = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
                    desc = (
                        data.get("description")
                        or data.get("metadata", {}).get("description")
                        or (data.get("lab") or {}).get("description")
                    )
                    if desc:
                        return str(desc).strip().splitlines()[0][:200]
                else:
                    return candidate.read_text(encoding="utf-8").splitlines()[0][:200]
            except Exception:
                pass
    return ""

from mas.runtime.agent_defaults import (
    CANONICAL_DEFAULT_DP,
    CANONICAL_DEFAULT_MODEL,
    agent_defaults as _agent_defaults,
    resolve_default_model,
)

_EXPERIMENT_GLOBS = (
    "experiments/*.yaml",
    "experiment.yaml",
    "experiment-*.yaml",
    "*/experiment.yaml",
    "*/experiment-*.yaml",
    "**/experiment.yaml",
    "**/experiment-*.yaml",
)

_PIPELINE_GLOBS = (
    "pipelines/*.yaml",
    "pipeline.yaml",
    "pipeline-*.yaml",
    "*/pipeline.yaml",
    "*/pipeline-figure.yaml",
    "**/pipeline.yaml",
    "**/pipeline-*.yaml",
    "**/pipeline-figure.yaml",
)

_OVERLAY_GLOBS = (
    "overlays/*.yaml",
    "*/overlays/*.yaml",
    "**/overlays/*.yaml",
)

_DATASET_SUFFIXES = {".yaml", ".yml", ".json"}

_MAS_MANIFEST_NAMES = ("mas.yaml", "mas-bench.yaml")

_REGISTRY: Optional["LabRegistry"] = None


class LabRegistry:
    """Lab-facing registry: runtime objects + workspace libraries + lab artifacts."""

    def __init__(self, workspace: Any = None) -> None:
        self._workspace = workspace
        self._libraries: Dict[str, Path] = {}
        self._library_sources: Dict[str, str] = {}
        self.refresh()

    def refresh(self) -> None:
        self._libraries, self._library_sources = self._discover_library_paths()
        self._log_discovery()

    # ── Runtime registry (delegation) ─────────────────────────────────────

    def runtime_objects(self, kind: str) -> Dict[str, Path]:
        """Objects from ``mas.<kind>s`` entry points (app, dataset, tool)."""
        try:
            from mas.registry import list_names, get

            return {name: get(kind, name) for name in list_names(kind)}
        except ImportError:
            return {}

    def runtime_plugin_registry(self):
        """Runtime URN plugin registry (design patterns, context managers, …)."""
        from mas.runtime.registry import get_registry

        return get_registry()

    def list_runtime_object_names(self) -> Dict[str, List[str]]:
        out: Dict[str, List[str]] = {}
        for kind in ("app", "dataset", "tool"):
            out[kind] = sorted(self.runtime_objects(kind))
        return out

    def list_design_patterns(self) -> List[Dict[str, str]]:
        """Design patterns from the runtime plugin registry."""
        reg = self.runtime_plugin_registry()
        patterns: List[Dict[str, str]] = []
        for urn in reg.list_categories():
            if urn != "dp":
                continue
            for entry in reg.get_by_category("dp"):
                patterns.append(
                    {
                        "id": entry.urn.split(".")[-1],
                        "urn": entry.urn,
                        "description": entry.description or "",
                    }
                )
        if not patterns:
            patterns = [{"id": CANONICAL_DEFAULT_DP, "urn": f"mas.dp.{CANONICAL_DEFAULT_DP}", "description": ""}]
        return patterns

    # ── Agent / infra defaults ────────────────────────────────────────────

    def default_model(self) -> str:
        """Workspace default model (logical default, not infra)."""
        return resolve_default_model(self._workspace)

    def agent_defaults(self) -> Dict[str, Any]:
        return _agent_defaults(self._workspace)

    # ── Libraries ───────────────────────────────────────────────────────

    def library_paths(self) -> Dict[str, Path]:
        return dict(self._libraries)

    def libraries(self) -> List[Dict[str, str]]:
        items: List[Dict[str, str]] = []
        for slug, path in sorted(self._libraries.items()):
            items.append(
                {
                    "dir": slug,
                    "name": slug.replace("-", " ").replace("_", " ").title(),
                    "description": _library_description(path),
                }
            )
        return items

    def library_root(self, library: str) -> Path:
        root = self._libraries.get(library)
        if root is None:
            raise KeyError(f"Library {library!r} not found")
        return root

    def catalog(self) -> Dict[str, Any]:
        """Full registry snapshot for ``GET /api/registry``."""
        return {
            "runtime": self.list_runtime_object_names(),
            "design_patterns": self.list_design_patterns(),
            "pipeline_steps": self.pipeline_step_types(),
            "libraries": [lib["dir"] for lib in self.libraries()],
            "defaults": self.agent_defaults(),
        }

    # ── Library artifacts ───────────────────────────────────────────────

    def list_experiments(self, library: str) -> List[Dict[str, Any]]:
        root = self.library_root(library)
        return [self._parse_experiment_metadata(p, root) for p in self._iter_experiment_files(root)]

    def list_pipelines(self, library: str) -> List[Dict[str, Any]]:
        root = self.library_root(library)
        return [self._parse_pipeline_metadata(p, root) for p in self._iter_pipeline_files(root)]

    def list_datasets(self, library: str) -> List[Dict[str, str]]:
        root = self.library_root(library)
        datasets: List[Dict[str, str]] = []
        for path in self._iter_dataset_files(root):
            rel = str(path.relative_to(root))
            datasets.append(
                {
                    "name": path.name,
                    "path": rel,
                    "description": self._dataset_description(path),
                }
            )
        return datasets

    def list_overlays(self, library: str) -> List[Dict[str, str]]:
        root = self.library_root(library)
        overlays: List[Dict[str, str]] = []
        for path in self._iter_overlay_files(root):
            rel = str(path.relative_to(root))
            entry: Dict[str, str] = {
                "name": path.stem,
                "filename": path.name,
                "path": rel,
            }
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                meta = data.get("metadata", {})
                entry["description"] = str(meta.get("description", "") or "")
            except Exception:
                entry["description"] = ""
            overlays.append(entry)
        return overlays

    def collect_mas_resources(self, library: str) -> Dict[str, Dict[str, Any]]:
        root = self.library_root(library)
        result = self._collect_mas_resources(root)
        for app_name, app_path in self.runtime_objects("app").items():
            if app_name in result:
                continue
            entry = self._mas_resource_from_app_root(app_path)
            if entry is not None:
                result[app_name] = entry
        return result

    def list_all_experiments(self) -> List[Dict[str, Any]]:
        """All experiment definitions across discovered libraries."""
        items: List[Dict[str, Any]] = []
        for slug in sorted(self._libraries):
            for exp in self.list_experiments(slug):
                items.append({**exp, "library": slug})
        return items

    def discovery_report(self) -> Dict[str, Any]:
        """Snapshot of paths scanned and libraries resolved (for debugging / UI)."""
        ws_root = self._workspace_root()
        return {
            "workspace_root": str(ws_root) if ws_root else None,
            "mas_workspace_root_env": os.environ.get("MAS_WORKSPACE_ROOT") or None,
            "cwd": str(Path.cwd()),
            "labs_search_paths": self._labs_search_paths(),
            "libraries": [
                {
                    "slug": slug,
                    "path": str(path),
                    "source": self._library_sources.get(slug, "unknown"),
                }
                for slug, path in sorted(self._libraries.items())
            ],
            "runtime_apps": sorted(self.runtime_objects("app")),
            "runtime_datasets": sorted(self.runtime_objects("dataset")),
        }

    def pipeline_step_types(self) -> Dict[str, Any]:
        try:
            from mas.lab.benchmark.pipeline.pipeline import get_step_registry

            registry = get_step_registry()
            step_types = []
            categories: Dict[str, dict] = {}
            for step_id, cls in sorted(registry.items()):
                doc = (cls.__doc__ or "").strip().split("\n")[0].strip()
                category = getattr(cls, "CATEGORY", "general")
                step_types.append(
                    {
                        "type": step_id,
                        "label": step_id.replace("_", " ").title(),
                        "description": doc,
                        "phase": getattr(cls, "PHASE", "post"),
                        "category": category,
                        "requires": getattr(cls, "REQUIRES", None),
                        "config": {},
                    }
                )
                categories.setdefault(
                    category, {"id": category, "label": category.title(), "color": "#888"}
                )
            return {"step_types": step_types, "categories": list(categories.values())}
        except Exception as exc:
            logger.debug("pipeline step types unavailable: %s", exc)
            return {"step_types": [], "categories": []}

    # ── Discovery internals ─────────────────────────────────────────────

    def _workspace_root(self) -> Optional[Path]:
        if self._workspace is None:
            try:
                from mas.runtime.workspace_config import WorkspaceConfig

                ws = WorkspaceConfig.load()
                if ws.found and ws._path is not None:
                    return ws._path
            except Exception:
                return None
            return None
        base = getattr(self._workspace, "_path", None)
        return Path(base) if base is not None else None

    def _labs_search_paths(self) -> List[str]:
        if self._workspace is not None:
            mas_lab = getattr(self._workspace, "_data", {}).get("mas_lab") or {}
            paths = mas_lab.get("labs_search_paths")
            if paths:
                return [paths] if isinstance(paths, str) else list(paths)
            if hasattr(self._workspace, "mas_lab"):
                return list(self._workspace.mas_lab.labs_search_paths)
        try:
            from mas.runtime.workspace_config import WorkspaceConfig

            ws = WorkspaceConfig.load()
            if ws.found:
                mas_lab = ws._data.get("mas_lab") or {}
                paths = mas_lab.get("labs_search_paths")
                if paths:
                    return [paths] if isinstance(paths, str) else list(paths)
        except Exception:
            pass
        return ["labs"]

    def _discover_library_paths(self) -> tuple[Dict[str, Path], Dict[str, str]]:
        libraries: Dict[str, Path] = {}
        sources: Dict[str, str] = {}

        def _add(slug: str, path: Path, source: str) -> None:
            resolved = path.resolve()
            if not resolved.exists():
                logger.debug("skip missing library %s at %s (%s)", slug, resolved, source)
                return
            if slug not in libraries:
                libraries[slug] = resolved
                sources[slug] = source
            else:
                logger.debug(
                    "library %s already mapped to %s; ignoring %s from %s",
                    slug,
                    libraries[slug],
                    resolved,
                    source,
                )

        for name, path in self.runtime_objects("app").items():
            _add(name, path, f"entry-point:mas.apps:{name}")

        try:
            from mas.library.samples.datasets import _datasets_root

            root = _datasets_root()
            if root.is_dir() and root.parent.name == "library-samples":
                _add("library-samples", root.parent, "package:mas-library-samples")
        except Exception as exc:
            logger.debug("library-samples discovery failed: %s", exc)

        ws_root = self._workspace_root()
        if ws_root is not None:
            manifest_libs = getattr(self._workspace, "_data", {}).get("manifest_libraries") or {}
            if not manifest_libs and self._workspace is not None:
                manifest_libs = getattr(self._workspace, "_data", {}) or {}
                manifest_libs = manifest_libs.get("manifest_libraries") or {}
            for slug, rel in manifest_libs.items():
                _add(slug, ws_root / rel, f"manifest_libraries:{rel}")

            for rel in self._labs_search_paths():
                labs_dir = (ws_root / rel).resolve()
                if labs_dir.is_dir():
                    for path in sorted(labs_dir.glob("*.lab")):
                        _add(path.stem, path, f"labs_search_paths:{rel}")

        try:
            from mas.lab.studio.server import _find_workspace_root

            ws = _find_workspace_root()
            if ws is not None:
                for rel in self._labs_search_paths():
                    labs_dir = ws / rel
                    if labs_dir.exists():
                        for path in sorted(labs_dir.glob("*.lab")):
                            _add(path.stem, path, f"studio._find_workspace_root:{rel}")
        except Exception as exc:
            logger.debug("studio workspace discovery failed: %s", exc)

        cwd = Path.cwd().resolve()
        for directory in [cwd, *cwd.parents]:
            labs_dir = directory / "labs"
            if labs_dir.is_dir():
                for path in sorted(labs_dir.glob("*.lab")):
                    _add(path.stem, path, f"cwd-walk:{directory}")
            if (directory / "mas-workspace.yaml").exists():
                break

        try:
            from mas.lab.paths import labs_root

            labs = labs_root()
            if labs.exists():
                for path in sorted(labs.glob("*.lab")):
                    _add(path.stem, path, f"labs_root:{labs}")
        except Exception as exc:
            logger.debug("labs_root discovery failed: %s", exc)

        return libraries, sources

    def _log_discovery(self) -> None:
        report = self.discovery_report()
        logger.info(
            "LabRegistry: workspace_root=%s libraries=%d runtime_apps=%s",
            report.get("workspace_root"),
            len(report.get("libraries", [])),
            report.get("runtime_apps"),
        )
        for item in report.get("libraries", []):
            logger.info(
                "  library %-20s  %s  [%s]",
                item["slug"],
                item["path"],
                item["source"],
            )

    def _iter_experiment_files(self, lib_dir: Path):
        seen: set[Path] = set()
        for pattern in _EXPERIMENT_GLOBS:
            for path in sorted(lib_dir.glob(pattern)):
                if path.is_file() and path not in seen:
                    seen.add(path)
                    yield path

    def _iter_pipeline_files(self, lib_dir: Path):
        seen: set[Path] = set()
        for pattern in _PIPELINE_GLOBS:
            for path in sorted(lib_dir.glob(pattern)):
                if path.is_file() and path not in seen:
                    seen.add(path)
                    yield path

    def _iter_dataset_files(self, lib_dir: Path):
        seen: set[Path] = set()
        for path in sorted(lib_dir.rglob("*")):
            if not path.is_file() or path.suffix not in _DATASET_SUFFIXES:
                continue
            if path.parent.name != "datasets":
                continue
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                yield path

    def _iter_overlay_files(self, lib_dir: Path):
        seen: set[Path] = set()
        for pattern in _OVERLAY_GLOBS:
            for path in sorted(lib_dir.glob(pattern)):
                if path.is_file() and path not in seen:
                    seen.add(path)
                    yield path

    def _collect_mas_resources(self, lib_dir: Path) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        resources_dir = lib_dir / "mas-resources"
        if resources_dir.exists():
            for mas_file in sorted(resources_dir.glob("*.yaml")):
                mas_name = mas_file.stem
                entry: Dict[str, Any] = {
                    "mas_yaml": mas_file.read_text(encoding="utf-8"),
                    "agents": {},
                }
                agents_dir = resources_dir / mas_name
                if agents_dir.is_dir():
                    for af in sorted(agents_dir.glob("*.yaml")):
                        entry["agents"][af.stem] = af.read_text(encoding="utf-8")
                result[mas_name] = entry

        for mas_name in _MAS_MANIFEST_NAMES:
            for mas_file in sorted({lib_dir / mas_name, *lib_dir.rglob(mas_name)}):
                if not mas_file.is_file():
                    continue
                if "mas-resources" in mas_file.parts and mas_file.parent.name == "mas-resources":
                    continue
                try:
                    doc = yaml.safe_load(mas_file.read_text(encoding="utf-8")) or {}
                except Exception:
                    doc = {}
                name = (doc.get("metadata") or {}).get("name") or mas_file.stem.replace(
                    "-bench", ""
                )
                if name in result:
                    continue
                mas_base = mas_file.parent
                result[str(name)] = {
                    "mas_yaml": mas_file.read_text(encoding="utf-8"),
                    "agents": self._load_agents_from_mas_refs(mas_base, doc),
                    "path": str(mas_file.relative_to(lib_dir)),
                }

        for mas_file in sorted(lib_dir.rglob("apps/*/mas.yaml")):
            if not mas_file.is_file():
                continue
            try:
                doc = yaml.safe_load(mas_file.read_text(encoding="utf-8")) or {}
            except Exception:
                doc = {}
            name = (doc.get("metadata") or {}).get("name") or mas_file.parent.name
            if str(name) in result:
                continue
            mas_base = mas_file.parent
            result[str(name)] = {
                "mas_yaml": mas_file.read_text(encoding="utf-8"),
                "agents": self._load_agents_from_mas_refs(mas_base, doc),
                "path": str(mas_file.relative_to(lib_dir)),
            }
        return result

    @staticmethod
    def _mas_resource_from_app_root(app_path: Path) -> Optional[Dict[str, Any]]:
        """Build a mas_resources entry from an installed app package directory."""
        for mas_file in (
            app_path / "mas.yaml",
            app_path / "mas-bench.yaml",
        ):
            if not mas_file.is_file():
                continue
            try:
                doc = yaml.safe_load(mas_file.read_text(encoding="utf-8")) or {}
            except Exception:
                doc = {}
            name = (doc.get("metadata") or {}).get("name") or mas_file.stem.replace("-bench", "")
            return {
                "mas_yaml": mas_file.read_text(encoding="utf-8"),
                "agents": LabRegistry._load_agents_from_mas_refs(app_path, doc),
                "path": str(mas_file.relative_to(app_path)),
                "source": "runtime-app",
            }
        return None

    @staticmethod
    def discover_bundled_infra() -> Dict[str, str]:
        """Infra bundle YAML from installed ``mas.runtime.manifest_libraries`` packages."""
        bundled: Dict[str, str] = {}
        for ep in _entry_points(group="mas.runtime.manifest_libraries"):
            pkg_name = ep.value
            libs_path = importlib.resources.files(pkg_name) / "libs" / ep.name
            with contextlib.suppress(Exception):
                with importlib.resources.as_file(libs_path) as root:
                    if not root.exists():
                        continue
                    for yaml_file in sorted(root.rglob("*.yaml")):
                        key = f"bundles/{ep.name}/{yaml_file.relative_to(root)}"
                        bundled[key] = yaml_file.read_text(encoding="utf-8")
        return bundled

    @staticmethod
    def discover_workspace_infra(ws_root: Path) -> Dict[str, str]:
        """Workspace-level infra manifests (not nested under a single *.lab)."""
        infra: Dict[str, str] = {}
        infra_dir = ws_root / "infra"
        if infra_dir.is_dir():
            for path in sorted(infra_dir.glob("*.yaml")):
                infra[f"workspace/infra/{path.name}"] = path.read_text(encoding="utf-8")
            for path in sorted(infra_dir.glob("*.yml")):
                infra[f"workspace/infra/{path.name}"] = path.read_text(encoding="utf-8")
        return infra

    @staticmethod
    def _load_agents_from_mas_refs(lib_dir: Path, mas_doc: dict) -> Dict[str, str]:
        agents: Dict[str, str] = {}
        agency = (mas_doc.get("spec") or {}).get("agency") or {}
        for agent in agency.get("agents") or []:
            if not isinstance(agent, dict):
                continue
            agent_id = agent.get("id") or agent.get("name")
            ref = agent.get("ref")
            if not ref:
                continue
            agent_path = (lib_dir / ref).resolve()
            if agent_path.exists():
                agents[str(agent_id or agent_path.stem)] = agent_path.read_text(encoding="utf-8")
        return agents

    @staticmethod
    def _parse_experiment_metadata(path: Path, lib_dir: Path | None = None) -> Dict[str, Any]:
        rel = str(path.relative_to(lib_dir)) if lib_dir else str(path)
        entry: Dict[str, Any] = {"filename": path.name, "path": rel}
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            exp = doc if "name" in doc else doc.get("experiment", doc)
            entry["name"] = exp.get("name", path.stem)
            entry["description"] = exp.get("description", "")
            entry["version"] = exp.get("version", "")
            scenarios = exp.get("scenarios", [])
            entry["scenarios"] = [s.get("id", "") for s in scenarios if isinstance(s, dict)]
            dataset = exp.get("dataset", {})
            entry["dataset"] = dataset.get("path", "") if isinstance(dataset, dict) else ""
        except Exception:
            entry.update(
                name=path.stem,
                description="",
                version="",
                scenarios=[],
                dataset="",
            )
        return entry

    @staticmethod
    def _parse_pipeline_metadata(path: Path, lib_dir: Path | None = None) -> Dict[str, Any]:
        rel = str(path.relative_to(lib_dir)) if lib_dir else str(path)
        entry: Dict[str, Any] = {"filename": path.name, "path": rel}
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            meta = doc.get("metadata", {})
            entry["name"] = meta.get("name", path.stem)
            entry["description"] = meta.get("description", "")
            entry["bind"] = doc.get("x-bind", "")
            spec = doc.get("spec") or {}
            steps = spec.get("steps") or []
            entry["steps"] = [
                {
                    "name": s.get("name"),
                    "type": s.get("type"),
                    "depends_on": s.get("depends_on", []),
                }
                for s in steps
                if isinstance(s, dict)
            ]
            output = spec.get("output") or {}
            entry["experiment"] = output.get("base_dir", "")
        except Exception:
            entry.update(name=path.stem, description="", bind="", steps=[], experiment="")
        return entry

    @staticmethod
    def _dataset_description(path: Path) -> str:
        try:
            if path.suffix == ".json":
                import json

                data = json.loads(path.read_text(encoding="utf-8"))
                return str(data.get("description", "") or "")
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return str(
                data.get("description") or (data.get("metadata") or {}).get("description") or ""
            )
        except Exception:
            return ""


def get_lab_registry(workspace: Any = None, *, refresh: bool = False) -> LabRegistry:
    """Return the process-wide :class:`LabRegistry` singleton."""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = LabRegistry(workspace)
    elif refresh:
        _REGISTRY.refresh()
    return _REGISTRY


def reset_lab_registry() -> None:
    """Clear singleton (tests)."""
    global _REGISTRY
    _REGISTRY = None

"""LocalToolProvider — loads tools from local Python files.

Manifest format (tools_ref JSON):
    {"tools": ["calculator", "web_search", "run_action"]}

Resolution order for each name:
    1. <search_path>/<name>.py         → first ToolContract subclass found
    2. <search_path>/<name>/__init__.py → first ToolContract subclass found
    3. mas.runtime.tools.<name>      → module already on sys.path
    4. mas.runtime.tools.<NameTool>  → capitalised class in built-in tools module

search_path defaults to the directory containing the manifest file,
then falls back to mas.runtime/tools/.

If a name cannot be resolved it is skipped with a warning — no crash.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from mas.runtime.contracts import ToolContract

logger = logging.getLogger(__name__)


class LocalToolProvider(ToolContract):
    """Composite tool provider loading tools by name from local Python files."""

    def __init__(
        self,
        tools_ref: Optional[str] = None,
        search_path: Optional[str] = None,
        tools_remove: Optional[List[str]] = None,
        run_id: Optional[str] = None,
    ) -> None:
        super().__init__()
        # run_id scopes the sys.modules namespace for the loaded tool package.
        # All agents belonging to the same MasRuntime run must share the same
        # run_id so they share the same _scene module instance (and therefore
        # the same rolled_back state, fixture data, etc.).
        # A unique run_id per MasRuntime ensures complete isolation between
        # scenario runs executed in the same Python process.
        self._run_id: str = run_id or "default"
        self._tools: List[ToolContract] = []
        self._tools_remove: set = set(tools_remove or [])

        if not tools_ref:
            return

        manifest_path = Path(tools_ref)
        if not manifest_path.exists():
            logger.warning("[LocalToolProvider] manifest not found: %s", manifest_path)
            return

        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("[LocalToolProvider] failed to parse manifest %s: %s", manifest_path, exc)
            return

        names: List[str] = data.get("tools", [])
        if not names:
            return

        # Apply tools_remove filter before loading
        if self._tools_remove:
            removed = [n for n in names if n in self._tools_remove]
            names = [n for n in names if n not in self._tools_remove]
            if removed:
                logger.debug("[LocalToolProvider] tools_remove: skipped %s", sorted(removed))

        if not names:
            return

        # Build ordered search paths
        manifest_dir = manifest_path.parent
        builtin_tools_dir = Path(__file__).resolve().parents[1] / "tools"
        search_dirs: List[Path] = []
        if search_path:
            search_dirs.append(Path(search_path))
        search_dirs.append(manifest_dir)
        if builtin_tools_dir not in search_dirs:
            search_dirs.append(builtin_tools_dir)

        for name in names:
            tool = self._resolve(name, search_dirs)
            if tool is not None:
                self._tools.append(tool)
            else:
                logger.warning("[LocalToolProvider] tool '%s' not found — skipped", name)

    # ------------------------------------------------------------------

    def _resolve(self, name: str, search_dirs: List[Path]) -> Optional[ToolContract]:
        """Try to find and instantiate a ToolContract for *name*."""
        # 1. File-system search
        for directory in search_dirs:
            for candidate in [
                directory / f"{name}.py",
                directory / name / "__init__.py",
            ]:
                if candidate.exists():
                    tool = self._load_from_file(name, candidate)
                    if tool is not None:
                        return tool

        # 2. mas.runtime.tools.<name> module (e.g. mas.runtime.tools.calculator)
        module_name = f"mas.runtime.tools.{name}"
        try:
            mod = importlib.import_module(module_name)
            return self._first_tool_class(mod)
        except ImportError:
            pass

        # 3. mas.runtime.tools.<NameTool> class (e.g. CalculatorTool)
        try:
            from mas.runtime import tools as _tools_pkg
            class_name = f"{''.join(p.capitalize() for p in name.split('_'))}Tool"
            cls = getattr(_tools_pkg, class_name, None)
            if cls and isinstance(cls, type) and issubclass(cls, ToolContract):
                return cls()
        except Exception:
            pass

        return None

    def _load_from_file(
        self, name: str, path: Path
    ) -> Optional[ToolContract]:
        """Dynamically import *path* and return the first ToolContract subclass.

        When the file lives inside a Python package directory (``__init__.py``
        present), the package is registered first so that relative imports such
        as ``from ._scene import …`` resolve correctly.
        """
        if path.name == "__init__.py":
            # Tool is itself a package (resolution order 2).
            pkg_key = f"_local_tool_{name}_{abs(hash(path.parent))}_{self._run_id}"
            spec = importlib.util.spec_from_file_location(
                pkg_key, path,
                submodule_search_locations=[str(path.parent)],
            )
            if spec is None or spec.loader is None:
                return None
            mod = importlib.util.module_from_spec(spec)
            mod.__package__ = pkg_key
            sys.modules[pkg_key] = mod
            try:
                spec.loader.exec_module(mod)  # type: ignore[union-attr]
            except Exception as exc:
                logger.warning("[LocalToolProvider] error loading %s: %s", path, exc)
                return None
            return self._first_tool_class(mod)

        # Plain .py file — check if it sits inside a package directory.
        pkg_init = path.parent / "__init__.py"
        if pkg_init.exists():
            # Register the parent as a package so relative imports resolve.
            # run_id-scoped key: all agents in the same MasRuntime share the
            # same package namespace (and thus the same _scene instance),
            # while different runs get distinct namespaces.
            pkg_key = f"_local_tools_pkg_{abs(hash(path.parent))}_{self._run_id}"
            pkg_spec = importlib.util.spec_from_file_location(
                pkg_key, pkg_init,
                submodule_search_locations=[str(path.parent)],
            )
            if pkg_spec is not None and pkg_spec.loader is not None:
                pkg_mod = importlib.util.module_from_spec(pkg_spec)
                pkg_mod.__package__ = pkg_key
                sys.modules[pkg_key] = pkg_mod
                try:
                    pkg_spec.loader.exec_module(pkg_mod)  # type: ignore[union-attr]
                except Exception:
                    pass  # best-effort; __init__.py may have optional deps
            module_key = f"{pkg_key}.{name}"
        else:
            pkg_key = None
            module_key = f"_local_tool_{name}_{abs(hash(path))}"

        spec = importlib.util.spec_from_file_location(module_key, path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        if pkg_key is not None:
            mod.__package__ = pkg_key
        sys.modules[module_key] = mod
        try:
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
        except Exception as exc:
            logger.warning("[LocalToolProvider] error loading %s: %s", path, exc)
            return None
        return self._first_tool_class(mod)

    def _first_tool_class(self, mod: Any) -> Optional[ToolContract]:
        """Return an instance of the first ToolContract subclass in *mod*."""
        for attr in vars(mod).values():
            if (
                isinstance(attr, type)
                and issubclass(attr, ToolContract)
                and attr is not ToolContract
            ):
                try:
                    return attr()
                except Exception:
                    pass
        return None

    # ------------------------------------------------------------------
    # ToolContract interface

    def attach_agent(self, agent: Any) -> None:
        """Propagate agent reference to all child tools (enables A2A delegation)."""
        super().attach_agent(agent)
        for tool in self._tools:
            if hasattr(tool, "attach_agent"):
                tool.attach_agent(agent)

    def list_tools(self) -> List[Dict[str, Any]]:
        result = []
        for tool in self._tools:
            result.extend(tool.list_tools())
        return result

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Any:
        for tool in self._tools:
            if any(t["name"] == name for t in tool.list_tools()):
                return tool.call_tool(name, arguments)
        raise ValueError(f"Tool '{name}' not found in LocalToolProvider")

import hashlib as _hashlib
import importlib.util as _ilu
import inspect as _inspect
import logging
import sys as _sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

from mas.runtime.contracts.plugin_factory import PluginFactory
from mas.runtime.contracts.prompt_contract import PromptContract
from mas.runtime.core import BaseAgent

logger = logging.getLogger(__name__)


def _missing_api_key_message(env_name: str) -> str:
    return (
        f"API key env var {env_name!r} is not set. "
        "For Docker: add it to docker/.env and run `task restart`. "
        "For local uv: export the variable or add it to a project .env file."
    )


from mas.runtime.agent_defaults import (
    CANONICAL_DEFAULT_DP as _DEFAULT_DP,
    CANONICAL_DEFAULT_MODEL as _DEFAULT_MODEL,
    resolve_default_model,
)


class ManifestPromptProvider(PromptContract):
    """Prompt provider that extracts the system prompt from the agent manifest.

    Resolution order:

    1. ``spec.role.instructions``     — inline text (highest priority)
    2. ``spec.role.instructions_ref`` — external reference:

       * Local file: ``./prompts/broker.md``
         Loaded relative to *manifest_dir* (the directory containing the
         ``agent.yaml``).
       * PromptBundle entry: ``bundle://sre-prompts/broker-role``
         Discovered via :func:`resolve_instructions_ref` which searches
         ``manifest_dir/`` and ``manifest_dir/prompts/``.

    3. ``spec.system_prompt``         — legacy inline field (kept for
       backward compatibility with old manifests).
    """

    def __init__(self, manifest: Dict[str, Any], manifest_dir: "Path | None" = None):
        super().__init__()
        self.manifest = manifest
        self.manifest_dir = Path(manifest_dir) if manifest_dir else Path.cwd()

    def fetch_prompt(self, prompt_ref: Dict[str, Any]) -> str:
        """Fetch the system prompt (called once per agent invocation)."""
        spec = self.manifest.get("spec", {})
        role = spec.get("role") or {}

        # 1. Inline instructions — fastest path, no I/O.
        instructions = role.get("instructions", "") if isinstance(role, dict) else ""
        if instructions:
            return instructions

        # 2. Legacy inline system_prompt.
        system_prompt = spec.get("system_prompt", "")
        if system_prompt:
            return system_prompt

        # 3. External ref — local file or bundle://.
        instructions_ref = role.get("instructions_ref") if isinstance(role, dict) else None
        if instructions_ref:
            from mas.runtime.manifest.bundle_loader import resolve_instructions_ref
            return resolve_instructions_ref(instructions_ref, self.manifest_dir)

        raise ValueError(
            "No system prompt found in manifest. "
            "Set spec.role.instructions (inline) or spec.role.instructions_ref "
            "(file / bundle://) in the agent YAML."
        )


def _import_bundled_module(module_path: str):
    """Import a dotted module path by resolving to a file via importlib.resources.

    This handles the case where ``agent-runtime`` is installed globally
    (e.g. via ``uv tool install``) but the tool module lives in an
    editable/workspace package like ``mas.library.standard``.  Standard ``__import__``
    fails because the package isn't in the global environment.

    Strategy: take the top-level package name, locate its source tree via
    ``importlib.resources.files()``, map the remaining dotted path to a
    ``.py`` file, and load it with ``importlib.util``.
    """
    import contextlib
    import importlib.resources as _res

    parts = module_path.split(".")
    if len(parts) < 2:
        raise ModuleNotFoundError(module_path)

    pkg_name = parts[0]  # e.g. "mas.library.standard"
    sub_parts = parts[1:]  # e.g. ["sample", "web_search_tool"]

    with contextlib.suppress(Exception):
        pkg_root = _res.files(pkg_name)
        # Walk down the sub-path to the .py file
        target = pkg_root
        for part in sub_parts[:-1]:
            target = target / part
        target = target / f"{sub_parts[-1]}.py"

        with _res.as_file(target) as resolved:
            if resolved.is_file():
                # Ensure the top-level package is registered in sys.modules
                # so that relative imports and __package__ metadata work.
                _ensure_package_chain(pkg_name, pkg_root, parts[:-1])

                spec = _ilu.spec_from_file_location(module_path, str(resolved))
                if spec is None or spec.loader is None:
                    raise ModuleNotFoundError(f"Cannot load {resolved}")
                mod = _ilu.module_from_spec(spec)
                _sys.modules[module_path] = mod
                spec.loader.exec_module(mod)  # type: ignore[union-attr]
                return mod

    raise ModuleNotFoundError(
        f"No module named '{module_path}' — not installed and not found "
        f"via importlib.resources bundled packages."
    )


def _ensure_package_chain(pkg_name: str, pkg_root, parts: list):
    """Register intermediate packages in sys.modules so imports work."""
    import importlib.resources as _res

    for i in range(len(parts)):
        chain = ".".join(parts[: i + 1])
        if chain in _sys.modules:
            continue

        if i == 0:
            node = pkg_root
        else:
            node = pkg_root
            for p in parts[1 : i + 1]:
                node = node / p

        with _res.as_file(node) as node_path:
            init_file = node_path / "__init__.py"
            if init_file.exists():
                spec = _ilu.spec_from_file_location(
                    chain,
                    str(init_file),
                    submodule_search_locations=[str(node_path)],
                )
                if spec and spec.loader:
                    mod = _ilu.module_from_spec(spec)
                    _sys.modules[chain] = mod
                    spec.loader.exec_module(mod)  # type: ignore[union-attr]
            else:
                # Namespace package (no __init__.py)
                import types

                mod = types.ModuleType(chain)
                mod.__path__ = [str(node_path)]
                mod.__package__ = chain
                _sys.modules[chain] = mod


def _resolve_tool_contract(
    name: str,
    provider_entry: Dict[str, Any],
    manifest_dir: Path,
) -> "Dict[str, Any] | None":
    """Discover a companion ``kind: Tool`` YAML contract for a semantic tool name.

    Resolution order:

    1. Explicit ``contract:`` path in the tool_providers entry.
    2. ``<manifest_dir>/tools/<name>.tool.yaml``
    3. ``<manifest_dir>/<name>.tool.yaml``

    Returns a contract dict (via :meth:`ToolDocument.to_contract_dict`) or
    ``None`` if no YAML is found.
    """
    from mas.runtime.manifest.schema import ToolDocument

    candidates: List[Path] = []

    # 1. Explicit contract path in provider entry.
    explicit = provider_entry.get("contract")
    if explicit:
        candidates.append((manifest_dir / explicit).resolve())

    # 2. tools/<name>.tool.yaml next to the agent manifest.
    candidates.append(manifest_dir / "tools" / f"{name}.tool.yaml")
    # 3. <name>.tool.yaml next to the agent manifest.
    candidates.append(manifest_dir / f"{name}.tool.yaml")

    for candidate in candidates:
        if candidate.is_file():
            try:
                import yaml as _yaml_mod

                raw = _yaml_mod.safe_load(candidate.read_text())
                doc = ToolDocument.from_dict(raw)
                contract = doc.to_contract_dict(doc.name or name)
                logger.debug(
                    "Loaded tool contract for '%s' from %s", name, candidate,
                )
                return contract
            except Exception as exc:
                logger.warning(
                    "Failed to parse tool contract %s: %s", candidate, exc,
                )
    return None


def _resolve_skill_file(name: str, manifest_dir: Path) -> "Path | None":
    """Resolve a semantic skill name to a concrete ``.md`` file.

    Resolution order (first match wins):

    1. ``<manifest_dir>/skills/<name>/SKILL.md``   (AgentSkills.io layout)
    2. ``<manifest_dir>/skills/<name>.md``          (flat layout)
    3. ``mas.library.standard/skills/**/<name>/SKILL.md``    (library — AgentSkills.io)
    4. ``mas.library.standard/skills/**/<name>.md``           (library — flat)

    The *name* is matched with hyphens normalised to underscores, so
    ``answer-formatting`` matches ``answer_formatting.md`` and vice-versa.
    """
    # Normalise for matching: answer-formatting ↔ answer_formatting
    slug = name.replace("_", "-")
    uscore = name.replace("-", "_")

    # Local candidates (next to the agent manifest)
    local_skills = manifest_dir / "skills"
    candidates: List[Path] = [
        local_skills / slug / "SKILL.md",
        local_skills / uscore / "SKILL.md",
        local_skills / f"{slug}.md",
        local_skills / f"{uscore}.md",
    ]
    for c in candidates:
        if c.is_file():
            return c

    # Library fallback via mas.library.standard package
    try:
        import importlib.resources as _res
        _lib_anchor = _res.files("mas.library.standard") / "skills"
        _lib_root = Path(str(_lib_anchor))
        if _lib_root.is_dir():
            # Search recursively (skills are in sub-folders like devops/, engineering/)
            for f in sorted(_lib_root.rglob("*.md")):
                if f.name == "SKILL.md" and f.parent.name.replace("-", "_") == uscore:
                    return f
                if f.stem.replace("-", "_") == uscore:
                    return f
    except (ImportError, ModuleNotFoundError):
        pass  # mas.library.standard not installed — skip library search

    return None


# -- Memory resolution --------------------------------------------------------
# Maps a declarative memory name to the plugin bundle that implements it.
# The same model as DPFactory for design patterns — short name → full wiring.

_MEMORY_BUNDLES: Dict[str, List[Dict[str, Any]]] = {
    "semantic": [
        {
            "module": "mas.library.standard.plugins.memory.memory_semantic",
            "class": "SemanticMemoryPlugin",
            "name": "semantic_memory",
            "priority": 60,
            # Default: in-memory (ephemeral).  No db_path → :memory:
        },
        # NOTE: SemanticMemoryPlugin already implements ContextContract
        # (collect_context / on_pre_llm_call) — no separate
        # MemoryContextPlugin needed for the "semantic" bundle.
    ],
    "semantic-persistent": [
        {
            "module": "mas.library.standard.plugins.memory.memory_semantic",
            "class": "SemanticMemoryPlugin",
            "name": "semantic_memory",
            "priority": 60,
            "params": {
                "db_path": str(Path.home() / ".mas" / "memory" / "{agent_id}.sqlite"),
            },
        },
    ],
    # Letta block-memory — passive injection via ContextContract.
    # Blocks (persona, human, etc.) are passed via spec.memory_params.blocks.
    "letta-core": [
        {
            "module": "mas.library.standard.plugins.memory.memory_letta",
            "class": "LettaCoreMemoryPlugin",
            "name": "letta_core_memory",
            "priority": 70,
            # Default: empty blocks (caller must supply via memory_params).
        },
    ],
}


def _resolve_memory_plugins(
    builder: "AgentBuilder",
    names: List[str],
    extra_params: Optional[Dict[str, Any]] = None,
) -> None:
    """Resolve declarative memory names to concrete plugin instances.

    Instantiates the plugin bundle for each name.  The actual cross-wiring
    of the memory backend into consumers (context plugins, tool instances)
    is deferred to ``_wire_memory_backend()`` which must run after *all*
    plugins and tools have been registered.

    Parameters
    ----------
    extra_params:
        Per-invocation parameters from ``spec.memory_params`` in the overlay.
        Merged on top of each bundle entry's own ``params`` dict so that
        scenario-specific values (e.g. Letta ``blocks``) can be passed
        without repeating them in the shared bundle definition.
    """
    import importlib as _imp

    for name in names:
        bundle = _MEMORY_BUNDLES.get(name)
        if not bundle:
            logger.warning("Unknown memory type '%s' — skipped (available: %s)", name, list(_MEMORY_BUNDLES))
            continue

        for entry in bundle:
            try:
                mod = _imp.import_module(entry["module"])
                cls = getattr(mod, entry["class"])
                params = {**(entry.get("params") or {}), **(extra_params or {})}
                inst = cls(**params)
                builder._plugins.append(inst)
                logger.debug("Loaded memory plugin '%s' (%s)", entry["name"], entry["class"])
            except Exception as exc:
                logger.error("Failed to load memory plugin '%s': %s", entry.get("name", name), exc)


def _wire_memory_backend(builder: "AgentBuilder") -> None:
    """Wire the first MemoryContract backend into all consumers.

    Must be called after ALL plugins and tool providers have been
    appended to ``builder._plugins``.
    """
    from mas.runtime.contracts.memory_contract import MemoryContract

    # Find the first MemoryContract instance.
    _memory_backend = None
    for plugin in builder._plugins:
        if isinstance(plugin, MemoryContract):
            _memory_backend = plugin
            break

    if _memory_backend is None:
        return

    for plugin in builder._plugins:
        # MemoryContextPlugin and similar consumers need ._memory set
        if hasattr(plugin, "_memory") and plugin._memory is None:
            if not isinstance(plugin, MemoryContract):
                plugin._memory = _memory_backend
                logger.debug("Wired %s → %s", type(plugin).__name__, type(_memory_backend).__name__)
        # Tool instances inside _SpecToolProvider
        if hasattr(plugin, "_tool_instances"):
            for tool_inst in plugin._tool_instances:
                if hasattr(tool_inst, "_memory") and tool_inst._memory is None:
                    tool_inst._memory = _memory_backend
                    logger.debug("Wired tool %s → %s", type(tool_inst).__name__, type(_memory_backend).__name__)

    # Store reference so _seed_memory can use it.
    builder._memory_backend = _memory_backend


def _seed_memory(builder: "AgentBuilder", seed_items: List[Dict[str, Any]]) -> None:
    """Pre-populate memory with seed documents.

    Each item: ``{source: str, content: str, metadata?: dict}``.
    Called after ``_wire_memory_backend`` so the backend is initialized.
    """
    backend = getattr(builder, "_memory_backend", None)
    if backend is None:
        logger.warning("memory_seed specified but no memory backend is configured — skipped")
        return

    if not hasattr(backend, "index_document"):
        logger.warning("memory_seed: backend %s has no index_document() — skipped", type(backend).__name__)
        return

    for item in seed_items:
        content = item.get("content", "")
        source = item.get("source", "seed")
        metadata = item.get("metadata")
        if not content:
            continue
        try:
            doc_id = backend.index_document(source=source, content=content, metadata=metadata)
            logger.debug("Seeded memory: source=%s doc_id=%s", source, doc_id)
        except Exception as exc:
            logger.error("memory_seed: failed to index item (source=%s): %s", source, exc)


def _build_manifest_tool_provider(
    tools_spec: List[Dict[str, Any]],
    manifest_dir: Path,
) -> "Any":
    """Build a ToolProviderPlugin from a list of tool specs.

    Each spec is either:
    - ``{module_path, class_name?, params?}`` — direct Python module/file reference
    - ``{ref: ./path/to/tool.tool.yaml}`` — declarative ``kind: Tool`` YAML manifest

    ``module_path`` can be:
    - A dotted Python module (``mas.runtime.tools.calculator``)
    - A filesystem path relative to *manifest_dir* (``./tools/my_tool.py``)

    For ``ref:`` entries, the ``impl.module_path`` inside the tool YAML
    is resolved relative to the tool YAML's own directory.
    """
    from mas.library.standard.plugins.tools.provider_plugin import ToolProviderPlugin
    from mas.runtime.contracts.tool_contract import ToolContract

    class _SpecToolProvider(ToolProviderPlugin):
        def __init__(self, specs: List[Dict[str, Any]], mdir: Path) -> None:
            # Keep instances as a list — canonical tools declare their name(s)
            # via on_collect_tools(), not get_name(), so we cannot key by name
            # at load time.
            self._tool_instances: List[ToolContract] = []
            for tool_def in specs:
                # Expand kind:Tool YAML refs before extracting module_path
                _mdir = mdir
                if "ref" in tool_def:
                    ref_path = (_mdir / tool_def["ref"]).resolve()
                    try:
                        import yaml as _yaml_mod
                        from mas.runtime.manifest.schema import ToolDocument

                        _tool_doc = _yaml_mod.safe_load(ref_path.read_text())
                        _tool_contract = ToolDocument.from_dict(_tool_doc)
                        _impl = (_tool_doc.get("spec") or {}).get("impl") or {}
                        tool_def = {
                            "module_path": _impl.get("module_path"),
                            "class_name": _impl.get("class_name"),
                            "params": _impl.get("params", {}),
                            "_tool_contract": _tool_contract.to_contract_dict(
                                _tool_contract.name or ref_path.stem.replace(".tool", "")
                            ),
                        }
                        _mdir = ref_path.parent  # resolve module_path relative to tool yaml dir
                    except Exception as _ref_exc:
                        logger.error("Failed to load tool ref %s: %s", ref_path, _ref_exc, exc_info=True)
                        continue
                module_path = tool_def.get("module_path")
                class_name = tool_def.get("class_name")
                params = tool_def.get("params", {})
                manifest_contract = tool_def.get("_tool_contract")
                try:
                    _is_file = (
                        module_path.endswith(".py")
                        or module_path.startswith((".", "/", "~"))
                        or "/" in module_path
                        or "\\" in module_path
                    )
                    if _is_file:
                        resolved = (_mdir / module_path).resolve()
                        pkg_init = resolved.parent / "__init__.py"
                        if pkg_init.exists():
                            # Load as a package member so relative imports work.
                            # Use a path-hashed synthetic name to avoid collisions
                            # when multiple tool packages share a generic folder name
                            # (e.g. all called "tools").
                            _pkg_dir = resolved.parent
                            _pkg_hash = _hashlib.sha1(str(_pkg_dir).encode()).hexdigest()[:10]
                            pkg_name = f"_mas_toolpkg_{_pkg_dir.name}_{_pkg_hash}"
                            pkg_parent = str(_pkg_dir.parent)
                            if pkg_parent not in _sys.path:
                                _sys.path.insert(0, pkg_parent)
                            # Register a lightweight package stub if not already there.
                            # We intentionally do NOT exec __init__.py — it often
                            # re-imports all sibling modules, which causes a circular
                            # load under the synthetic package name.  The stub is
                            # sufficient: Python only needs the package entry in
                            # sys.modules with a correct __path__ so that relative
                            # imports inside the individual tool module resolve.
                            if pkg_name not in _sys.modules:
                                import types as _types
                                pkg_mod = _types.ModuleType(pkg_name)
                                pkg_mod.__path__ = [str(_pkg_dir)]  # type: ignore[assignment]
                                pkg_mod.__package__ = pkg_name
                                pkg_mod.__spec__ = None  # type: ignore[assignment]
                                _sys.modules[pkg_name] = pkg_mod
                            _key = f"{pkg_name}.{resolved.stem}"
                            spec = _ilu.spec_from_file_location(_key, resolved)
                        else:
                            _key = f"_tool_{resolved.stem}_{id(resolved)}"
                            spec = _ilu.spec_from_file_location(_key, resolved)
                        if spec is None or spec.loader is None:
                            raise ImportError(f"Cannot load file: {resolved}")
                        module = _ilu.module_from_spec(spec)
                        _sys.modules[_key] = module
                        spec.loader.exec_module(module)  # type: ignore[union-attr]
                    else:
                        fromlist = [class_name] if class_name else [""]
                        try:
                            module = __import__(module_path, fromlist=fromlist)
                        except ModuleNotFoundError:
                            # Fallback: resolve via importlib.resources for bundled
                            # packages (e.g. mas.library.standard installed in a different
                            # environment than the running agent-runtime).
                            module = _import_bundled_module(module_path)

                    if class_name:
                        tool_class = getattr(module, class_name)
                    else:
                        candidates = [
                            obj
                            for _, obj in _inspect.getmembers(module, _inspect.isclass)
                            if issubclass(obj, ToolContract)
                            and obj is not ToolContract
                            and obj.__module__ == module.__name__
                        ]
                        if not candidates:
                            raise ImportError(
                                f"No ToolContract subclass found in {module_path}."
                            )
                        tool_class = candidates[0]

                    instance = tool_class(**params)
                    self._tool_instances.append(instance)
                    if manifest_contract is not None:
                        if not hasattr(self, "_tool_contracts"):
                            self._tool_contracts = {}
                        self._tool_contracts[manifest_contract["name"]] = manifest_contract
                    # Best-effort name for the debug log: try on_collect_tools first
                    # (canonical pattern), fall back to get_name() (legacy pattern).
                    try:
                        _names = [t["name"] for t in instance.on_collect_tools()]
                    except Exception:
                        try:
                            _names = [instance.get_name()]
                        except Exception:
                            _names = [module_path]
                    logger.debug("Loaded tool(s) %s from %s", _names, module_path)
                except Exception as exc:
                    logger.error(
                        "Failed to load tool from %s: %s",
                        module_path, exc,
                        exc_info=True,
                    )

        def list_tools(self) -> List[Dict[str, Any]]:
            """Aggregate specs from all tool instances.

            Supports both the canonical pattern (on_collect_tools) and the
            legacy pattern (get_name / get_description / get_parameters_schema).

            When a YAML tool contract exists (``_tool_contracts``), its values
            are authoritative: they override whatever the Python class returns
            for ``name``, ``description``, and ``parameters``.
            """
            _contracts = getattr(self, "_tool_contracts", {})
            result: List[Dict[str, Any]] = []
            for t in self._tool_instances:
                try:
                    # Canonical pattern — preferred
                    specs = t.on_collect_tools()
                    if specs:
                        for spec in specs:
                            merged = dict(spec)
                            # YAML contract overrides Python class values
                            yaml_contract = _contracts.get(spec.get("name"))
                            if yaml_contract:
                                merged.update(yaml_contract)
                            result.append(merged)
                        continue
                except NotImplementedError:
                    pass
                except Exception:
                    logger.debug("Tool %s: on_collect_tools() failed", t, exc_info=True)
                # Legacy pattern fallback
                try:
                    legacy = {
                        "name": t.get_name(),
                        "description": t.get_description(),
                        "parameters": t.get_parameters_schema(),
                    }
                    merged = dict(legacy)
                    yaml_contract = _contracts.get(legacy["name"])
                    if yaml_contract:
                        merged.update(yaml_contract)
                    result.append(merged)
                except Exception as _e:
                    logger.warning("Tool %s failed to list itself: %s", t, _e)
            return result

        def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
            """Dispatch to the owning tool instance.

            Tries on_execute_tool (canonical) first, then falls back to
            execute() / call_tool() (legacy).
            """
            for t in self._tool_instances:
                try:
                    result = t.on_execute_tool(tool_name, arguments)
                    if result is not None:
                        return result
                except NotImplementedError:
                    pass
                except Exception:
                    logger.debug("Tool %s: on_execute_tool(%r) failed", t, tool_name, exc_info=True)
                # Legacy fallback: check if this instance owns the tool name
                try:
                    _legacy_name = t.get_name()
                except NotImplementedError:
                    # Tool uses only on_execute_tool/on_collect_tools API.
                    continue
                except Exception:
                    logger.debug("Tool %s: legacy get_name() failed", t, exc_info=True)
                    continue

                if _legacy_name != tool_name:
                    continue

                try:
                    return t.execute(**arguments)
                except NotImplementedError:
                    # Tool declares a legacy name but does not implement execute().
                    continue
                except Exception:
                    logger.debug("Tool %s: legacy execute(%r) failed", t, tool_name, exc_info=True)
            raise ValueError(f"Tool '{tool_name}' not found")

    return _SpecToolProvider(tools_spec, manifest_dir)


# ---------------------------------------------------------------------------
# Flavour resolution helpers (mirror mas-ctl/_runner.py logic)
# ---------------------------------------------------------------------------

def _find_workspace_root_flavour(name: str, above: Path) -> "Path | None":
    """Walk up from *above* to find ``flavours/<name>.yaml``.

    Checks each directory (including the git root) then stops at ``.git``
    or after 6 hops.  Names with slashes (e.g. ``autonomous/openclaw``)
    are normalised to hyphens for flat file-system lookup.
    """
    flat_name = name.replace("/", "-")
    current = above
    for _ in range(6):
        candidate = current / "flavours" / f"{flat_name}.yaml"
        if candidate.exists():
            return candidate
        if flat_name != name:
            # Also check original name (in case directory structure exists)
            alt = current / "flavours" / f"{name}.yaml"
            if alt.exists():
                return alt
        # Stop AFTER checking this directory (so the git root is included)
        if (current / ".git").exists() or current.parent == current:
            break
        current = current.parent
    return None


def _load_bundled_flavour(name: str) -> "Path | None":
    """Return the path to a flavour shipped inside a library package, or None.

    Search order:
    1. ``mas.library.openclaw`` (internal, OpenClaw-specific flavours)
    2. ``mas.library.standard`` (OSS, generic flavours)

    Names with slashes (e.g. ``autonomous/openclaw``) are normalised to
    hyphens (``autonomous-openclaw``) for flat file-system lookup.
    """
    import contextlib
    import importlib.resources

    flat_name = name.replace("/", "-")
    for package in ("mas.library.openclaw", "mas.library.standard"):
        try:
            resource = importlib.resources.files(package).joinpath("flavours", f"{flat_name}.yaml")
            with contextlib.ExitStack() as stack:
                path = stack.enter_context(importlib.resources.as_file(resource))
                if path.exists():
                    return path
        except Exception:
            continue
    return None


def _merge_manifest_local_infra(builder: "AgentBuilder", infra_files: list) -> None:
    """Merge infra manifests from the manifest directory into the builder's flavour.

    This handles the case where the flavour was resolved from a parent
    directory (e.g. workspace root) but the manifest has a local ``infra/``
    folder with ToolProvider definitions that must be picked up.
    """
    try:
        from mas.runtime.manifest.flavour_manifest import FlavourManifest
        from mas.runtime.manifest.infra_manifest import InfraManifest

        loaded = []
        for f in infra_files:
            try:
                loaded.append(InfraManifest.load(f))
                logger.debug("Manifest-local infra loaded: %s", f)
            except Exception as exc:
                logger.debug("Skipping %s (not infra): %s", f, exc)

        if not loaded:
            return

        fm = getattr(builder, "_flavour_manifest", None)
        if fm is None:
            fm = FlavourManifest(name="manifest-infra")
            builder._flavour_manifest = fm

        # Merge infra objects
        existing = getattr(fm, "infra", None)
        to_merge = ([existing] if existing else []) + loaded
        fm.infra = InfraManifest.merge(*to_merge) if len(to_merge) > 1 else to_merge[0]

        # Merge tool_providers from infra (infra defaults, flavour overrides)
        if fm.infra.tool_providers:
            merged_tp = dict(fm.infra.tool_providers)
            merged_tp.update(fm.tool_providers)
            fm.tool_providers = merged_tp
            logger.info(
                "Manifest-local infra tool_providers merged: %s",
                list(fm.infra.tool_providers.keys()),
            )
    except Exception as exc:
        logger.warning("Manifest-local infra merge failed: %s", exc)


class AgentBuilder:
    """
    Builder pattern for constructing agents from plugins.

    Plugins are registered on a base agent instance using the PluginRegistry.
    """
    
    def __init__(self, agent_id: str, overrides: Dict[str, Any] = None):
        self.agent_id = agent_id
        self._plugins: List[Type] = []
        self.config: Dict[str, Any] = {}
        self.overrides = overrides or {}
        # Per-agent runtime behavior settings, parsed from spec.behavior in from_manifest.
        # Keys:
        #   delegation_style (str, default "typed") — "typed" or "generic"
        self._behavior_spec: Dict[str, Any] = {}
        # Raw spec.context_manager dict from the agent manifest, used in build()
        # to wire the ConversationStrategy into ContextAssemblerPlugin.
        # None → default (StackConversation, max_messages=100).
        self._context_manager_spec: Optional[Dict[str, Any]] = None

    def with_component(self, module_path: str, class_name: str, params: Dict[str, Any] | None = None) -> "AgentBuilder":
        """Add a specific plugin class to the agent.
        
        Args:
            module_path: Import path
            class_name: Plugin class name
            params: Parameters for init
        """
        # Apply overrides if matching class_name
        if class_name in self.overrides:
            override = self.overrides[class_name]
            module_path = override.get("module", module_path)
            class_name = override.get("class_name", class_name)
            # Merge params with override params, override winning
            if "params" in override:
                 params = {**(params or {}), **override["params"]}
        
        module = __import__(module_path, fromlist=[class_name])
        plugin_class = getattr(module, class_name)
        plugin_instance = plugin_class(**(params or {}))
        self._plugins.append(plugin_instance)
        return self

    @classmethod
    def from_flavour(cls, agent_id: str, flavour_name: str) -> "AgentBuilder":
        """Create a builder initialized from a FlavourManifest YAML file.

        *flavour_name* must be a path to a ``flavour/v1`` YAML file
        (absolute or relative, with or without ``.yaml`` extension).

        If the path does not exist or is not a valid FlavourManifest,
        the method raises rather than silently falling back.
        """
        from pathlib import Path as _Path

        _p = _Path(flavour_name)
        if _p.suffix in (".yaml", ".yml", ".json") or _p.exists():
            from mas.runtime.manifest.flavour_manifest import FlavourManifest
            flavour_manifest = FlavourManifest.load(_p)
            logger.debug("Loaded FlavourManifest from file: %s", _p)
            builder = cls(agent_id)
            builder._flavour_manifest = flavour_manifest
            # Instantiate declarative plugins from spec.plugins
            for pdef in flavour_manifest.plugins:
                _mod = pdef.get("module_path")
                _cls = pdef.get("class_name")
                if _mod and _cls:
                    builder.with_component(
                        module_path=_mod,
                        class_name=_cls,
                        params=pdef.get("config"),
                    )
            return builder

        raise FileNotFoundError(
            f"Flavour file not found: {flavour_name}. "
            f"Expected a flavour/v1 YAML file at <manifest_dir>/flavours/{flavour_name}.yaml, "
            f"in a parent flavours/ directory, or bundled in mas-library-openclaw / mas-library-standard."
        )

    def with_capability(self, name: str, mock: bool = False) -> "AgentBuilder":
        """Add a capability by high-level name."""
        def _import(path: str, symbol: str) -> Type:
            module = __import__(path, fromlist=[symbol])
            return getattr(module, symbol)

        if name == "auth":
            plugin_cls = _import("mas.library.standard.plugins.core_plugins", "LocalAuthPlugin" if mock else "AuthPlugin")
            self._plugins.append(plugin_cls())
        elif name == "dspy":
            plugin_cls = _import("mas.library.standard.plugins.core_plugins", "LocalReasoningPlugin" if mock else "ReasoningPlugin")
            self._plugins.append(plugin_cls())
        elif name == "tools":
            plugin_cls = _import("mas.library.standard.plugins.core_plugins", "LocalToolsPlugin")
            self._plugins.append(plugin_cls())
        elif name == "planning":
            plugin_cls = _import("mas.library.standard.plugins.planning_plugin", "LocalPlanningPlugin" if mock else "PlanningPlugin")
            self._plugins.append(plugin_cls())

        return self

    @classmethod
    def from_manifest(cls, manifest_path: str, agent_id: str = None, flavour: str = None) -> "AgentBuilder":
        """Build an agent from a YAML/Markdown manifest file."""
        from pathlib import Path

        import yaml

        path = Path(manifest_path)
        
        # Directory support: Auto-detect manifest or OpenClaw workspace
        if path.is_dir():
            candidates = [
                path / "AGENT.md",
                path / "agent.md",
                path / "agent.yaml",
                path / "metadata/agent.md",
                path / "metadata/agent.yaml",
                # Fallback: Look for the first compatible file in metadata/ if it exists
                *(list((path / "metadata").glob("*.md")) if (path / "metadata").exists() else []),
                *(list(path.glob("*.md"))),
            ]
            
            found = False
            for c in candidates:
                if c.exists():
                    logger.info("Auto-detected manifest: %s", c)
                    path = c
                    found = True
                    break
            
            if not found:
                # --- OpenClaw workspace detection ---
                from mas.library.openclaw.oc_workspace_loader import (
                    is_openclaw_workspace,
                )
                if is_openclaw_workspace(path):
                    return cls._from_openclaw_workspace(path, agent_id=agent_id, flavour=flavour)
                raise FileNotFoundError(f"No manifest (AGENT.md, agent.yaml, etc.) found in {manifest_path}")

        if not path.exists():
            raise FileNotFoundError(f"Manifest not found: {path}")

        with open(path, "r") as f:
            content = f.read()
            
        # Support Markdown with YAML frontmatter (AGENT.md style)
        if path.suffix == ".md" and content.startswith("---"):
            try:
                # Extract content between first pair of ---
                parts = content.split("---", 2)
                if len(parts) >= 3:
                     # parts[0] is empty, parts[1] is frontmatter
                     config_str = parts[1]
                else:
                     config_str = content
                config = yaml.safe_load(config_str)
            except Exception:
                # Fallback
                config = yaml.safe_load(content)
        else:
            config = yaml.safe_load(content)

        if not isinstance(config, dict):
            raise ValueError(f"Invalid manifest format in {path}")

        # --- Solo Workflow unwrap ---
        # kind: Workflow wraps a single agent inside spec.agency.agents[0].
        # Flatten agent-level fields into spec so the rest of from_manifest
        # can read them at spec.* (existing builder logic).
        # agency.type is no longer required in the manifest — any kind: Workflow
        # handled by the builder is implicitly single-agent.
        if config.get("kind") == "Workflow":
            wf_spec = config.get("spec", {})
            agents = wf_spec.get("agents", [])
            if agents:
                solo = agents[0]
                # Promote agent-specific fields to spec level.
                _agent_keys = (
                    "role", "system_prompt", "models", "tools", "design_pattern",
                    "execution", "memory_policy", "communication", "ontologies",
                )
                for key in _agent_keys:
                    if key in solo and key not in wf_spec:
                        wf_spec[key] = solo[key]
                config["spec"] = wf_spec
                # Derive top-level name/id from orchestration.entry or agent.id.
                if not config.get("id") and not config.get("name"):
                    orch = wf_spec.get("orchestration", {})
                    entry = orch.get("entry") or solo.get("id")
                    if entry:
                        config["name"] = entry

        # Determine Agent ID
        _meta = config.get("metadata", {})
        aid = agent_id or config.get("id") or _meta.get("name") or config.get("name") or "manifest-agent"

        return cls._from_parsed_manifest(config, path.parent, aid, flavour)

    @classmethod
    def _from_parsed_manifest(
        cls,
        config: Dict[str, Any],
        manifest_dir: "Path",
        agent_id: str,
        flavour: str = None,
    ) -> "AgentBuilder":
        """Build from a pre-parsed manifest dict.

        All relative-path resolution uses *manifest_dir*.  Called by
        :meth:`from_manifest` (file-based) and directly by the CLI when
        overlays are merged in memory.
        """
        from pathlib import Path
        path_parent = Path(manifest_dir).resolve()

        # A thin ``path`` shim so the rest of the method can keep using
        # ``path.parent`` without changing every line.
        class _PathShim:
            parent = path_parent
        path = _PathShim()
        
        # Initialize Builder
        # Priority: CLI argument > Manifest > Default (local)
        _requested = flavour or config.get("flavour") or "local"

        # --- Proximity-based flavour file resolution ---
        # Resolution order (matches mas-ctl):
        #   1. <manifest_dir>/flavours/<name>.yaml  (per-project override)
        #   2. Walk up to workspace root looking for flavours/<name>.yaml
        #   3. mas.library.standard package (generic, bundled default)
        #   4. Built-in FLAVOURS registry (legacy named flavours)
        import os as _os
        _flavour_is_local = False  # True when flavour is at <manifest_dir>/flavours/
        if not _requested.endswith((".yaml", ".yml")) and not Path(_requested).is_absolute():
            # Normalise symbolic namespaced names (autonomous/openclaw -> autonomous-openclaw)
            _flat_name = _requested.replace("/", "-")
            _candidate = path.parent / "flavours" / f"{_flat_name}.yaml"
            if not _candidate.exists():
                # Also try the literal name (e.g. "local")
                _candidate = path.parent / "flavours" / f"{_requested}.yaml"
            if _candidate.exists():
                effective_flavour = str(_candidate)
                _flavour_is_local = True
                logger.info("Auto-discovered flavour file: %s", _candidate)
            else:
                # Walk up toward workspace root
                _ws_candidate = _find_workspace_root_flavour(_requested, path.parent.parent)
                if _ws_candidate:
                    effective_flavour = str(_ws_candidate)
                    logger.info("Workspace-root flavour: %s", _ws_candidate)
                else:
                    # Try bundled flavours (library-openclaw, library-standard)
                    _bundled = _load_bundled_flavour(_requested)
                    if _bundled:
                        effective_flavour = str(_bundled)
                        logger.debug("Bundled flavour: %s", _bundled)
                    else:
                        effective_flavour = _requested
        else:
            effective_flavour = _requested
        
        logger.debug("Applying flavour: %s", effective_flavour)
        builder = cls.from_flavour(agent_id, effective_flavour)

        # --- Manifest-local infra auto-discovery ---
        # When the flavour was loaded from a different directory (e.g.
        # workspace root), the flavour's own auto-discovery scanned its
        # own sibling ``infra/`` — which won't be the manifest's ``infra/``.
        # Merge any infra manifests from the manifest directory so that
        # project-local ToolProvider definitions are always picked up.
        # Skip when the flavour was already from <manifest_dir>/flavours/
        # (FlavourManifest.load already scanned <flavour_dir>/../infra/).
        _manifest_infra_dir = path.parent / "infra"
        if not _flavour_is_local and _manifest_infra_dir.is_dir():
            _local_infra_files = sorted(_manifest_infra_dir.glob("*.yaml"))
            if _local_infra_files:
                _merge_manifest_local_infra(builder, _local_infra_files)

        # Apply Configuration
        if "config" in config:
            builder.config.update(config["config"])
        
        # --- Models + Model Access (new format) ---
        spec = config.get("spec", {})
        if "models" in spec:
            # New format: spec.models (list of model specs)
            builder._model_specs = spec["models"]
            # Use first model as default for backward compat config keys
            first = spec["models"][0] if spec["models"] else {}
            builder.config.setdefault("llm_model", first.get("model", "gpt-4"))
            builder.config.setdefault("llm_temperature", first.get("temperature", 0.7))
            builder.config.setdefault("llm_max_tokens", first.get("max_tokens", 1500))
            builder.config.setdefault("llm_provider", first.get("provider", "openai"))
            builder.config.setdefault("model_id", first.get("id", "default"))
            logger.debug("Loaded %d model specs from manifest", len(spec['models']))
        elif "llm" in spec:
            # Old format: spec.llm (single model) — convert to model spec
            llm_spec = spec["llm"]
            builder._model_specs = [{
                "id": "default",
                "model": llm_spec.get("model", "gpt-4"),
                "provider": llm_spec.get("provider", "openai"),
                "temperature": llm_spec.get("temperature", 0.7),
                "max_tokens": llm_spec.get("max_tokens", 1500),
            }]
            builder.config["llm_model"] = llm_spec.get("model", "gpt-4")
            builder.config["llm_temperature"] = llm_spec.get("temperature", 0.7)
            builder.config["llm_max_tokens"] = llm_spec.get("max_tokens", 1500)
            builder.config["llm_provider"] = llm_spec.get("provider", "openai")
            builder.config["model_id"] = "default"
            logger.debug("Loaded LLM config (legacy): model=%s", llm_spec.get('model'))
        else:
            builder._model_specs = [{
                "id": "default",
                "model": _DEFAULT_MODEL,
                "provider": "openai",
                "temperature": 0.7,
                "max_tokens": 1500,
            }]
            builder.config.setdefault("llm_model", _DEFAULT_MODEL)
            builder.config.setdefault("llm_temperature", 0.7)
            builder.config.setdefault("llm_max_tokens", 1500)
            builder.config.setdefault("model_id", "default")
            logger.debug("Applied default model: %s", _DEFAULT_MODEL)

        # Load Plugins/Components
        for comp in config.get("components", []):
            builder.with_component(
                module_path=comp["module"],
                class_name=comp["class_name"],
                params=comp.get("params")
            )
            
        # Syntactic Sugar for built-in capabilities

        # 1. Skills — tool path (SkillPlugin)
        # spec.skills: list of semantic skill names → SkillPlugin exposes consult_skills tool.
        # Two sub-modes:
        #   a) skills_dir given → load all .md files from that directory (legacy)
        #   b) spec.skills is a list of names → resolve each by proximity search
        #      (manifest_dir/skills/ → mas.library.standard/skills/) — no skills_dir needed.
        _skills_dir_raw = spec.get("skills_dir") or config.get("skills_dir")
        _skills_include = spec.get("skills") or []
        _skill_params: Dict[str, Any] = {}

        if _skills_dir_raw:
            # Legacy: explicit directory
            _skills_dir_abs = str((manifest_dir / _skills_dir_raw).resolve())
            _skill_params["skills_dir"] = _skills_dir_abs
            if _skills_include:
                _skill_params["include_patterns"] = _skills_include
        elif _skills_include:
            # Semantic: resolve each name to a concrete file
            _resolved: Dict[str, str] = {}
            for _sk_name in _skills_include:
                _sk_path = _resolve_skill_file(_sk_name, manifest_dir)
                if _sk_path:
                    _stem = _sk_name.replace("-", "_")
                    _resolved[_stem] = str(_sk_path)
                    logger.debug("Resolved skill '%s' → %s", _sk_name, _sk_path)
                else:
                    logger.warning("Skill '%s' not found (searched %s/skills/ and mas.library.standard)", _sk_name, manifest_dir)
            if _resolved:
                _skill_params["skill_files"] = _resolved

        if _skill_params:
            builder.with_component(
                module_path="mas.library.standard.plugins.skills.plugin",
                class_name="SkillPlugin",
                params=_skill_params,
            )

        # 1b. Context Manager — context path (ContextFacetProvider)
        # spec.context_manager.skills: list of semantic skill names → auto-inject
        #     skill content into SYSTEM_SKILLS band via facets.
        # This is the OpenClaw-style alternative to the tool path above.
        # Both can be active simultaneously — they are independent plugins.
        _ctx_mgr = spec.get("context_manager") or {}
        # Store the conversation-history strategy spec (type + params) for build()
        if isinstance(_ctx_mgr, dict) and _ctx_mgr.get("type"):
            builder._context_manager_spec = {"type": _ctx_mgr["type"], "params": _ctx_mgr.get("params", {})}
        _ctx_mgr_skills = _ctx_mgr.get("skills") or []
        _ctx_mgr_facets: List[Any] = []  # ContextFacet objects

        if _ctx_mgr_skills:
            from mas.runtime.contracts.context_facet import skill_facets
            _ctx_resolved: Dict[str, str] = {}
            for _sk_name in _ctx_mgr_skills:
                _sk_path = _resolve_skill_file(_sk_name, manifest_dir)
                if _sk_path:
                    _stem = _sk_name.replace("-", "_")
                    _ctx_resolved[_stem] = str(_sk_path)
                    logger.debug("Context manager: resolved skill '%s' → %s", _sk_name, _sk_path)
                else:
                    logger.warning("Context manager: skill '%s' not found", _sk_name)
            if _ctx_resolved:
                _ctx_mgr_facets.extend(skill_facets(_ctx_resolved))

        if _ctx_mgr_facets:
            from mas.library.standard.plugins.context.facet_provider import ContextFacetProvider
            builder._plugins.append(ContextFacetProvider(
                facets=_ctx_mgr_facets,
                manifest_dir=str(manifest_dir),
            ))

        # 2. Memory (declarative)
        # spec.memory: "semantic" | ["semantic"] — resolved to plugin bundle.
        _memory_spec = spec.get("memory")
        _memory_params = spec.get("memory_params") or {}
        if _memory_spec:
            _memory_names = [_memory_spec] if isinstance(_memory_spec, str) else list(_memory_spec)
            _resolve_memory_plugins(builder, _memory_names, _memory_params)

        # 3. Agent Card (Metadata/Governance)
        card_path = Path(config.get("agent_card_path") or path.parent / "metadata/card.yaml")
        if card_path.exists():
             builder.with_component(
                 module_path="mas.runtime.agent_card_plugin",
                 class_name="AgentCardPlugin",
                 params={"card_path": str(card_path)}
             )
        
        # 3. OASF (Standard Specification)
        oasf_path = Path(config.get("oasf_path") or path.parent / "metadata/oasf.yaml")
        if oasf_path.exists():
             builder.with_component(
                 module_path="mas.runtime.oasf_plugin",
                 class_name="OASFPlugin",
                 params={"oasf_path": str(oasf_path)}
             )
        
        # 4. Design Pattern (default: ReAct when omitted)
        if "spec" in config:
            _spec = config["spec"]
            dp_spec = _spec.get("design_pattern") or {
                "type": _DEFAULT_DP,
                "params": {"max_steps": 10},
            }
            if not _spec.get("design_pattern"):
                _spec["design_pattern"] = dp_spec
            dp_type = dp_spec.get("type") or _DEFAULT_DP
            dp_params = dp_spec.get("params", {})
            
            # W2: inject objective / success_condition from spec into DP params
            for _field in ("objective", "success_condition"):
                if _field not in dp_params and _field in spec:
                    dp_params[_field] = spec[_field]
            
            if dp_type:
                # Use DPFactory to instantiate design pattern
                from mas.runtime.contracts.dp_factory import DPFactory
                try:
                    # External plugin: load from plugin_path before creating
                    plugin_path = dp_spec.get("plugin_path")
                    if plugin_path:
                        resolved = (path.parent / plugin_path).resolve()
                        logger.warning(
                            "\u26a0 Loading external design pattern plugin '%s' "
                            "from %s. External plugins are NOT production-tested.",
                            dp_type, resolved,
                        )
                        DPFactory.register_from_path(resolved, dp_type)
                    dp_instance = DPFactory.create(dp_type, **dp_params)
                    builder._plugins.append(dp_instance)
                    logger.debug("Loaded design pattern: %s with params %s", dp_type, dp_params)
                except Exception as e:
                    logger.error(
                        "Failed to load design pattern %s: %s",
                        dp_type, e,
                        exc_info=True,
                    )
        
        # 5. Context assembly
        spec = config.get("spec", {}) if "spec" in config else {}
        _context = spec.get("context")

        if isinstance(_context, dict):
            # ── New format: spec.context as key-value dict ──
            # Replaces spec.role.instructions + spec.intent entirely —
            # intent and role are sections inside spec.context.
            from mas.library.standard.plugins.context.default import DefaultContextPlugin
            _ctx_plugin = DefaultContextPlugin(
                sections=_context,
                manifest_dir=str(path.parent),
            )
            builder._plugins.append(_ctx_plugin)
            logger.debug(
                "DefaultContextPlugin: %d section(s) from spec.context",
                len(_context),
            )
        else:
            # ── Legacy formats ──

            # 5a. spec.role.instructions / spec.system_prompt → RoleInstructionsProvider
            _role = spec.get("role") or {} if isinstance(spec.get("role"), dict) else {}
            role_instructions = _role.get("instructions", "") if isinstance(_role, dict) else ""
            instructions_ref = _role.get("instructions_ref") if isinstance(_role, dict) else None
            if spec and ("system_prompt" in spec or role_instructions or instructions_ref):
                prompt_provider = ManifestPromptProvider(config, path.parent)
                builder._plugins.append(prompt_provider)
                logger.debug("Loaded ManifestPromptProvider from manifest (dir=%s)", path.parent)

                from mas.library.standard.plugins.role_instructions_provider import RoleInstructionsProvider
                role_ctx = RoleInstructionsProvider(prompt_provider=prompt_provider, pinned=True)
                builder._plugins.append(role_ctx)
                logger.debug("Loaded RoleInstructionsProvider (bridges prompt → context)")

            # 5b. spec.context[] (list) → ContextFacetProvider (can coexist with 5a)
            if isinstance(_context, list) and _context:
                from mas.library.standard.plugins.context.facet_provider import ContextFacetProvider
                from mas.runtime.contracts.context_facet import (
                    ContextFacet,
                    InlineSource,
                    parse_facets_from_manifest,
                )
                _facets = parse_facets_from_manifest(_context)
                if _facets:
                    _facet_provider = ContextFacetProvider(
                        facets=_facets,
                        manifest_dir=str(path.parent),
                    )
                    builder._plugins.append(_facet_provider)
                    logger.debug(
                        "ContextFacetProvider: loaded %d facet(s) from spec.context[]",
                        len(_facets),
                    )

        # 5c. FewShotPlugin — resolve spec.examples[] (inline, file ref, bundle:// ref)
        _examples_raw = spec.get("examples") or []
        if _examples_raw:
            from mas.library.standard.plugins.few_shot_plugin import FewShotPlugin
            from mas.runtime.manifest.bundle_loader import resolve_example_entry
            _resolved: List[Dict[str, Any]] = []
            for _ex in _examples_raw:
                try:
                    _resolved.extend(resolve_example_entry(_ex, path.parent))
                except Exception as _ex_err:
                    logger.warning(
                        "spec.examples: failed to resolve entry %s — %s",
                        _ex, _ex_err,
                    )
            if _resolved:
                builder._plugins.append(FewShotPlugin(_resolved))
                logger.debug(
                    "FewShotPlugin: loaded %d example(s) from spec.examples",
                    len(_resolved),
                )

        # 6. Tools (if specified in spec.tools)
        if "spec" in config and "tools" in config.get("spec", {}):
            tools_spec = config["spec"]["tools"]
            if tools_spec:
                # Separate semantic tool names (strings) from legacy dict specs
                _string_tools = [t for t in tools_spec if isinstance(t, str)]
                _dict_tools = [t for t in tools_spec if isinstance(t, dict)]

                # Resolve semantic tool names via flavour tool_providers
                if _string_tools:
                    _fm = getattr(builder, "_flavour_manifest", None)
                    _providers = getattr(_fm, "tool_providers", {}) if _fm else {}
                    _resolved_dicts: List[Dict[str, Any]] = []
                    for _tname in _string_tools:
                        _tp = _providers.get(_tname)
                        if not _tp:
                            # Fallback: standard library tools (hyphen-normalized)
                            from mas.runtime.tools import resolve_standard_tool
                            _std = resolve_standard_tool(_tname)
                            if _std:
                                _tp = _std
                                logger.debug(
                                    "Resolved tool '%s' from standard library → %s",
                                    _tname, _std["module"],
                                )
                        if _tp:
                            # Discover companion tool contract YAML
                            _contract = _resolve_tool_contract(
                                _tname, _tp, path.parent,
                            )
                            # tool_provider entry → convert to legacy dict format
                            _resolved_dicts.append({
                                "module_path": _tp.get("module"),
                                "class_name": _tp.get("class_name"),
                                "params": _tp.get("params", {}),
                                "_tool_contract": _contract,
                            })
                            logger.debug(
                                "Resolved tool '%s' → %s%s",
                                _tname, _tp.get("module"),
                                " (with YAML contract)" if _contract else "",
                            )
                        else:
                            logger.warning(
                                "Tool '%s' not found in tool_providers or standard library — skipped",
                                _tname,
                            )
                    if _resolved_dicts:
                        _dict_tools.extend(_resolved_dicts)

                if _dict_tools:
                    tool_provider = _build_manifest_tool_provider(_dict_tools, path.parent)
                    builder._plugins.append(tool_provider)
                    logger.debug("Loaded %d tools from manifest", len(_dict_tools))

        # 7. Declarative plugins from spec.plugins
        #    Each entry: {name?, module_path, class_name, config?, priority?, enabled?}
        #    Also accepts OpenClaw-style: {type: "module.path:ClassName", params: {...}}
        #    Entries with enabled: false are skipped.
        import importlib as _importlib
        for _pdef in (spec.get("plugins") or []):
            if not _pdef.get("enabled", True):
                continue
            _p_mod_path = _pdef.get("module_path")
            _p_cls_name = _pdef.get("class_name")
            # Normalize OpenClaw-style "type: module:ClassName" + "params: {}" format
            if (not _p_mod_path or not _p_cls_name) and _pdef.get("type"):
                _type_str = _pdef["type"]
                if ":" in _type_str:
                    _p_mod_path, _p_cls_name = _type_str.rsplit(":", 1)
                    # "params" maps to "config" in the standard format
                    if not _pdef.get("config") and _pdef.get("params"):
                        _pdef = dict(_pdef)
                        _pdef["config"] = _pdef.get("params", {})
            if not _p_mod_path or not _p_cls_name:
                logger.warning(
                    "spec.plugins entry missing module_path/class_name — skipped: %s",
                    _pdef,
                )
                continue
            try:
                _p_mod = _importlib.import_module(_p_mod_path)
                _p_cls = getattr(_p_mod, _p_cls_name)
                _p_inst = _p_cls(**((_pdef.get("config")) or {}))
                builder._plugins.append(_p_inst)
                logger.debug(
                    "Loaded plugin '%s' from spec.plugins (%s.%s)",
                    _pdef.get("name") or _p_cls_name, _p_mod_path, _p_cls_name,
                )
            except Exception as _p_exc:
                logger.error(
                    "Failed to load plugin '%s' (%s.%s): %s",
                    _pdef.get("name") or _p_cls_name, _p_mod_path, _p_cls_name, _p_exc,
                )

        # Persist spec.behavior so build() can configure system tools per-agent.
        # spec is the last value assigned above; it may be {} for manifests without a spec.
        builder._behavior_spec = spec.get("behavior", {}) if isinstance(spec, dict) else {}
        logger.debug(
            "[%s] spec.behavior: %s",
            builder.agent_id, builder._behavior_spec or "(default)",
        )

        # 8. Post-wiring: connect memory backend to consumers (context
        #    plugins, tool instances) now that everything is registered.
        _wire_memory_backend(builder)

        # 9. Memory seed: pre-populate memory with declarative seed items.
        #    spec.memory_seed: [{source, content, metadata?}, ...]
        _seed_items = spec.get("memory_seed")
        if _seed_items:
            _seed_memory(builder, _seed_items)

        return builder

    @classmethod
    def _from_openclaw_workspace(
        cls,
        workspace_dir: "Path",
        agent_id: str = None,
        flavour: str = None,
    ) -> "AgentBuilder":
        """Build an agent from an OpenClaw workspace directory.

        Synthesizes a MAS-equivalent manifest from the workspace files and
        forces the ``autonomous/openclaw`` flavour (unless overridden).

        The resulting builder produces the same runtime structures as
        ``from_manifest()`` with a YAML manifest containing equivalent
        ``spec.role.instructions``.
        """
        from pathlib import Path

        from mas.library.openclaw.oc_workspace_loader import load_workspace_manifest

        manifest, resolved_id, workspace = load_workspace_manifest(
            workspace_dir, agent_id=agent_id,
        )

        # Allow flavour override, but default to autonomous/openclaw
        effective_flavour = flavour or manifest.get("flavour", "autonomous/openclaw")

        logger.info(
            "Building from OpenClaw workspace: %s (agent=%s, flavour=%s)",
            workspace_dir, resolved_id, effective_flavour,
        )

        # Resolve the flavour YAML file (bundled or walk-up)
        _flavour_path = _load_bundled_flavour(effective_flavour)
        if _flavour_path is None:
            raise FileNotFoundError(
                f"Flavour '{effective_flavour}' not found in mas-library-standard bundled flavours. "
                f"Expected a flavour/v1 YAML file."
            )
        builder = cls.from_flavour(resolved_id, str(_flavour_path))

        # --- ContextFacetProvider with OpenClaw-mapped facets ---
        # Maps IDENTITY.md → identity facet, AGENTS.md → agents facet, etc.
        # Also adds inline role.instructions as the identity facet if present.
        from mas.library.standard.plugins.context.facet_provider import ContextFacetProvider
        from mas.runtime.contracts.context_facet import (
            ContextFacet,
            InlineSource,
            openclaw_facets,
        )

        facets = openclaw_facets()

        # If IDENTITY.md was read as spec.role.instructions, also register
        # ManifestPromptProvider for backward compat (legacy code that calls
        # fetch_prompt directly).
        spec = manifest.get("spec", {})
        role = spec.get("role") or {}
        if role.get("instructions"):
            prompt_provider = ManifestPromptProvider(manifest, workspace_dir)
            builder._plugins.append(prompt_provider)

        facet_provider = ContextFacetProvider(
            facets=facets,
            workspace=workspace,
            agent_id=resolved_id,
            manifest_dir=str(workspace_dir),
        )
        builder._plugins.append(facet_provider)
        logger.debug(
            "OC workspace: ContextFacetProvider with %d facet(s)",
            len(facets),
        )

        # --- Wire FileSessionStore with the workspace ---
        # The flavour already registers FileSessionStore with default state_dir.
        # Replace it so sessions go to the OC workspace directory instead of ~/.mas.
        _replaced = False
        for i, p in enumerate(builder._plugins):
            cls_name = type(p).__name__
            if cls_name == "FileSessionStore":
                from mas.library.openclaw.oc_mem_session_store import FileSessionStore
                builder._plugins[i] = FileSessionStore(
                    state_dir=str(workspace_dir),
                    auto_save=True,
                    auto_load=True,
                    workspace=workspace,
                )
                _replaced = True
                logger.debug("OC workspace: replaced FileSessionStore with workspace-rooted instance")
                break

        if not _replaced:
            logger.debug("OC workspace: no FileSessionStore found in flavour plugins to replace")

        # Store workspace reference and source metadata on the builder
        builder._oc_workspace = workspace
        builder._oc_manifest = manifest
        builder._model_specs = []
        builder._behavior_spec = {}

        return builder

    def build(self) -> "AgentRuntime":
        """Construct the agent and register plugins."""
        import tempfile
        from pathlib import Path

        from mas.library.standard.plugins.tools.delegate import DelegateTaskTool
        from mas.runtime.contracts.model_contract import ModelSpec
        from mas.runtime.control import FileBasedControlPlane
        from mas.runtime.runtime import AgentRuntime
        
        # Create a unique temp directory per build() call so concurrent builds
        # of the same agent_id do not share or overwrite each other's events.
        temp_dir = Path(tempfile.mkdtemp(prefix=f"agent_runtime_{self.agent_id}_"))

        recorder = PluginFactory.create(
            "mas.plugin.observability.recorder",
            output_path=temp_dir / "events.jsonl",
        )
        middleware = PluginFactory.create("mas.plugin.observability.middleware", handlers=[])
        control = FileBasedControlPlane(run_dir=None)
        
        config = self.config.copy()
        
        agent = AgentRuntime(
            agent_id=self.agent_id, 
            config=config,
            recorder=recorder,
            middleware=middleware,
            control=control,
            is_entry_agent=True
        )

        # --- Populate model registry from spec.models ---
        # Apply infra model name mappings (e.g. gpt-4o → azure/gpt-4o) so
        # canonical names in agent manifests resolve to provider-prefixed
        # names expected by the proxy.
        model_specs = getattr(self, "_model_specs", [])
        flavour = getattr(self, "_flavour_manifest", None)
        _infra = getattr(flavour, "infra", None) if flavour else None
        _map_model = _infra.models.resolve if _infra else (lambda m: m)
        def _default_llm_model() -> str:
            if flavour is not None and flavour.has_llm and flavour.llm.model:
                return str(flavour.llm.model)
            return resolve_default_model()

        for ms in model_specs:
            _raw_model = ms.get("model") or _default_llm_model()
            spec = ModelSpec(
                id=ms.get("id", "default"),
                model=_map_model(_raw_model),
                provider=ms.get("provider", "openai"),
                temperature=ms.get("temperature", 0.7),
                max_tokens=ms.get("max_tokens", 1500),
                modalities=list(ms.get("modalities") or ["text"]),
                supports_tool_calling=bool(ms.get("supports_tool_calling", False)),
                supports_streaming=bool(ms.get("supports_streaming", False)),
                supports_realtime=bool(ms.get("supports_realtime", False)),
                context_window=ms.get("context_window"),
                metadata=dict(ms.get("metadata") or {}),
            )
            agent._models[spec.id] = spec

        # Also map the flat config key in case the flavour path doesn't overwrite it.
        # NOTE: a second mapping pass runs AFTER the provider/flavour blocks below
        # to catch values they set into config["llm_model"].
        if _infra and config.get("llm_model"):
            config["llm_model"] = _map_model(config["llm_model"])

        # --- LLM plugin from FlavourManifest (mirrors MasRuntime._build_agents resolution) ---
        # Resolution order:
        #   a) flavour.mocking.enabled       → MockModelAccess
        #   b) flavour.providers (non-empty) → best available provider
        #   c) flavour.llm.model             → OpenAIModelAccess with flavour params
        #   d) config["llm_model"]           → OpenAIModelAccess with per-agent params
        #   e) nothing                       → no LLM plugin registered (handled by agent)
        import os as _os
        _llm_registered = False
        if flavour is not None and flavour.use_mock:
            from mas.library.standard.plugins.llm.mock import MockModelAccess
            agent.register_plugin(MockModelAccess(), name="mock_llm", priority=100)
            _llm_registered = True
            logger.debug("LLM: mock (flavour=%s)", flavour.name)
        elif flavour is not None and (prov := flavour.select_provider("llm")):
            from mas.library.standard.plugins.llm.openai import OpenAIModelAccess
            api_key = _os.getenv(prov.api_key_env, "") if prov.api_key_env else ""
            if not api_key:
                raise RuntimeError(_missing_api_key_message(prov.api_key_env))
            agent.register_plugin(
                OpenAIModelAccess(api_base=prov.api_base, api_key=api_key),
                name="openai_llm", priority=100,
            )
            # Agent manifest model (already mapped) takes priority over provider default.
            if not config.get("llm_model"):
                config["llm_model"] = prov.llm_model or _default_llm_model()
            config["llm_api_base"] = prov.api_base
            config["llm_temperature"] = flavour.llm.temperature
            config["llm_max_tokens"] = flavour.llm.max_tokens
            _llm_registered = True
            logger.debug("LLM: %s @ %s (provider=%s flavour=%s)", prov.llm_model, prov.api_base, prov.id, flavour.name)
        elif flavour is not None and flavour.has_llm:
            from mas.library.standard.plugins.llm.openai import OpenAIModelAccess
            api_key = _os.getenv(flavour.llm.api_key_env, "")
            if not api_key:
                raise RuntimeError(_missing_api_key_message(flavour.llm.api_key_env))
            agent.register_plugin(
                OpenAIModelAccess(api_base=flavour.llm.api_base, api_key=api_key),
                name="openai_llm", priority=100,
            )
            # Agent manifest model (already mapped) takes priority over flavour default.
            if not config.get("llm_model"):
                config["llm_model"] = flavour.llm.model or _default_llm_model()
            config["llm_api_base"] = flavour.llm.api_base
            config["llm_temperature"] = flavour.llm.temperature
            config["llm_max_tokens"] = flavour.llm.max_tokens
            _llm_registered = True
            logger.debug("LLM: %s @ %s (flavour=%s)", flavour.llm.model, flavour.llm.api_base, flavour.name)
        elif config.get("llm_model"):
            from mas.library.standard.plugins.llm.openai import OpenAIModelAccess
            agent.register_plugin(
                OpenAIModelAccess(api_base=config.get("llm_api_base")),
                name="openai_llm", priority=100,
            )
            _llm_registered = True
            logger.debug("LLM: %s (from agent config)", config["llm_model"])

        # Second-pass mapping: the provider/flavour blocks above may have set
        # config["llm_model"] to an unmapped canonical name (e.g. "gpt-4o-mini"
        # from the flavour default).  Apply infra mappings so the flat config
        # always contains the provider-prefixed name sent to the proxy.
        if _infra and config.get("llm_model"):
            config["llm_model"] = _map_model(config["llm_model"])

        if not _llm_registered:
            logger.debug(
                "No LLM plugin registered via flavour or config — "
                "agent will rely on any plugin provided in the manifest."
            )

        # --- Per-agent behavior from spec.behavior ---
        # Parsed in from_manifest and stored in self._behavior_spec.
        # Safe fallback to {} when the agent is built programmatically (no manifest).
        _beh = getattr(self, "_behavior_spec", {})
        # delegation_style: "typed" (default) = use delegate_to_<id> tools via DelegationContract
        #                   "generic"         = also register GenericDelegationPlugin
        #   Note: typed tools are registered by MasRuntime (not here) when building the topology.
        #   "generic" adds the GenericDelegationPlugin ON TOP for standalone / dynamic routing.
        _delegation_style: str = str(_beh.get("delegation_style", "typed")).lower()

        # --- Register built-in system tools ---
        # DelegateTaskTool is always available — agents that don't delegate simply never call it.
        # send_to_caller and send_to_user are opt-in: declare them in the agent manifest under
        # spec.tools[] if the agent needs to signal termination explicitly. The runtime will
        # handle result propagation automatically at the end of the DP loop regardless.
        agent.register_plugin(DelegateTaskTool(), name="tool_delegate")

        if _delegation_style == "generic":
            from mas.library.standard.plugins.tools.generic_delegation import GenericDelegationPlugin
            agent.register_plugin(GenericDelegationPlugin(), name="tool_generic_delegation")
            logger.info(
                "[%s] spec.behavior.delegation_style=generic — GenericDelegationPlugin registered. "
                "NOTE: LLM can specify any agent_id string; no static validation. "
                "Prefer typed delegation (delegate_to_<id>) for production MAS.",
                self.agent_id,
            )

        # --- Register user-provided plugins ---
        for plugin in self._plugins:
            agent.register_plugin(plugin)

        # --- S4: Ensure ContextAssemblerPlugin when ContextContract plugins exist ---
        from mas.runtime.contracts.context_contract import ContextContract
        _has_assembler = any(
            type(p).__name__ == "ContextAssemblerPlugin"
            for p in self._plugins
        )
        _has_context_providers = any(
            isinstance(p, ContextContract)
            for p in self._plugins
        )
        if _has_context_providers and not _has_assembler:
            from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
            from mas.runtime.contracts.cm_factory import CMFactory
            _cm_spec = self._context_manager_spec
            _conv_strategy = CMFactory.create(
                name=_cm_spec.get("type"),
                params=_cm_spec.get("params", {}),
            ) if _cm_spec else None
            agent.register_plugin(ContextAssemblerPlugin(conversation_strategy=_conv_strategy))
            logger.debug("S4: auto-registered ContextAssemblerPlugin (conv_strategy=%s)", type(_conv_strategy).__name__ if _conv_strategy else "default")

        # --- S5: Ensure session persistence by default ---
        # If no session store plugin is in the plugin list, add FileSessionStore
        # so that demo and local runs persist session state across restarts.
        _has_session_store = any(
            type(p).__name__ in ("FileSessionStore", "InMemorySessionStore")
            for p in self._plugins
        )
        if not _has_session_store:
            try:
                from mas.library.openclaw.oc_mem_session_store import FileSessionStore
                state_dir = temp_dir / "sessions"
                agent.register_plugin(
                    FileSessionStore(state_dir=str(state_dir), auto_save=True, auto_load=True),
                    name="default_session_store",
                )
                logger.debug("S5: auto-registered FileSessionStore at %s", state_dir)
            except ImportError:
                pass

        # --- S6: Ensure NativeObservabilityPlugin for full event traces ---
        _has_obs = any(
            type(p).__name__ in ("NativeObservabilityPlugin", "ObservabilityPlugin")
            for p in self._plugins
        )
        if not _has_obs:
            from mas.library.standard.plugins.observability.native.plugin import NativeObservabilityPlugin
            _obs = NativeObservabilityPlugin(recorder=recorder)
            agent.register_plugin(
                _obs,
                name="observability",
                priority=getattr(_obs, "priority", 9000),
            )
            logger.debug("S6: auto-registered NativeObservabilityPlugin")

        from mas.runtime.execution.phases import RuntimePhase
        agent.phase = RuntimePhase.READY
        return agent

"""MAS Command-Line Interface.

Provides a unified CLI for:
1. Running local declarative agents (via 'run-agent')
2. Interacting with remote controllers (via 'submit', 'status', etc.)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import find_dotenv, load_dotenv

logger = logging.getLogger(__name__)

# Use local imports for runtime building
try:
    from .assembly.builder import AgentBuilder
except ImportError:
    pass # Will fail if run outside package context without install, handled in run_agent


def format_timestamp(ts: Optional[float]) -> str:
    if not ts: return "N/A"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _build_cli_overlay(args) -> Optional[dict]:
    """Build an overlay dict from CLI inline flags (--tool, --skill, etc.).

    Returns None if no inline flags were provided.
    """
    tools = getattr(args, "tool", []) or []
    skills = getattr(args, "skill", []) or []
    memory = getattr(args, "memory", None)
    plugins = getattr(args, "plugin", []) or []
    set_values = getattr(args, "set_values", []) or []

    if not any([tools, skills, memory, plugins, set_values]):
        return None

    spec: dict = {}

    if tools:
        spec["tools"] = tools
    if skills:
        spec["skills"] = skills
    if memory:
        spec["memory"] = memory
    if plugins:
        plugin_list = []
        for p in plugins:
            if ":" not in p:
                logger.error("--plugin must be module_path:ClassName, got '%s'", p)
                sys.exit(1)
            mod, cls = p.rsplit(":", 1)
            plugin_list.append({"module_path": mod, "class_name": cls})
        spec["plugins"] = plugin_list
    if set_values:
        context = {}
        for kv in set_values:
            if "=" not in kv:
                logger.error("--set must be KEY=VALUE, got '%s'", kv)
                sys.exit(1)
            key, value = kv.split("=", 1)
            context[key] = value
        spec["context"] = context

    return {"spec": spec}


def _discover_user_infra_config() -> Optional[str]:
    """Discover user-level default infra via ~/.mas/config.yaml.
    
    Returns:
        Infra reference string (library:bundle-id or file path), or None.
    """
    from mas.runtime.user_config import get_user_config
    
    user_config = get_user_config()
    
    # If user config specifies a default_infra bundle reference, use it
    if user_config.default_infra:
        logger.debug("Using default_infra from user config: %s", user_config.default_infra)
        return user_config.default_infra
    
    return None


def _merge_cli_infra_refs(builder: Any, refs: list, manifest_path: Path) -> None:
    """Merge CLI/workspace --infra-ref values into the builder's flavour."""
    try:
        from mas.runtime.manifest.flavour_manifest import (
            FlavourManifest,
            resolve_infra_ref_to_manifest as _resolve,
        )
        from mas.runtime.manifest.infra_manifest import InfraManifest

        loaded = []
        for ref in refs:
            try:
                loaded.append(_resolve(ref, manifest_path))
                logger.debug("CLI infra_ref loaded: %s", ref)
            except Exception as exc:
                raise RuntimeError(f"infra_ref '{ref}' failed: {exc}") from exc

        if not loaded:
            return

        fm = getattr(builder, "_flavour_manifest", None)
        if fm is None:
            fm = FlavourManifest(name="cli-infra")
            builder._flavour_manifest = fm

        existing = getattr(fm, "infra", None)
        to_merge = ([existing] if existing else []) + loaded
        fm.infra = InfraManifest.merge(*to_merge) if len(to_merge) > 1 else to_merge[0]

        infra = fm.infra
        if not fm.llm.api_base and infra.proxy.api_base:
            fm.llm.api_base = infra.proxy.api_base
        if fm.llm.api_key_env == "OPENAI_API_KEY" and infra.proxy.api_key_env:
            fm.llm.api_key_env = infra.proxy.api_key_env
        if not fm.llm.model:
            from mas.runtime.agent_defaults import resolve_default_model

            fm.llm.model = resolve_default_model()

        # Merge tool_providers from infra (infra defaults, flavour overrides)
        if infra.tool_providers:
            merged_tp = dict(infra.tool_providers)
            merged_tp.update(fm.tool_providers)
            fm.tool_providers = merged_tp

        logger.info("CLI infra_refs merged: %s", refs)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"CLI infra_refs merge failed: {exc}") from exc


async def run_agent_loop(
    manifest_path: Optional[str] = None,
    flavour: Optional[str] = None,
    interactive: bool = False,
    record: Optional[str] = None,
    overlay_path: Optional[str] = None,
    query: Optional[list] = None,
    cli_overlay: Optional[dict] = None,
    infra_refs: Optional[list] = None,
):
    """Run a local agent loop from manifest."""
    try:
        from mas.runtime.assembly.builder import AgentBuilder
        from mas.runtime.overlay import merge_overlay
    except ImportError:
        print("Error: mas.runtime not installed or found.")
        sys.exit(1)

    # Build manifest dict (either from file or default)
    if manifest_path is None:
        logger.info("Using default agent (no manifest provided)")
        current_manifest = {
            "apiVersion": "oasf.mas/v1alpha1",
            "kind": "Agent",
            "metadata": {"name": "default"},
            "flavour": "mock",
            "spec": {
                "role": {
                    "instructions": "You are a helpful AI assistant."
                },
                "design_pattern": {"type": "react"},
            },
        }
        # Use current directory as base_path for default agent
        base_path = Path.cwd()
        # For infra_ref resolution, we need a file path (the resolver expects .parent to yield the base dir)
        manifest_file_for_resolution = base_path / "manifest.yaml"  # fictive path
    else:
        manifest_file_for_resolution = Path(manifest_path)
        if not manifest_file_for_resolution.exists():
            logger.error("Manifest not found at %s", manifest_file_for_resolution)
            sys.exit(1)
        
        import yaml
        with open(manifest_file_for_resolution) as f:
            current_manifest = yaml.safe_load(f)
        base_path = manifest_file_for_resolution.parent

    logger.debug("Building agent from manifest...")
    
    # Apply file-based overlays
    overlay_paths = overlay_path if isinstance(overlay_path, list) else ([overlay_path] if overlay_path else [])
    for ov_path_str in overlay_paths:
        import yaml
        overlay_file = Path(ov_path_str)
        if not overlay_file.exists():
            logger.error("Overlay not found at %s", overlay_file)
            sys.exit(1)
        logger.debug("Applying overlay: %s", overlay_file.name)
        with open(overlay_file) as f:
            overlay_manifest = yaml.safe_load(f)
        current_manifest = merge_overlay(current_manifest, overlay_manifest)

    # Apply CLI inline overlay (--tool, --skill, --plugin, --memory, --set)
    if cli_overlay:
        logger.debug("Applying CLI inline overlay: %s", cli_overlay)
        current_manifest = merge_overlay(current_manifest, cli_overlay)

    # Build directly from the merged dict — no temp files
    _meta = current_manifest.get("metadata", {})
    aid = current_manifest.get("id") or _meta.get("name") or current_manifest.get("name") or "manifest-agent"
    builder = AgentBuilder._from_parsed_manifest(
        current_manifest, base_path, aid, flavour=flavour,
    )

    # Auto-discover user-level infra config if no --infra-ref provided.
    # Skip for mock flavour — offline runs must not require API keys.
    _manifest_flavour = (
        flavour
        or current_manifest.get("flavour")
        or current_manifest.get("spec", {}).get("flavour")
        or "local"
    )
    _use_mock = str(_manifest_flavour).replace("/", "-") in {"mock", "mock.yaml"}
    if not infra_refs and not _use_mock:
        user_infra = _discover_user_infra_config()
        if user_infra:
            logger.info("Using user-level default infra: %s", user_infra)
            infra_refs = [user_infra]
    
    # Merge CLI/workspace infra_refs into the builder's flavour manifest.
    if infra_refs:
        _merge_cli_infra_refs(builder, infra_refs, manifest_file_for_resolution)
    
    agent = builder.build()
    
    logger.debug("Agent ready: %s with %d plugins", agent.agent_id, len(agent.plugins.get_plugins()))
    logger.debug("Plugins: %s", [p.instance.__class__.__name__ for p in agent.plugins.get_plugins()])
    
    if interactive and not query:
        await run_interactive_session(agent, record)
    elif query and len(query) > 1:
        # Multi-turn scripted conversation: same session, sequential turns
        await run_scripted_session(agent, queries=query, record=record)
    else:
        # Single-shot mode: read from stdin, process, output result
            await run_single_shot(agent, query=query[0] if query else None)


async def run_scripted_session(
    agent: Any,
    queries: list,
    record: Optional[str] = None,
):
    """Run multiple -q queries as a multi-turn conversation."""
    import datetime

    from mas.library.standard.plugins.surface.cli import CLISurfaceAdapter

    session_id = f"cli:{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    recorded_items: list = []
    question_num = 0

    def _handler(task: dict) -> dict:
        nonlocal question_num
        question_num += 1
        start = time.time()
        result = agent.handle_task(task)
        elapsed = time.time() - start
        content = result.get("response", result.get("content", str(result)))
        if record:
            recorded_items.append({
                "id": f"q{question_num:03d}",
                "question": task.get("prompt", ""),
                "response": content,
                "latency_ms": int(elapsed * 1000),
                "timestamp": datetime.datetime.now().isoformat(),
            })
        return {"content": content}

    adapter = CLISurfaceAdapter(
        prompt_prefix="\nYou: ",
        output_prefix="Agent: ",
        session_id=session_id,
    )
    adapter.attach_handler(_handler)

    for q in queries:
        print(f"\nYou: {q}")
        envelope = adapter.ingest({"text": q})
        try:
            response = _handler({
                "prompt": envelope.content,
                "session_id": session_id,
                "source": "cli",
                "metadata": envelope.metadata,
            })
            adapter.deliver(envelope, response)
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            import traceback
            traceback.print_exc(file=sys.stderr)
            sys.exit(1)

    # Save recording
    if record and recorded_items:
        output = {
            "session_id": session_id,
            "agent_id": agent.agent_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "items": recorded_items,
        }
        record_file = Path(record)
        record_file.parent.mkdir(parents=True, exist_ok=True)
        with open(record_file, "w") as f:
            json.dump(output, f, indent=2)
        print(f"\n✓ Session recorded: {record_file}")


async def run_single_shot(agent: Any, query: Optional[str] = None):
    """Run agent in single-shot mode (read from --query or stdin, process once, exit)."""
    import sys
    
    # Read input from --query flag or stdin
    if query:
        input_text = query.strip()
    else:
        try:
            input_text = sys.stdin.read().strip()
        except Exception as e:
            logger.error("Error reading input: %s", e)
            return
    
    if not input_text:
        logger.error("No input provided (use --query or pipe to stdin)")
        return
    
    # Process with agent
    task = {
        "prompt": input_text,
        "task_id": "cli_single_shot",
        "session_id": "cli:single_shot",
    }
    
    try:
        result = agent.handle_task(task)
        status = result.get("status", "ok")
        response = (result.get("response") or result.get("content") or "").strip()

        if status == "ok" and response:
            print(response)
            return

        message = (
            result.get("error")
            or response
            or "Agent completed with no output. Check API keys, model name, and infra configuration."
        )
        print(message, file=sys.stderr)
        sys.exit(1)

    except Exception as e:
        import traceback
        print(f"Error: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)


async def run_interactive_session(agent: Any, record_path: Optional[str] = None):
    """Run interactive Q&A session via the CLI surface adapter.

    Uses :class:`CLISurfaceAdapter` so that interactive mode shares the
    same primitives as HITL benchmark turns — a single ``session_id``
    persists across the whole REPL, giving the agent conversation memory
    and producing one continuous session trace in observability.
    """
    import datetime

    from mas.library.standard.plugins.surface.cli import CLISurfaceAdapter

    session_id = f"cli:{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    recorded_items: list = []
    question_num = 0

    def _handler(task: dict) -> dict:
        """Forward task to agent.handle_task(), record if requested."""
        nonlocal question_num
        question_num += 1
        start = time.time()
        result = agent.handle_task(task)
        elapsed = time.time() - start
        content = result.get("response", result.get("content", str(result)))
        if record_path:
            recorded_items.append({
                "id": f"q{question_num:03d}",
                "question": task.get("prompt", ""),
                "response": content,
                "latency_ms": int(elapsed * 1000),
                "timestamp": datetime.datetime.now().isoformat(),
            })
        return {"content": content}

    adapter = CLISurfaceAdapter(
        prompt_prefix="\nYou: ",
        output_prefix="Agent: ",
        session_id=session_id,
    )
    adapter.attach_handler(_handler)

    print("\n" + "=" * 70)
    print("INTERACTIVE SESSION")
    print("=" * 70)
    print(f"Agent: {agent.agent_id}")
    if hasattr(agent, "design_pattern") and agent.design_pattern:
        print(f"Design Pattern: {agent.design_pattern.__class__.__name__}")
    print(f"Session: {session_id}")
    print("\nType your questions (or 'quit' to exit)")
    print("=" * 70)

    adapter.start()  # blocks until exit command or EOF

    # Save recording
    if record_path and recorded_items:
        output = {
            "session_id": session_id,
            "agent_id": agent.agent_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "design_pattern": (
                agent.design_pattern.__class__.__name__
                if hasattr(agent, "design_pattern") and agent.design_pattern
                else None
            ),
            "items": recorded_items,
        }
        record_file = Path(record_path)
        record_file.parent.mkdir(parents=True, exist_ok=True)
        with open(record_file, "w") as f:
            json.dump(output, f, indent=2)
        print(f"\n✓ Session recorded: {record_file}")
        print(f"  Questions: {len(recorded_items)}")

    print("\n[Session ended]")





def cmd_validate(args: Any) -> int:
    """Entry point for ``agent-runtime validate``.

    Validates one or more manifest YAML files through all four validation
    layers (api_version, JSON Schema, separation rules, reference availability).

    When ``--overlay`` is provided, the first positional manifest is treated as
    the base and each overlay is merged on top before validation.

    Returns the number of failed files (0 = all valid).
    """
    import yaml
    from mas.runtime.manifest.validator import (
        ManifestValidationError,
        validate_manifest,
    )

    # Determine effective strict / resolve_refs from flags, then env defaults.
    strict: bool = args.strict          # True unless --no-strict
    resolve_refs: bool = args.resolve_refs  # True unless --no-resolve-refs

    failed = 0

    # --overlay mode: merge base + overlays, validate the merged result
    if args.overlay:
        from mas.runtime.manifest.composition import merge_agent_overlay

        base_path = Path(args.manifests[0])
        if not base_path.is_file():
            print(f"ERROR  {base_path}: file not found", file=sys.stderr)
            return 1

        try:
            with open(base_path) as fh:
                merged = yaml.safe_load(fh)
        except Exception as exc:
            print(f"ERROR  {base_path}: YAML parse error — {exc}", file=sys.stderr)
            return 1

        overlay_names = []
        for ov_path_str in args.overlay:
            ov_path = Path(ov_path_str)
            if not ov_path.is_file():
                print(f"ERROR  {ov_path_str}: overlay not found", file=sys.stderr)
                return 1
            try:
                with open(ov_path) as fh:
                    overlay = yaml.safe_load(fh)
                merged = merge_agent_overlay(merged, overlay)
                overlay_names.append(ov_path.name)
            except Exception as exc:
                print(f"ERROR  {ov_path_str}: overlay merge error — {exc}", file=sys.stderr)
                return 1

        kind: str | None = args.kind or (merged.get("kind") or "").lower() or None
        if not kind:
            print(f"ERROR  {base_path}: cannot determine kind — use --kind",
                  file=sys.stderr)
            return 1

        base_dir = Path(args.base_dir) if args.base_dir else base_path.parent
        label = f"{base_path} + {' + '.join(overlay_names)}"

        try:
            validate_manifest(
                merged,
                source=label,
                kind=kind,
                strict=strict,
                base_dir=base_dir,
                resolve_refs=resolve_refs,
            )
            print(f"OK     {label}  [{kind}]")
        except ManifestValidationError as exc:
            print(f"FAIL   {label}  [{kind}]", file=sys.stderr)
            for v in exc.violations:
                print(f"         - {v}", file=sys.stderr)
            failed += 1

        # Also validate any extra positional manifests independently
        extra_manifests = args.manifests[1:]
    else:
        extra_manifests = args.manifests

    for manifest_path in extra_manifests:
        path = Path(manifest_path)
        if not path.is_file():
            print(f"ERROR  {manifest_path}: file not found", file=sys.stderr)
            failed += 1
            continue

        try:
            with open(path) as fh:
                data = yaml.safe_load(fh)
        except Exception as exc:
            print(f"ERROR  {manifest_path}: YAML parse error — {exc}", file=sys.stderr)
            failed += 1
            continue

        if not isinstance(data, dict):
            print(f"ERROR  {manifest_path}: manifest must be a YAML mapping at top level",
                  file=sys.stderr)
            failed += 1
            continue

        # Auto-detect kind from the manifest's own ``kind:`` field.
        file_kind: str | None = args.kind or (data.get("kind") or "").lower() or None
        if not file_kind:
            print(f"ERROR  {manifest_path}: cannot determine kind — use --kind",
                  file=sys.stderr)
            failed += 1
            continue

        base_dir = Path(args.base_dir) if args.base_dir else path.parent

        try:
            validate_manifest(
                data,
                source=str(path),
                kind=file_kind,
                strict=strict,
                base_dir=base_dir,
                resolve_refs=resolve_refs,
            )
            print(f"OK     {manifest_path}  [{file_kind}]")
        except ManifestValidationError as exc:
            print(f"FAIL   {manifest_path}  [{file_kind}]", file=sys.stderr)
            for v in exc.violations:
                print(f"         - {v}", file=sys.stderr)
            failed += 1

    return failed


def main():
    # Load .env file from workspace root (searches upward)
    load_dotenv(find_dotenv(usecwd=True))

    parser = argparse.ArgumentParser(description="MAS Command Line Interface")
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # 1. Local Agent Runner
    run_parser = subparsers.add_parser("run-agent", help="Run a local declarative agent")
    run_parser.add_argument("manifest", nargs='?', default=None, help="Path to agent.yaml (OASF). Optional: uses default agent if omitted.")
    run_parser.add_argument("--flavour", help="Override runtime flavour (e.g. local, production)")
    run_parser.add_argument("--query", "-q", metavar="TEXT",
                           action="append", default=None,
                           help="Query to run (repeatable for multi-turn: -q 'first' -q 'second')")
    run_parser.add_argument("--interactive", "-i", action="store_true",
                           help="Run in interactive Q&A mode")
    run_parser.add_argument("--record", "-r", metavar="PATH",
                           help="Record session to JSON file (use with --interactive)")
    run_parser.add_argument("--overlay", "-o", metavar="PATH",
                           action="append", default=[],
                           help="Apply overlay (repeatable: --overlay tools.yaml --overlay skills.yaml)")
    run_parser.add_argument(
        "-v", "--verbose",
        action="count",
        default=0,
        help=(
            "Verbosity: -v exchange log (LLM/tool round-trips), "
            "-vv adds manifest/init details, "
            "-vvv full debug"
        ),
    )

    # Inline spec overrides — build (or extend) an agent from the command line
    run_parser.add_argument(
        "--tool", metavar="NAME", action="append", default=[],
        help="Add a tool by semantic name (repeatable: --tool web-search --tool calculator)",
    )
    run_parser.add_argument(
        "--skill", metavar="NAME", action="append", default=[],
        help="Add a skill by name (repeatable: --skill answer-formatting)",
    )
    run_parser.add_argument(
        "--memory", metavar="NAME",
        help="Enable a memory backend (e.g. semantic, semantic-persistent)",
    )
    run_parser.add_argument(
        "--plugin", metavar="MOD:CLS", action="append", default=[],
        help="Add a plugin as module_path:ClassName (repeatable)",
    )
    run_parser.add_argument(
        "--set", metavar="KEY=VALUE", action="append", default=[], dest="set_values",
        help="Set a spec.context key (repeatable: --set role='You are a pirate')",
    )
    run_parser.add_argument(
        "--infra-ref", metavar="REF", action="append", default=[], dest="infra_refs",
        help="Infrastructure reference (repeatable: --infra-ref team:llm-proxy).  "
             "Merged into the flavour before running.",
    )

    # 2. Remote Controller Client
    submit_parser = subparsers.add_parser("submit", help="Submit a job to controller")
    submit_parser.add_argument("instruction", help="Instruction text")

    # 3. List infrastructure bundles
    list_bundles_parser = subparsers.add_parser(
        "list-bundles",
        help="List available infrastructure bundles from installed libraries",
        description=(
            "Shows all infrastructure bundles available via installed libraries. "
            "Bundles are registered through the 'mas.runtime.manifest_libraries' entry point."
        ),
    )
    list_bundles_parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Show detailed information including file paths",
    )

    # 4. Manifest validator
    validate_parser = subparsers.add_parser(
        "validate",
        help="Validate one or more manifest YAML files",
        description=(
            "Validate manifests through all four layers: api_version, JSON Schema, "
            "separation rules, and reference availability.  "
            "Exits 0 when all manifests are valid, 1 otherwise."
        ),
    )
    validate_parser.add_argument(
        "manifests",
        nargs="+",
        metavar="MANIFEST",
        help="Path(s) to manifest YAML file(s) to validate.",
    )
    validate_parser.add_argument(
        "--overlay",
        action="append",
        default=[],
        metavar="OVERLAY",
        help=(
            "Partial overlay YAML to merge before validation (repeatable). "
            "When provided, the first positional MANIFEST is the base and the "
            "merged result is validated as a single manifest."
        ),
    )
    validate_parser.add_argument(
        "--kind",
        metavar="KIND",
        default=None,
        help=(
            "Manifest kind to validate against: agent | mas | overlay | workflow | flavour. "
            "Auto-detected from the file's own 'kind:' field when not provided."
        ),
    )
    validate_parser.add_argument(
        "--base-dir",
        metavar="DIR",
        default=None,
        help=(
            "Base directory for resolving relative paths in reference checks. "
            "Defaults to the manifest file's own directory."
        ),
    )
    # Strict flag — default True, overriding MAS_MANIFEST_STRICT
    strict_group = validate_parser.add_mutually_exclusive_group()
    strict_group.add_argument(
        "--strict",
        dest="strict",
        action="store_true",
        default=True,
        help="Treat violations as errors (default, overrides MAS_MANIFEST_STRICT=0).",
    )
    strict_group.add_argument(
        "--no-strict",
        dest="strict",
        action="store_false",
        help="Demote violations to warnings (overrides MAS_MANIFEST_STRICT=1).",
    )
    # Resolve-refs flag — default True, overriding MAS_MANIFEST_RESOLVE_REFS
    refs_group = validate_parser.add_mutually_exclusive_group()
    refs_group.add_argument(
        "--resolve-refs",
        dest="resolve_refs",
        action="store_true",
        default=True,
        help="Check that referenced files exist on disk (default).",
    )
    refs_group.add_argument(
        "--no-resolve-refs",
        dest="resolve_refs",
        action="store_false",
        help="Skip reference availability checks (useful for template manifests).",
    )

    args = parser.parse_args()

    # Configure logging after parsing so verbosity flags are known.
    from mas.runtime.logging_setup import setup_logging
    verbosity = getattr(args, "verbose", 0) or 0
    # Interactive mode: auto-enable exchange log so users see tool calls.
    if getattr(args, "interactive", False):
        verbosity = max(verbosity, 1)
    setup_logging(verbosity=verbosity)

    if args.command == "run-agent":
        # Build inline overlay from --tool, --skill, --memory, --plugin, --set
        cli_overlay = _build_cli_overlay(args)

        # Resolve infra_refs: workspace defaults + CLI --infra-ref flags
        cli_infra_refs = getattr(args, "infra_refs", []) or []
        try:
            from mas.runtime.workspace_config import WorkspaceConfig
            ws = WorkspaceConfig.load(start=Path(args.manifest).resolve().parent)
            ws_infra = ws._data.get("infra_refs") or []
            if isinstance(ws_infra, str):
                ws_infra = [ws_infra]
            infra_refs = list(ws_infra) + list(cli_infra_refs)
        except Exception:
            infra_refs = list(cli_infra_refs)

        try:
            asyncio.run(run_agent_loop(
                args.manifest,
                flavour=getattr(args, "flavour", None),
                interactive=getattr(args, "interactive", False),
                record=getattr(args, "record", None),
                overlay_path=getattr(args, "overlay", []),
                query=getattr(args, "query", None) or None,
                cli_overlay=cli_overlay,
                infra_refs=infra_refs or None,
            ))
        except KeyboardInterrupt:
            print("\nStopped.")
    elif args.command == "list-bundles":
        cmd_list_bundles(args)
    elif args.command == "validate":
        failed = cmd_validate(args)
        sys.exit(1 if failed else 0)
    elif args.command == "submit":
        print("Submitting job... (Mock)")
    else:
        parser.print_help()


def cmd_list_bundles(args):
    """List all available infrastructure bundles from installed libraries."""
    import contextlib
    import importlib.resources
    from importlib.metadata import entry_points as _eps
    from pathlib import Path
    
    verbose = getattr(args, "verbose", False)
    
    # Collect all registered libraries
    libraries = {}
    for ep in _eps(group="mas.runtime.manifest_libraries"):
        libraries[ep.name] = ep.value
    
    if not libraries:
        print("No infrastructure bundles registered.")
        print("Install a library package (e.g., mas-library-standard) to register bundles.")
        return
    
    print("Available infrastructure bundles:\n")
    
    for lib_name, pkg_name in sorted(libraries.items()):
        # Try to find all YAML files in libs/<lib_name>/
        try:
            libs_path = importlib.resources.files(pkg_name) / "libs" / lib_name
            
            if verbose:
                print(f"Library: {lib_name} (package: {pkg_name})")
                print(f"  Path: {libs_path}")
            
            # List all YAML files
            bundles_found = []
            with contextlib.suppress(Exception):
                with importlib.resources.as_file(libs_path) as p:
                    if p.exists() and p.is_dir():
                        for yaml_file in p.rglob("*.yaml"):
                            # Get relative path from libs/<lib_name>/
                            rel_path = yaml_file.relative_to(p)
                            # Remove .yaml extension
                            bundle_name = str(rel_path).replace(".yaml", "").replace("/", ":")
                            bundle_ref = f"{lib_name}:{bundle_name}"
                            
                            # Try to read metadata
                            try:
                                import yaml
                                with open(yaml_file) as f:
                                    data = yaml.safe_load(f)
                                    metadata = data.get("metadata", {})
                                    description = metadata.get("description", "").strip()
                                    # Get first line of description
                                    if description:
                                        description = description.split("\n")[0]
                                    else:
                                        description = f"({data.get('kind', 'Unknown')} manifest)"
                            except Exception:
                                description = ""
                            
                            bundles_found.append((bundle_ref, description, yaml_file if verbose else None))
            
            if bundles_found:
                if not verbose:
                    print(f"  {lib_name}:")
                for bundle_ref, desc, file_path in bundles_found:
                    if verbose:
                        print(f"    {bundle_ref}")
                        if desc:
                            print(f"      Description: {desc}")
                        if file_path:
                            print(f"      File: {file_path}")
                    else:
                        print(f"    {bundle_ref:30} {desc}")
                print()
            else:
                print(f"  {lib_name}: (no bundles found)")
                print()
                
        except Exception as e:
            if verbose:
                print(f"  Error loading library {lib_name}: {e}")
            print()
    
    print("Usage:")
    print("  # Set default in ~/.mas/config.yaml:")
    print("  default_infra: standard:production")
    print()
    print("  # Use in flavour manifest:")
    print("  infra_refs:")
    print("    - standard:openai")
    print()
    print("  # Override via CLI:")
    print("  mas-runtime run-agent agent.yaml --infra-ref standard:ollama")


if __name__ == "__main__":
    main()

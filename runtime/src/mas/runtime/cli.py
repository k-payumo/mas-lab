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


def _merge_cli_infra_refs(builder: Any, refs: list, manifest_path: Path) -> None:
    """Merge CLI/workspace --infra-ref values into the builder's flavour."""
    try:
        from mas.runtime.manifest.flavour_manifest import (
            FlavourManifest,
            _resolve_infra_ref,
        )
        from mas.runtime.manifest.infra_manifest import InfraManifest

        loaded = []
        for ref in refs:
            try:
                infra_path = _resolve_infra_ref(ref, manifest_path)
                loaded.append(InfraManifest.load(infra_path))
                logger.debug("CLI infra_ref loaded: %s", ref)
            except Exception as exc:
                logger.warning("infra_ref '%s' failed: %s", ref, exc)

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
        if not fm.llm.model and infra.models.defaults.llm:
            fm.llm.model = infra.models.defaults.llm

        # Merge tool_providers from infra (infra defaults, flavour overrides)
        if infra.tool_providers:
            merged_tp = dict(infra.tool_providers)
            merged_tp.update(fm.tool_providers)
            fm.tool_providers = merged_tp

        logger.info("CLI infra_refs merged: %s", refs)
    except Exception as exc:
        logger.warning("CLI infra_refs merge failed: %s", exc)


async def run_agent_loop(
    manifest_path: str, 
    flavour: Optional[str] = None,
    interactive: bool = False,
    record: Optional[str] = None,
    overlay_path: Optional[str] = None,
    serve_oasf: bool = False,
    port: int = 8080,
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

    path = Path(manifest_path)
    if not path.exists():
        logger.error("Manifest not found at %s", path)
        sys.exit(1)

    logger.debug("Building agent from %s...", path)
    
    # Apply overlays if specified (can be multiple)
    overlay_paths = overlay_path if isinstance(overlay_path, list) else ([overlay_path] if overlay_path else [])
    has_overlays = overlay_paths or cli_overlay
    if has_overlays:
        import yaml

        with open(path) as f:
            current_manifest = yaml.safe_load(f)

        for ov_path_str in overlay_paths:
            overlay_file = Path(ov_path_str)
            if not overlay_file.exists():
                logger.error("Overlay not found at %s", overlay_file)
                sys.exit(1)
            logger.debug("Applying overlay: %s", overlay_file.name)
            with open(overlay_file) as f:
                overlay_manifest = yaml.safe_load(f)
            current_manifest = merge_overlay(current_manifest, overlay_manifest)

        # CLI flags (--tool, --skill, --plugin, --memory, --set) applied last
        if cli_overlay:
            logger.debug("Applying CLI inline overlay: %s", cli_overlay)
            current_manifest = merge_overlay(current_manifest, cli_overlay)

        # Build directly from the merged dict — no temp file needed.
        _meta = current_manifest.get("metadata", {})
        aid = current_manifest.get("id") or _meta.get("name") or current_manifest.get("name") or "manifest-agent"
        builder = AgentBuilder._from_parsed_manifest(
            current_manifest, path.parent, aid, flavour=flavour,
        )
    else:
        builder = AgentBuilder.from_manifest(str(path), flavour=flavour)

    # Merge CLI/workspace infra_refs into the builder's flavour manifest.
    if infra_refs:
        _merge_cli_infra_refs(builder, infra_refs, path)
    
    agent = builder.build()
    
    logger.debug("Agent ready: %s with %d plugins", agent.agent_id, len(agent.plugins.get_plugins()))
    logger.debug("Plugins: %s", [p.instance.__class__.__name__ for p in agent.plugins.get_plugins()])
    
    # Check for OASF spec
    if hasattr(agent, "oasf_spec"):
        logger.debug("OASF Spec: v%s", agent.oasf_spec.get('oasf_version'))
        
    # Check for Agent Card
    if hasattr(agent, "agent_card"):
        logger.debug("Agent Card: %s v%s", agent.agent_card.get('name'), agent.agent_card.get('version'))

    # --- HTTP endpoint serving ---
    if serve_oasf:
        _start_agent_http_server(agent, port=port)

    if interactive and not query:
        await run_interactive_session(agent, record)
    elif query and len(query) > 1:
        # Multi-turn scripted conversation: same session, sequential turns
        await run_scripted_session(agent, queries=query, record=record)
    else:
        # Single-shot mode: read from stdin, process, output result
        if serve_oasf:
            # Serve-only mode: no prompt, just expose endpoints and block.
            print("[agent-runtime] Serving agent endpoints. Press Ctrl+C to stop.")
            try:
                while True:
                    await asyncio.sleep(1)
            except asyncio.CancelledError:
                pass
        else:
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
        response = result.get("response", result.get("content", str(result)))
        
        if response:
            print(response)
        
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


def _start_agent_http_server(agent: Any, port: int = 8080) -> None:
    """Wire AgentHTTPServerPlugin to the *agent* and start the HTTP server.

    Discovers a pre-attached :class:`AgentHTTPServerPlugin` or instantiates
    and attaches one.  Then calls ``register_endpoints(http_plugin)`` on every
    other plugin that implements the method.

    If no OASFPlugin or AgentCardPlugin was loaded from static files, synthesise
    one from the agent's runtime attributes so ``--serve-oasf`` always works.

    Called by ``run_agent_loop`` when ``--serve-oasf`` is set.
    """
    from mas.library.standard.plugins.plugin_http_server import AgentHTTPServerPlugin

    # Find a pre-configured HTTP server plugin, or create one.
    http_plugin: Optional[AgentHTTPServerPlugin] = None
    plugins_collection = getattr(agent, "plugins", None)
    if plugins_collection is not None:
        for entry in plugins_collection.get_plugins():
            instance = getattr(entry, "instance", entry)
            if isinstance(instance, AgentHTTPServerPlugin):
                http_plugin = instance
                break

    if http_plugin is None:
        http_plugin = AgentHTTPServerPlugin(port=port)
        if plugins_collection is not None:
            # Attach so it discovers existing endpoint providers.
            http_plugin.attach_agent(agent)

    # Ensure OASF + AgentCard endpoints exist — synthesise if not loaded
    # from static files.
    _ensure_oasf_endpoints(agent, http_plugin)

    # Wire endpoint providers that weren't attached when the http plugin was.
    if plugins_collection is not None:
        for entry in plugins_collection.get_plugins():
            instance = getattr(entry, "instance", entry)
            if (
                hasattr(instance, "register_endpoints")
                and instance is not http_plugin
            ):
                try:
                    instance.register_endpoints(http_plugin)
                except Exception:
                    pass  # non-fatal — plugin may not need HTTP

    http_plugin.start()


def _ensure_oasf_endpoints(agent: Any, http_plugin: Any) -> None:
    """Synthesise OASF spec and agent card from agent attributes if missing."""
    from mas.library.ioa.ioa_agent_card import AgentCardPlugin
    from mas.library.standard.plugins.oasf_plugin import OASFPlugin

    plugins_collection = getattr(agent, "plugins", None)
    has_oasf = False
    has_card = False
    if plugins_collection is not None:
        for entry in plugins_collection.get_plugins():
            inst = getattr(entry, "instance", entry)
            if isinstance(inst, OASFPlugin):
                has_oasf = True
            if isinstance(inst, AgentCardPlugin):
                has_card = True

    agent_id = getattr(agent, "agent_id", "unknown")

    # Collect tool names from the agent's composite tool provider
    tool_names = []
    tp = getattr(agent, "tool_provider", None)
    if tp and hasattr(tp, "list_tools"):
        try:
            for t in tp.list_tools():
                name = t.get("name") if isinstance(t, dict) else getattr(t, "name", None)
                if name:
                    tool_names.append(name)
        except Exception:
            pass

    # Collect skill names from SkillPlugin
    # Markdown knowledge skills are stored in _docs; procedural skills in
    # registry.skills.  Check both, plus _loaded_skills for subclasses.
    skill_names: list[str] = []
    if plugins_collection is not None:
        for entry in plugins_collection.get_plugins():
            inst = getattr(entry, "instance", entry)
            for attr in ("_docs", "local_skills", "_loaded_skills"):
                val = getattr(inst, attr, None)
                if val and isinstance(val, dict):
                    skill_names.extend(val.keys())
                    break

    if not has_oasf:
        oasf_spec = {
            "oasf_version": "1.0",
            "agent": {
                "id": agent_id,
                "type": "generic",
                "inputs": [{"type": "text", "description": "User query"}],
                "outputs": [{"type": "text", "description": "Agent response"}],
            },
            "capabilities": [
                {"name": t} for t in tool_names
            ],
            "skills": [
                {"id": s, "type": "knowledge"} for s in skill_names
            ],
        }
        oasf_plugin = OASFPlugin()
        oasf_plugin.spec = oasf_spec
        oasf_plugin.register_endpoints(http_plugin)
        agent.oasf_spec = oasf_spec
        logger.debug("Synthesised OASF spec for '%s' (%d tools, %d skills)",
                      agent_id, len(tool_names), len(skill_names))

    if not has_card:
        dp = getattr(agent, "design_pattern", None)
        dp_name = dp.__class__.__name__ if dp else "ReAct"
        card = {
            "name": agent_id,
            "version": "1.0.0",
            "description": getattr(agent, "description", f"Agent: {agent_id}"),
            "design_pattern": dp_name,
            "tools": tool_names,
            "skills": skill_names,
        }
        card_plugin = AgentCardPlugin()
        card_plugin.metadata = card
        card_plugin.register_endpoints(http_plugin)
        agent.agent_card = card
        logger.debug("Synthesised agent card for '%s'", agent_id)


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
    run_parser.add_argument("manifest", help="Path to agent.yaml (OASF)")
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
        "--serve-oasf",
        action="store_true",
        help="Serve OASF spec and agent card over HTTP (see --port)",
    )
    run_parser.add_argument(
        "--port",
        type=int,
        default=8080,
        metavar="PORT",
        help="HTTP port for --serve-oasf (default: 8080)",
    )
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

    # 3. Manifest validator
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
                serve_oasf=getattr(args, "serve_oasf", False),
                port=getattr(args, "port", 8080),
                query=getattr(args, "query", None) or None,
                cli_overlay=cli_overlay,
                infra_refs=infra_refs or None,
            ))
        except KeyboardInterrupt:
            print("\nStopped.")
    elif args.command == "validate":
        failed = cmd_validate(args)
        sys.exit(1 if failed else 0)
    elif args.command == "submit":
        print("Submitting job... (Mock)")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

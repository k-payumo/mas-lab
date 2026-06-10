"""In-process agent chat for the controller UI.

Runs agents as a library (no subprocess / stdout capture) and returns only
structured interaction fields: user query in, agent response or error out.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

import yaml

logger = logging.getLogger(__name__)

_STATUS = Literal["ok", "error"]


@dataclass(frozen=True)
class AgentTurnResult:
    status: _STATUS
    response: str = ""
    error_message: str = ""
    error_detail: str = ""
    session_id: str = ""


def format_error(raw: str) -> tuple[str, str]:
    """Return (short_message, full_detail) from a raw agent/LLM error string."""
    full = (raw or "").strip()
    if not full:
        return "Agent execution failed.", ""

    short = full

    # OpenAI-style: Error code: 400 - {'error': {'message': '...', ...}}
    msg_match = re.search(r"['\"]message['\"]\s*:\s*['\"]([^'\"]+)['\"]", full)
    if msg_match:
        short = msg_match.group(1)
    elif "ExceededBudget" in full:
        budget_match = re.search(r"(ExceededBudget:[^\n'\"]+)", full)
        if budget_match:
            short = budget_match.group(1).strip()

    if len(short) > 240:
        short = short[:237] + "..."

    return short, full


def _collect_infra_refs(base_dir: Path, *, use_mock: bool) -> list[str]:
    refs: list[str] = []
    try:
        from mas.runtime.workspace_config import WorkspaceConfig

        ws = WorkspaceConfig.load(start=base_dir)
        ws_infra = ws._data.get("infra_refs") or []
        if isinstance(ws_infra, str):
            ws_infra = [ws_infra]
        refs.extend(ws_infra)
    except Exception:
        pass

    infra_dir = base_dir / "infra"
    if infra_dir.is_dir():
        for infra_file in sorted(infra_dir.glob("*.yaml")):
            refs.append(str(infra_file))

    if not use_mock and not refs:
        from mas.runtime.cli import _discover_user_infra_config

        user_infra = _discover_user_infra_config()
        if user_infra:
            refs.append(user_infra)

    return refs


def _load_workspace_dotenv(base_dir: Path) -> None:
    """Load optional .env files; container env from docker/.env still wins (override=False)."""
    import os

    try:
        from dotenv import load_dotenv
    except ImportError:
        return

    candidates = [
        Path("/workspace/.env"),
        base_dir / ".env",
        Path(os.environ.get("MAS_WORKSPACE_ROOT", "")) / ".env",
    ]
    for path in candidates:
        if path.is_file():
            load_dotenv(path, override=False)


def _quiet_logging_for_chat() -> None:
    """Suppress exchange logs; UI chat must not capture CLI-style stdout."""
    import os

    from mas.runtime.logging_setup import setup_logging

    # LOG_LEVEL in the container would re-enable INFO exchange logs.
    os.environ.pop("LOG_LEVEL", None)
    setup_logging(verbosity=0)
    logging.getLogger("mas.runtime").setLevel(logging.WARNING)
    logging.getLogger("mas.runtime.cli").setLevel(logging.WARNING)


def run_agent_turn(
    manifest_yaml: str,
    query: str,
    *,
    base_dir: Path,
    flavour: Optional[str] = None,
    session_id: Optional[str] = None,
) -> AgentTurnResult:
    """Execute one user → agent turn in-process."""
    from mas.runtime.assembly.builder import AgentBuilder
    from mas.runtime.cli import _merge_cli_infra_refs

    _quiet_logging_for_chat()
    _load_workspace_dotenv(base_dir)

    base_dir = Path(base_dir)
    sid = session_id or f"ui:{uuid.uuid4()}"
    prompt = (query or "").strip()
    if not prompt:
        return AgentTurnResult(
            status="error",
            error_message="No query provided.",
            session_id=sid,
        )

    try:
        current_manifest = yaml.safe_load(manifest_yaml)
    except yaml.YAMLError as exc:
        return AgentTurnResult(
            status="error",
            error_message=f"Invalid manifest YAML: {exc}",
            error_detail=str(exc),
            session_id=sid,
        )

    if not isinstance(current_manifest, dict):
        return AgentTurnResult(
            status="error",
            error_message="Manifest must be a YAML mapping.",
            session_id=sid,
        )

    manifest_flavour = (
        flavour
        or current_manifest.get("flavour")
        or current_manifest.get("spec", {}).get("flavour")
        or "local"
    )
    use_mock = str(manifest_flavour).replace("/", "-") in {"mock", "mock.yaml"}

    try:
        meta = current_manifest.get("metadata", {})
        aid = (
            current_manifest.get("id")
            or meta.get("name")
            or current_manifest.get("name")
            or "manifest-agent"
        )
        builder = AgentBuilder._from_parsed_manifest(
            current_manifest, base_dir, aid, flavour=flavour,
        )

        infra_refs = _collect_infra_refs(base_dir, use_mock=use_mock)
        if infra_refs:
            manifest_file = base_dir / "manifest.yaml"
            _merge_cli_infra_refs(builder, infra_refs, manifest_file)

        agent = builder.build()
    except Exception as exc:
        logger.debug("Agent build failed", exc_info=True)
        short, full = format_error(str(exc))
        return AgentTurnResult(
            status="error",
            error_message=short,
            error_detail=full,
            session_id=sid,
        )

    task = {
        "prompt": prompt,
        "task_id": "ui_chat",
        "session_id": sid,
        "source": "ui",
    }

    try:
        result = agent.handle_task(task)
    except Exception as exc:
        logger.debug("Agent handle_task failed", exc_info=True)
        short, full = format_error(str(exc))
        return AgentTurnResult(
            status="error",
            error_message=short,
            error_detail=full,
            session_id=sid,
        )

    status = result.get("status", "ok")
    response = (result.get("response") or result.get("content") or "").strip()

    if status == "ok" and response:
        return AgentTurnResult(status="ok", response=response, session_id=sid)

    if status == "ok" and not response:
        detail = (
            "The agent loop finished without text. Common causes: API tool calls not "
            "executed, tool errors, or the model never synthesized a final answer."
        )
        return AgentTurnResult(
            status="error",
            error_message="Agent returned no answer.",
            error_detail=detail,
            session_id=sid,
        )

    raw_error = (
        result.get("error")
        or result.get("interrupt_reason")
        or response
        or ""
    )
    short, full = format_error(str(raw_error))
    if not short or short == "Agent execution failed.":
        short = "Agent completed with no output. Check API keys, model, and infra configuration."
        full = full or str(result)
    return AgentTurnResult(
        status="error",
        error_message=short,
        error_detail=full or short,
        session_id=sid,
    )

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple


def resolve_cache_path(explicit_path: str | None = None) -> Path:
    env_path = os.getenv("MAS_LLM_CACHE_PATH", "artifacts/llm_cache.json")
    value = explicit_path or env_path
    if value is None:
        value = "artifacts/llm_cache.json"
    path = Path(value).expanduser()
    if not path.is_absolute():
        repo_root = Path(__file__).resolve().parents[2]
        path = repo_root / path
    return path


def _default_cache() -> Dict[str, Any]:
    return {"version": 1, "models": {}}


def load_cache(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return _default_cache()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return _default_cache()


def save_cache(path: Path, cache: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=2), encoding="utf-8")


def extract_prompt(messages: List[Dict[str, Any]] | None) -> str:
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
    return ""


def make_key(model: str, messages: List[Dict[str, Any]] | None) -> str:
    payload = {"model": model, "messages": messages or []}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def lookup_response(
    cache: Dict[str, Any],
    model: str,
    messages: List[Dict[str, Any]] | None,
) -> Tuple[str, Dict[str, int], str]:
    models = cache.get("models", {}) if isinstance(cache, dict) else {}
    prompt = extract_prompt(messages)
    key = make_key(model, messages)
    for candidate in (model, "mock"):
        model_cache = models.get(candidate, {}) if isinstance(models, dict) else {}
        entries = model_cache.get("entries", []) if isinstance(model_cache, dict) else []
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                if entry.get("key") == key:
                    return str(entry.get("content", "")), entry.get("usage", {}) or {}, candidate
                if prompt and entry.get("prompt") == prompt:
                    return str(entry.get("content", "")), entry.get("usage", {}) or {}, candidate
        default_value = model_cache.get("default") if isinstance(model_cache, dict) else None
        if isinstance(default_value, str) and default_value:
            return default_value, model_cache.get("default_usage", {}) or {}, candidate
    return "", {}, "miss"


def store_response(
    cache_path: Path,
    model: str,
    messages: List[Dict[str, Any]] | None,
    content: str,
    usage: Dict[str, int] | None,
    mode: str = "overwrite",
) -> None:
    cache = load_cache(cache_path)
    models = cache.setdefault("models", {})
    model_cache = models.setdefault(model, {})
    entries = model_cache.setdefault("entries", [])
    if not isinstance(entries, list):
        entries = []
        model_cache["entries"] = entries
    key = make_key(model, messages)
    prompt = extract_prompt(messages)
    entry: Dict[str, Any] = {"key": key, "prompt": prompt, "content": content}
    if usage:
        entry["usage"] = usage
    if mode == "overwrite":
        for idx, existing in enumerate(entries):
            if not isinstance(existing, dict):
                continue
            if existing.get("key") == key or (prompt and existing.get("prompt") == prompt):
                entries[idx] = entry
                save_cache(cache_path, cache)
                return
    entries.append(entry)
    save_cache(cache_path, cache)

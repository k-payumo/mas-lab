"""Secret resolution for catalogue service auth blocks.

Resolves ``env:VAR_NAME`` references in a service.yaml ``auth:`` section from:
  1. Current process environment (os.environ)
  2. A ``.env`` file (auto-discovered from CWD upwards, or explicit path)

Secrets are NEVER written to disk, logged, or embedded in compose files.
The service.yaml only stores the pointer (``env:VAR_NAME``), not the value.

Example service.yaml auth block::

    auth:
      NEO4J_PASSWORD: env:NEO4J_PASSWORD
      NEO4J_USER:     env:NEO4J_USER

Raises ``ValueError`` if a required secret is missing from both sources.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


def load_dotenv(env_file: Optional[Path] = None) -> dict[str, str]:
    """Parse a .env file into a dict WITHOUT modifying os.environ.

    Walks up from CWD looking for ``.env`` when no explicit path given.
    Returns empty dict if no .env found.
    """
    path = env_file or _find_dotenv()
    if path is None or not path.exists():
        return {}
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        # Strip surrounding quotes (single or double)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        result[k] = v
    return result


def resolve_auth(
    auth_spec: dict[str, str],
    env_file: Optional[Path] = None,
) -> dict[str, str]:
    """Resolve ``env:VAR_NAME`` references in an auth spec dict.

    Returns a dict mapping environment variable names to their resolved values.
    Raises ``ValueError`` if a required secret cannot be found.

    Args:
        auth_spec:  Dict like ``{"NEO4J_PASSWORD": "env:NEO4J_PASSWORD"}``.
        env_file:   Explicit path to a .env file; auto-discovered if None.
    """
    dotenv = load_dotenv(env_file)
    resolved: dict[str, str] = {}
    for var_name, spec in auth_spec.items():
        if isinstance(spec, str) and spec.startswith("env:"):
            source_var = spec[4:].strip()
            value = os.environ.get(source_var) or dotenv.get(source_var)
            if not value:
                raise ValueError(
                    f"Secret {var_name!r} requires env var {source_var!r} "
                    f"but it is not set in process env or .env file."
                )
            resolved[var_name] = value
        else:
            # Literal value — allowed but discouraged for secrets
            resolved[var_name] = str(spec)
    return resolved


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _find_dotenv() -> Optional[Path]:
    """Walk up from CWD looking for a .env file."""
    here = Path.cwd()
    for parent in [here, *here.parents]:
        candidate = parent / ".env"
        if candidate.exists():
            return candidate
    return None

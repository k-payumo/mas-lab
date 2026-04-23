"""Manifest version constants and helpers.

Versioning model
----------------
Versions follow a two-phase lifecycle:

* **RC phase** — ``vN-rcM`` (e.g. ``v1-rc0``, ``v2-rc0``).  These are
  development snapshots.  They can break freely; no legacy shim is ever
  created for them.  Only the *current* RC is supported — older RCs are
  immediately unsupported once the next RC or the final release ships.

* **Released** — ``vN`` (e.g. ``v1``).  Once a version is released it is
  stable.  When a *breaking change* is needed the current released version
  gets a shim in ``legacy/vN/`` and ``CURRENT_VERSION`` bumps to
  ``vN+1-rc0``.  Released versions with shims stay loadable for as long as
  they are listed in :data:`SUPPORTED_VERSIONS`.

Current state
-------------
::

    v1  (released, current)

Workflow for introducing a breaking change
------------------------------------------
1.  Create ``legacy/v1/experiment.py`` + ``pipeline.py`` shims that upgrade
    v1 data to the new format.  (Already done — v1 shim is a no-op because
    v1 *is* current.  Implement real field migrations when bumping to v2.)
2.  Set ``CURRENT_VERSION = "v2-rc0"`` and add ``"v1"`` to
    :data:`SUPPORTED_VERSIONS` if not already present.
3.  Snapshot ``docs/manifests/MANIFEST_REFERENCE.md`` to
    ``docs/manifests/legacy/v1/MANIFEST_REFERENCE.md``.
4.  Update ``docs/manifests/CHANGELOG.md`` with the new v2 section.

See ``docs/manifests/CHANGELOG.md`` for the full process.
"""
from __future__ import annotations

import logging
import warnings
from pathlib import Path
from typing import Any, Dict, Union

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Version constants
# ---------------------------------------------------------------------------

#: The manifest format shipped with this release of mas-lab.
#: May be a released version (``"v1"``) or an RC (``"v2-rc0"``).
CURRENT_VERSION: str = "v1"

#: Oldest *released* version whose shim is still bundled.
OLDEST_SUPPORTED_VERSION: str = "v1"

#: Released versions that can still be loaded (each has a shim in
#: ``legacy/``).  RC versions are **never** listed here — only the current
#: RC is valid and it needs no shim.
SUPPORTED_VERSIONS: tuple[str, ...] = ("v1",)

#: Version assumed when the manifest carries no ``version:`` field.
DEFAULT_VERSION: str = "v1"


# ---------------------------------------------------------------------------
# RC / release helpers
# ---------------------------------------------------------------------------

def is_rc(version: str) -> bool:
    """Return ``True`` if *version* is a release-candidate (e.g. ``'v1-rc0'``)."""
    return "-rc" in version


def strip_rc(version: str) -> str:
    """Return the base version without any RC suffix (``'v1-rc0'`` → ``'v1'``)."""
    return version.split("-rc")[0]


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def detect_version(raw: Dict[str, Any]) -> str:
    """Return the version string declared in *raw* YAML data.

    Looks for ``raw["experiment"]["version"]``, ``raw["pipeline"]["version"]``,
    ``raw["lab"]["version"]``, or ``raw["version"]`` — in that order.
    Falls back to :data:`DEFAULT_VERSION` when the field is absent.
    """
    for top_key in ("experiment", "pipeline", "lab"):
        top = raw.get(top_key)
        if isinstance(top, dict) and "version" in top:
            return str(top["version"])
    # bare dict (no top-level key)
    if "version" in raw:
        return str(raw["version"])
    return DEFAULT_VERSION


# ---------------------------------------------------------------------------
# Warning helpers
# ---------------------------------------------------------------------------

def warn_if_legacy(
    version: str,
    manifest_type: str,
    path: Union[str, Path],
) -> None:
    """Emit a :class:`DeprecationWarning` when *version* is an older *released*
    version.

    No warning is emitted for RC versions — :func:`assert_supported` already
    rejects any RC that is not the current one before this function is reached.

    Parameters
    ----------
    version:
        Version detected in the manifest.
    manifest_type:
        Human-readable type, e.g. ``"experiment"`` or ``"pipeline"``.
    path:
        Path to the manifest file (used in the warning message).
    """
    if version == CURRENT_VERSION:
        return
    # RC versions are handled by assert_supported; skip them here.
    if is_rc(version):
        return
    # Released version older than current — a shim handles the upgrade.
    msg = (
        f"{manifest_type} manifest '{path}' uses released format version "
        f"'{version}' (current: '{CURRENT_VERSION}'). "
        f"The manifest will run in compatibility mode via the legacy/{version}/ "
        f"shim. Consider migrating it — see docs/manifests/CHANGELOG.md."
    )
    warnings.warn(msg, DeprecationWarning, stacklevel=4)
    logger.warning(msg)


def assert_supported(version: str, path: Union[str, Path]) -> None:
    """Raise :class:`ValueError` for unsupported versions.

    Rules
    -----
    * Current version (RC or released) — always valid.
    * Any RC other than the current one — **rejected**.  RC manifests are
      development snapshots; older RCs have no shim and are not
      backward-compatible.
    * A released version present in :data:`SUPPORTED_VERSIONS` — valid
      (a shim will upgrade it).
    * Anything else — rejected (too old or unknown).

    Parameters
    ----------
    version:
        Version string to validate.
    path:
        Path to the manifest file (used in the error message).
    """
    if version == CURRENT_VERSION:
        return
    if is_rc(version):
        # Only the current RC is valid; older RCs are development snapshots
        # with no backward-compatibility guarantee and no shim.
        raise ValueError(
            f"Manifest '{path}' uses RC version '{version}' which is not "
            f"supported.  RC manifests are development snapshots — only the "
            f"current RC ('{CURRENT_VERSION}') is valid.  "
            f"Update the manifest to '{CURRENT_VERSION}' or upgrade mas-lab."
        )
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(
            f"Manifest '{path}' uses released format version '{version}' "
            f"which is no longer supported.  "
            f"Supported versions: {SUPPORTED_VERSIONS}.  "
            f"Upgrade mas-lab or manually migrate — see "
            f"docs/manifests/CHANGELOG.md for instructions."
        )

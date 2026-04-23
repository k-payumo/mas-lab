"""Deprecated: MCE v2 trace adapter.

MCE v2 now uses context dicts (via ``KGContextExtractor``) instead of
``SessionEntity``.  This module is kept as a stub for backward compat.

Use :class:`mas.lab.eval.mce.kg_context_extractor.KGContextExtractor`
or :class:`mas.lab.eval.providers.mce_v2.MCEv2Provider` instead.
"""
from __future__ import annotations

import warnings


def events_to_session_entity(*args, **kwargs):
    """Deprecated — use KGContextExtractor.fetch() instead."""
    warnings.warn(
        "events_to_session_entity is deprecated. "
        "MCE v2 now uses context dicts via KGContextExtractor.",
        DeprecationWarning,
        stacklevel=2,
    )
    return None

"""Compatibility shims for mas-lab manifests format **v1** (initial release).

``v1`` is the current format shipped with mas-lab.  Both shims in this
sub-package are therefore no-ops: they return the raw YAML dict unchanged.

They exist so that:

*  the dispatch logic in :mod:`mas.lab.manifests.loader` has a concrete module
   to import even for the first version;
*  when **v2** is introduced, the v1 shims can be updated with the actual
   v1 → v2 migration logic *without* touching the loader or any ``from_yaml``
   method.

Chained upgrades
----------------
If you ever need v1 → v2 → v3 style chaining, the v2 shim can import this
module and call :func:`upgrade` first::

    # legacy/v2/experiment.py
    from mas.lab.manifests.legacy.v1 import experiment as _v1

    def upgrade(raw):
        raw = _v1.upgrade(raw)   # v1 → v2  (currently a no-op)
        # ... apply v2 → current changes ...
        return raw

Reference documentation: ``docs/manifests/legacy/v1/MANIFEST_REFERENCE.md``
"""

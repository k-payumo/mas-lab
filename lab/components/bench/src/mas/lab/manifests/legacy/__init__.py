"""Legacy manifest compatibility shims.

Each sub-package ``vN/`` contains:

``experiment.py``
    A single ``upgrade(raw: dict) -> dict`` function that normalises an
    experiment manifest of version N to the *current* format.

``pipeline.py``
    Same, for pipeline manifests.

Adding a new legacy version
----------------------------
When the manifest format bumps from vN to vN+1:

1.  Copy the *current* shim into ``legacy/vN/`` (it will be a no-op for the
    first transition, giving you a stable base to build on).
2.  Update ``legacy/vN/experiment.py`` with the actual vN → current migration
    logic.
3.  Bump ``CURRENT_VERSION`` in :mod:`mas.lab.manifests.versions`.
4.  Add ``"vN"`` to ``SUPPORTED_VERSIONS`` and update the docs.

Dropping an old version
------------------------
To stop supporting vK:

1.  Remove ``legacy/vK/``.
2.  Remove ``"vK"`` from ``SUPPORTED_VERSIONS``.
3.  Update ``OLDEST_SUPPORTED_VERSION``.
4.  Add a note in ``docs/manifests/CHANGELOG.md``.
"""

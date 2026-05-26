"""Backward-compatibility shim — re-exports from context_contract.

``ContextSourceContract`` was consolidated into ``ContextContract``.
Import from :mod:`mas.runtime.contracts.context_contract` or
:mod:`mas.runtime.contracts` directly.

.. deprecated:: 0.2.0
   Use ``ContextContract`` instead.  This alias will be removed in 1.0.
"""

from mas.runtime.contracts.context_contract import (  # noqa: F401
    ContextContract as ContextSourceContract,
)
from mas.runtime.contracts.context_contract import (
    ContextResolver,
)

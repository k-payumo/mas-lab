"""LLM Contract — backward-compatibility re-export.

The canonical definitions now live in ``model_contract.py``:
- ``ModelAccessContract`` (was ``LLMContract``)
- ``ModelSpec`` (new — declarative model description)
- ``LLMResponse`` (moved here for single source of truth)

All old import paths keep working.
"""

from mas.runtime.contracts.model_contract import (  # noqa: F401
    LLMContract,
    LLMResponse,
    ModelAccessContract,
    ModelSpec,
)

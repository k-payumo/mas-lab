"""Context plugins — assembly, default provider, facets, policy.

These plugins implement the ContextContract:
  - ContextAssemblerPlugin  — collects and assembles context parts into the prompt
  - DefaultContextPlugin    — provides system prompt / role instructions
  - ContextFacetProvider    — injects skill/tool facet context
  - ContextPolicyPlugin     — context budget / priority policies
"""

from mas.library.standard.plugins.context.assembler import ContextAssemblerPlugin
from mas.library.standard.plugins.context.default import DefaultContextPlugin
from mas.library.standard.plugins.context.facet_provider import ContextFacetProvider
from mas.library.standard.plugins.context.policy import ContextPolicyPlugin

__all__ = [
    "ContextAssemblerPlugin",
    "DefaultContextPlugin",
    "ContextFacetProvider",
    "ContextPolicyPlugin",
]

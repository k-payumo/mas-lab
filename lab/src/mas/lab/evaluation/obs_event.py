"""Re-exports from mas.lab.evaluation.manifold.

The canonical home for Kind, obs_event(), OntologyContract, JsonlNormalizer,
and OtelNormalizer is ``mas.lab.evaluation.manifold``.
This module re-exports everything so that ``from mas.lab.evaluation.obs_event
import Kind`` continues to work.
"""
from mas.lab.evaluation.manifold import (  # noqa: F401
    Kind,
    obs_event,
    OntologyContract,
    JsonlNormalizer,
    OtelNormalizer,
)

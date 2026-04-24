"""Re-exports from mas.lab.evaluation.events.

The canonical home for Kind, obs_event(), OntologyContract, JsonlNormalizer,
and OtelNormalizer is ``mas.lab.evaluation.events``.
This module re-exports everything so that ``from mas.lab.evaluation.obs_event
import Kind`` continues to work.
"""
from mas.lab.evaluation.events import (  # noqa: F401
    Kind,
    obs_event,
    OntologyContract,
    JsonlNormalizer,
    OtelNormalizer,
)

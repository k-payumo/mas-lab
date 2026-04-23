"""Evaluation pipeline building blocks for mas-lab.

This package defines the composition layer that sits downstream of the
agent-runtime execution engine:

    agent-runtime  →  emits raw observability dicts (JSONL / OTel)
    mas-lab/evaluation  →  observe → normalize → evaluate → analyze → explain

Modules
-------
manifold        OntologyContract, Kind, obs_event(), JsonlNormalizer, OtelNormalizer,
                GraphPatch, AddNode, SetAttr, AddEdge, PatchOp, PatchBuffer
eval_contract   EvalContract ABC, MetricSpec, MetricValue, load_eval_plugin_class
obs_event       Re-exports from manifold (convenience aliases)
"""
from mas.lab.evaluation.manifold import (  # noqa: F401
    Kind,
    obs_event,
    OntologyContract,
    JsonlNormalizer,
    OtelNormalizer,
    # GraphPatch API (stateless / realtime / reorder-robust)
    AddNode,
    SetAttr,
    AddEdge,
    PatchOp,
    GraphPatch,
    PatchBuffer,
)
from mas.lab.evaluation.eval_contract import (  # noqa: F401
    EvalContract,
    MetricSpec,
    MetricValue,
    load_eval_plugin_class,
)

"""mas-lab processor registry.

A *Processor* is a stateless callable that transforms one
:class:`~mas.lab.artifacts.Artifact` into another.  Processors are
registered by name so the CLI (``mas-lab run processor``) and the pipeline
engine (``mas-lab pipe run``) can look them up dynamically.

Usage
-----
::

    from mas.lab.processor import Processor, ParamDef, register

    @register
    class MyPlotter(Processor):
        name        = "my-plotter"
        input_kind  = "trajectory"
        output_kind = "plot_file"
        description = "Renders something"
        priority    = 1
        params      = [
            ParamDef("width",  "int",  default=60,    description="Bar width"),
            ParamDef("levels", "str",  required=False, description="Level filter"),
        ]

        def process(self, artifact, **kwargs):
            ...
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_REGISTRY: dict[str, type] = {}


def register(cls: type) -> type:
    """Class decorator — register a :class:`Processor` subclass by name."""
    _REGISTRY[cls.name] = cls
    return cls


def get_processor(name: str) -> type:
    """Return the registered Processor *class* for *name*.

    Raises ``KeyError`` with a helpful message when not found.
    """
    if name not in _REGISTRY:
        # Lazy auto-import: trigger registration of all built-in processors.
        try:
            import mas.lab.plots as _plots  # noqa: F401 — side-effect: @register calls
        except Exception:
            pass
        try:
            import mas.lab.processors as _procs  # noqa: F401 — side-effect: @register calls
        except Exception:
            pass
    if name not in _REGISTRY:
        available = ", ".join(sorted(_REGISTRY)) or "(none)"
        raise KeyError(
            f"No processor named {name!r}.  Available: {available}"
        )
    return _REGISTRY[name]


def list_processors() -> list[type]:
    """Return all registered Processor classes, sorted by priority then name."""
    return sorted(
        _REGISTRY.values(),
        key=lambda c: (getattr(c, "priority", 10), getattr(c, "name", "")),
    )


# ---------------------------------------------------------------------------
# ParamDef — parameter schema (used by GUI and pipe schema)
# ---------------------------------------------------------------------------

@dataclass
class ParamDef:
    """Declares one parameter accepted by a :class:`Processor`.

    Attributes
    ----------
    name        : Parameter name (also the ``key`` in ``key=value`` inline syntax).
    type        : JSON-schema primitive: ``"str"``, ``"int"``, ``"float"``, ``"bool"``.
    default     : Default value.  ``None`` means no default (required if ``required=True``).
    required    : Whether the parameter must be supplied by the caller.
    description : One-line description shown in ``--help`` / GUI tooltip.
    choices     : Optional list of allowed values (rendered as a dropdown in GUI).
    """

    name:        str
    type:        str       = "str"
    default:     Any       = None
    required:    bool      = False
    description: str       = ""
    choices:     list[Any] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Serialize to a JSON-compatible dict (for ``mas-lab pipe schema``)."""
        d: dict = {
            "name":        self.name,
            "type":        self.type,
            "required":    self.required,
            "description": self.description,
        }
        if self.default is not None:
            d["default"] = self.default
        if self.choices:
            d["choices"] = self.choices
        return d


# ---------------------------------------------------------------------------
# Base class
# ---------------------------------------------------------------------------

class Processor:
    """Base class for all mas-lab processors.

    Subclasses must define:

    - **name** (str)              — kebab-case identifier
    - **input_kind** (str)        — artifact kind accepted by ``process()``
    - **output_kind** (str)       — artifact kind returned by ``process()``
    - **description** (str)       — one-line description shown in ``--list``
    - **priority** (int)          — sort order (lower = earlier), default 10
    - **params** (list[ParamDef]) — parameter schema (for pipe, GUI, help)

    and must implement :meth:`process`.
    """

    name:        str         = ""
    input_kind:  str         = ""
    output_kind: str         = ""
    description: str         = ""
    priority:    int         = 10
    params:      list        = []   # list[ParamDef]

    def process(self, artifact: Any, **kwargs: Any) -> Any:
        raise NotImplementedError

    def cli_options(self) -> list[dict]:
        """Return a list of Click option dicts for ``--help``."""
        return []


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------

@dataclass
class SlotDef:
    name:     str
    kind:     str
    required: bool = True
    defaults: dict = field(default_factory=dict)


@dataclass
class ProcessorManifest:
    """Lightweight description of a Processor's input/output slots and params."""
    processor_cls: type
    inputs:        list[SlotDef] = field(default_factory=list)
    outputs:       list[SlotDef] = field(default_factory=list)
    params:        list[ParamDef] = field(default_factory=list)

    @classmethod
    def from_processor_cls(cls, proc_cls: type) -> "ProcessorManifest":
        """Build a manifest from class attributes."""
        inputs  = [SlotDef(name="input",  kind=getattr(proc_cls, "input_kind",  ""))]
        outputs = [SlotDef(name="output", kind=getattr(proc_cls, "output_kind", ""))]
        params  = list(getattr(proc_cls, "params", []))
        return cls(processor_cls=proc_cls, inputs=inputs, outputs=outputs, params=params)

    def to_schema_dict(self) -> dict:
        """Serialize to GUI-compatible schema (n8n / Blender node graph)."""
        return {
            "id":          getattr(self.processor_cls, "name", ""),
            "description": getattr(self.processor_cls, "description", ""),
            "priority":    getattr(self.processor_cls, "priority", 10),
            "inputs": [
                {"name": s.name, "type": s.kind, "required": s.required}
                for s in self.inputs if s.kind  # skip empty-kind slots
            ],
            "outputs": [
                {"name": s.name, "type": s.kind}
                for s in self.outputs if s.kind
            ],
            "params": [
                p.to_dict() for p in self.params
            ],
        }


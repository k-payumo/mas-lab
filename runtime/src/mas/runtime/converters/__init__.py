"""
Spec converters — export/import between mas-framework manifests and external standards.

Terminology
-----------
- **format**   : file serialisation format — json or yaml.
- **schema**   : external specification standard — oasf, agentcard, agentspec.

A converter translates a parsed ``kind: App`` (or ``kind: Workflow``) manifest
dict into an external schema, or imports an external schema back into our
manifest structure.

Usage
-----
    from mas.runtime.converters import ConverterRegistry

    cls = ConverterRegistry.get("oasf")        # lookup by schema_id
    record = cls().export(manifest_dict)        # export
    schemas = ConverterRegistry.list_schemas()  # ["oasf", "agentcard", "agentspec"]

Extending
---------
Register a new schema by subclassing ``SpecConverter`` and declaring
``schema_id``::

    class MyConverter(SpecConverter):
        schema_id = "myschema"
        schema_version = "1.0.0"
        description = "My proprietary schema"

        def export(self, manifest: dict, **kwargs) -> dict:
            ...

The class auto-registers into ``ConverterRegistry`` on definition — no
explicit call needed.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar, Dict, Optional, Type


class ConverterRegistry:
    """Central registry of all SpecConverter subclasses.

    Converters self-register when ``schema_id`` is declared as a class variable.
    """

    _registry: ClassVar[Dict[str, Type["SpecConverter"]]] = {}

    @classmethod
    def register(cls, schema_id: str, converter_cls: Type["SpecConverter"]) -> None:
        cls._registry[schema_id] = converter_cls

    @classmethod
    def get(cls, schema_id: str) -> Optional[Type["SpecConverter"]]:
        """Return converter class for *schema_id*, or None if unknown."""
        return cls._registry.get(schema_id)

    @classmethod
    def list_schemas(cls) -> list[str]:
        """Return sorted list of registered schema IDs."""
        return sorted(cls._registry.keys())

    @classmethod
    def summary(cls) -> Dict[str, Dict]:
        return {
            sid: {
                "class": c.__name__,
                "schema_version": c.schema_version,
                "description": c.description,
                "supports_import": c._supports_import(),
            }
            for sid, c in sorted(cls._registry.items())
        }


class SpecConverter(ABC):
    """Base class for manifest ↔ external schema converters.

    Subclass, declare ``schema_id``, implement ``export()``.
    Import is optional — override ``import_()`` if supported.

    Class variables
    ---------------
    schema_id : str
        Unique lower-case identifier, e.g. ``"oasf"``.
    schema_version : str
        Version of the external schema this converter targets.
    description : str
        One-line description shown in ``mas-lab export --list``.
    """

    schema_id: ClassVar[str] = ""
    schema_version: ClassVar[str] = ""
    description: ClassVar[str] = ""

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if cls.schema_id:
            ConverterRegistry.register(cls.schema_id, cls)

    @abstractmethod
    def export(self, manifest: dict, **kwargs: object) -> dict:
        """Convert our manifest dict to the external schema.

        Parameters
        ----------
        manifest:
            Parsed content of ``mas.yaml`` (``kind: App``), or a single
            ``kind: Workflow`` file, depending on the converter.
        **kwargs:
            Converter-specific optional arguments (e.g. ``url=`` for AgentCard).

        Returns
        -------
        dict
            The external schema as a plain Python dict, ready for
            ``json.dumps`` or ``yaml.dump``.
        """

    def import_(self, external: dict, **kwargs: object) -> dict:
        """Convert an external schema dict back to our manifest structure.

        Not all converters support import — the default raises
        ``NotImplementedError``.
        """
        raise NotImplementedError(
            f"{self.__class__.__name__} does not support import (schema: {self.schema_id!r})"
        )

    @classmethod
    def _supports_import(cls) -> bool:
        return cls.import_ is not SpecConverter.import_


# Import built-in converters so they self-register on package import.
from mas.runtime.converters import oasf_converter       # noqa: E402, F401
from mas.runtime.converters import agentcard_converter  # noqa: E402, F401
from mas.runtime.converters import agentspec_converter  # noqa: E402, F401

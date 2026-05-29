"""SerializeStep — generic artifact encoding step.

Encodes an artifact produced by a previous step and writes it to a target
store using the registered :class:`~mas.lab.benchmark.codecs.base.Codec`
for ``(artifact_kind, store.type)``.

The codec to use is resolved from the global registry — no hard-coded mapping.
External packages register their codecs by calling
:func:`~mas.lab.benchmark.codecs.register_codec` at import time.

Config keys
-----------
artifact_kind : str
    Logical artifact kind (e.g. ``"otel_traces"``, ``"kg"``, ``"events"``).
source_step : str
    Name of the step whose output contains the artifact to encode.
source_key : str, optional
    Key within the source step's ``data`` dict.  When omitted the step's
    entire ``data`` dict is passed to the codec.
store : dict
    Inline store connection spec (see :class:`~mas.runtime.manifest.infra_manifest.DatastoreSpec`).
    Required keys depend on the store type.  Example::

        store:
          type: clickhouse
          host: localhost
          port: 8123
          user: admin
          password_env: CLICKHOUSE_PASSWORD
          database: default
opts : dict, optional
    Extra keyword arguments forwarded to :meth:`~mas.lab.benchmark.codecs.base.Codec.encode`.

Example YAML::

    - type: serialize
      name: push_traces
      depends_on: [export_otel]
      config:
        artifact_kind: otel_traces
        source_step: export_otel
        source_key: spans
        store:
          type: clickhouse
          host: localhost
          port: 8123
          user: admin
          password_env: CLICKHOUSE_PASSWORD
          database: default
"""

from __future__ import annotations

import logging
from typing import Any

from mas.lab.benchmark.codecs import get_codec
from mas.lab.benchmark.pipelines.pipeline import PipelineStep, StepOutput, ConfigParam
from mas.lab.benchmark.pipelines.executor import ExecutionContext
from mas.runtime.manifest.infra_manifest import DatastoreSpec

logger = logging.getLogger(__name__)


class SerializeStep(PipelineStep):
    """Encode an artifact from a previous step and write it to a store.

    Dispatches to the registered :class:`~mas.lab.benchmark.codecs.base.Codec`
    for the declared ``artifact_kind`` and the store's ``type``.
    """

    type: str = "serialize"

    PARAMS = [
        ConfigParam("artifact_kind", str,
                    description="Logical artifact kind (e.g. 'otel_traces', 'kg')."),
        ConfigParam("source_step", str,
                    description="Name of the dependency step that produced the artifact."),
        ConfigParam("source_key", str, default=None,
                    description="Key in the source step's data dict.  "
                                "If omitted, the whole data dict is passed."),
        ConfigParam("store", dict,
                    description="Inline DatastoreSpec: type, host/uri, port, user, "
                                "password_env, database, path."),
        ConfigParam("opts", dict, default=None,
                    description="Extra keyword arguments forwarded to Codec.encode()."),
    ]

    async def execute(self, ctx: ExecutionContext) -> StepOutput:
        artifact_kind: str = self.config["artifact_kind"]
        source_step: str = self.config["source_step"]
        source_key: str | None = self.config.get("source_key")
        store_cfg: dict[str, Any] = self.config["store"]
        extra_opts: dict[str, Any] = self.config.get("opts") or {}

        store = _build_store(store_cfg)
        codec_cls = get_codec(artifact_kind, store.type)
        codec = codec_cls(store)

        dep_data = ctx.get_dependency_output(source_step)
        artifact = dep_data[source_key] if source_key else dep_data

        logger.info(
            "[%s] encoding %r → %s store",
            self.name, artifact_kind, store.type,
        )
        codec.encode(artifact, **extra_opts)

        return StepOutput(
            data={"artifact_kind": artifact_kind, "store_type": store.type},
            metadata={"codec": type(codec).__name__},
        )


def _build_store(cfg: dict[str, Any]) -> DatastoreSpec:
    """Build a :class:`DatastoreSpec` from an inline step config dict."""
    return DatastoreSpec(
        type=cfg.get("type", ""),
        uri=cfg.get("uri", ""),
        host=cfg.get("host", ""),
        port=int(cfg.get("port", 0)),
        path=cfg.get("path", ""),
        user=cfg.get("user", ""),
        password_env=cfg.get("password_env", ""),
        database=cfg.get("database", ""),
        description=cfg.get("description", ""),
    )

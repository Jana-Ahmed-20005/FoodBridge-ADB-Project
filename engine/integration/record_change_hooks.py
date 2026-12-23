"""P3 record-change to embedding-outbox hooks.

Call these only after the corresponding database transaction has committed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.integration.embedding_outbox import EmbeddingOutbox


@dataclass(frozen=True)
class EmbeddingSourceConfig:
    source_id_field: str
    text_field: str
    metadata_fields: tuple[str, ...] = ()


class RecordChangeHooks:
    def __init__(self, outbox: EmbeddingOutbox,
                 table_configs: dict[str, EmbeddingSourceConfig]):
        self.outbox = outbox
        self.table_configs = dict(table_configs)

    def _config(self, table: str) -> EmbeddingSourceConfig | None:
        return self.table_configs.get(table)

    def after_insert(self, table: str, record: dict[str, Any]) -> str | None:
        cfg = self._config(table)
        if cfg is None: return None
        return self._enqueue_upsert(cfg, record)

    def after_update(self, table: str, before: dict[str, Any], after: dict[str, Any]) -> str | None:
        cfg = self._config(table)
        if cfg is None: return None
        if before.get(cfg.text_field) == after.get(cfg.text_field) and before.get(cfg.source_id_field) == after.get(cfg.source_id_field):
            return None
        if before.get(cfg.source_id_field) != after.get(cfg.source_id_field):
            self.outbox.enqueue("DELETE", before[cfg.source_id_field])
        return self._enqueue_upsert(cfg, after)

    def after_delete(self, table: str, record: dict[str, Any]) -> str | None:
        cfg = self._config(table)
        if cfg is None: return None
        if cfg.source_id_field not in record: raise KeyError(cfg.source_id_field)
        return self.outbox.enqueue("DELETE", record[cfg.source_id_field])

    def _enqueue_upsert(self, cfg: EmbeddingSourceConfig, record: dict[str, Any]) -> str:
        for field in (cfg.source_id_field, cfg.text_field):
            if field not in record: raise KeyError(field)
        metadata = {f: record[f] for f in cfg.metadata_fields if f in record}
        return self.outbox.enqueue("UPSERT", record[cfg.source_id_field],
                                   text=record[cfg.text_field], metadata=metadata)

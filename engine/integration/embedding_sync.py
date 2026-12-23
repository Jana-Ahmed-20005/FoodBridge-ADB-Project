"""P3 durable outbox and database-record embedding synchronization.

Events are persisted before processing. Failed events remain pending and can be
retried after restart. Delivery is at-least-once: an interruption after vector
upsert but before acknowledgement can create an unused historical vector, but
the registry still exposes only the newest active vector.
"""
from __future__ import annotations
import json, sqlite3, threading, time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class EmbeddingOutbox:
    def __init__(self, path: str):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("""CREATE TABLE IF NOT EXISTS embedding_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation TEXT NOT NULL,
                source_id TEXT NOT NULL,
                text TEXT,
                metadata_json TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                last_error TEXT
            )""")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def enqueue(self, operation: str, source_id: Any, text: str | None,
                metadata: dict[str, Any] | None = None) -> int:
        if operation not in {"upsert", "delete"}:
            raise ValueError("operation must be upsert or delete")
        sid = str(source_id)
        if not sid:
            raise ValueError("source_id must not be empty")
        encoded = json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True)
        with self._lock, self._connect() as db:
            cur = db.execute(
                "INSERT INTO embedding_events(operation,source_id,text,metadata_json,created_at) VALUES(?,?,?,?,?)",
                (operation, sid, text, encoded, time.time()),
            )
            return int(cur.lastrowid)

    def pending(self, limit: int = 100):
        if limit <= 0: raise ValueError("limit must be positive")
        with self._connect() as db:
            rows = db.execute("SELECT * FROM embedding_events ORDER BY event_id LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def acknowledge(self, event_id: int):
        with self._lock, self._connect() as db:
            db.execute("DELETE FROM embedding_events WHERE event_id=?", (event_id,))

    def fail(self, event_id: int, error: str):
        with self._lock, self._connect() as db:
            db.execute("UPDATE embedding_events SET attempts=attempts+1,last_error=? WHERE event_id=?", (str(error)[:2000], event_id))

    def drain(self, pipeline, limit: int = 100) -> dict[str, int]:
        done = failed = 0
        for event in self.pending(limit):
            try:
                metadata = json.loads(event["metadata_json"])
                if event["operation"] == "upsert":
                    pipeline.upsert(event["source_id"], event["text"], metadata)
                else:
                    pipeline.delete(event["source_id"])
                self.acknowledge(event["event_id"])
                done += 1
            except Exception as exc:
                self.fail(event["event_id"], repr(exc))
                failed += 1
        return {"processed": done, "failed": failed}


@dataclass(frozen=True)
class EmbeddingSource:
    table: str
    source_id_field: str
    text_field: str
    metadata_fields: tuple[str, ...] = ()
    # Optional additional fields are included in the text sent to the model.
    # text_field remains the primary field for backward compatibility.
    text_fields: tuple[str, ...] = ()
    # Prevents ID collisions between tables (e.g. donors:1 vs charities:1).
    source_id_prefix: str = ""


class DatabaseEmbeddingSync:
    """Maps committed CRUD notifications to a durable embedding outbox."""
    def __init__(self, outbox: EmbeddingOutbox, sources: list[EmbeddingSource]):
        self.outbox = outbox
        self.sources = {s.table: s for s in sources}
        if len(self.sources) != len(sources): raise ValueError("duplicate embedding source table")

    def record_inserted_or_updated(self, table: str, row: dict[str, Any]):
        source = self.sources.get(table)
        if source is None: return None
        sid = row.get(source.source_id_field)
        if sid is None: raise ValueError(f"{table} row missing embedding source ID {source.source_id_field!r}")
        fields = source.text_fields or (source.text_field,)
        parts = [f"{field.replace('_', ' ')}: {row[field]}" for field in fields
                 if row.get(field) is not None and str(row[field]).strip()]
        text = ". ".join(parts)
        namespaced_sid = f"{source.source_id_prefix}{sid}"
        if not text:
            # Empty text means no searchable representation; deactivate old vector.
            return self.outbox.enqueue("delete", namespaced_sid, None)
        # Store only the metadata fields explicitly configured for this source.
        # The source identity is already carried separately by the outbox's
        # source_id column (including its optional table-specific prefix).
        metadata = {f: row[f] for f in source.metadata_fields if f in row}
        return self.outbox.enqueue("upsert", namespaced_sid, text, metadata)

    def record_deleted(self, table: str, old_row: dict[str, Any]):
        source = self.sources.get(table)
        if source is None: return None
        sid = old_row.get(source.source_id_field)
        if sid is None: raise ValueError(f"{table} row missing embedding source ID {source.source_id_field!r}")
        return self.outbox.enqueue("delete", f"{source.source_id_prefix}{sid}", None)

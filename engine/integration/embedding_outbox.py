"""Durable P3 outbox for post-commit embedding synchronization.

The database transaction must enqueue only after its data commit succeeds. The
outbox is intentionally independent of Table/BufferPool ownership.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any


class EmbeddingOutboxError(RuntimeError):
    pass


class EmbeddingOutbox:
    FORMAT_VERSION = 1

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._events: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("format_version") != self.FORMAT_VERSION or not isinstance(data.get("events"), list):
                raise EmbeddingOutboxError("invalid embedding outbox format")
            self._events = data["events"]
        except EmbeddingOutboxError:
            raise
        except (OSError, ValueError, AttributeError) as exc:
            raise EmbeddingOutboxError(f"cannot load embedding outbox: {self.path}") from exc

    def _save_locked(self) -> None:
        payload = json.dumps({"format_version": self.FORMAT_VERSION, "events": self._events},
                             ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fd, tmp = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, self.path)
            try:
                dfd = os.open(self.path.parent, os.O_RDONLY)
                try: os.fsync(dfd)
                finally: os.close(dfd)
            except OSError:
                pass
        except Exception:
            try: os.unlink(tmp)
            except FileNotFoundError: pass
            raise

    def enqueue(self, operation: str, source_id: Any, *, text: str | None = None,
                metadata: dict[str, Any] | None = None, event_id: str | None = None) -> str:
        if operation not in {"UPSERT", "DELETE"}:
            raise ValueError("operation must be UPSERT or DELETE")
        sid = str(source_id)
        if not sid:
            raise ValueError("source_id must not be empty")
        if operation == "UPSERT" and (not isinstance(text, str) or not text.strip()):
            raise ValueError("UPSERT requires non-empty text")
        safe_metadata = json.loads(json.dumps(metadata or {}, ensure_ascii=False))
        eid = event_id or uuid.uuid4().hex
        event = {"event_id": eid, "operation": operation, "source_id": sid,
                 "text": text, "metadata": safe_metadata, "status": "PENDING"}
        with self._lock:
            if any(item["event_id"] == eid for item in self._events):
                return eid
            self._events.append(event)
            self._save_locked()
        return eid

    def pending(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(e) for e in self._events if e["status"] != "DONE"]

    def mark_done(self, event_id: str) -> None:
        with self._lock:
            for event in self._events:
                if event["event_id"] == event_id:
                    event["status"] = "DONE"
                    self._save_locked()
                    return
            raise KeyError(event_id)

    def drain(self, pipeline) -> dict[str, list[str]]:
        """Apply pending events; failures remain pending for retry after restart."""
        completed, failed = [], []
        for event in self.pending():
            try:
                if event["operation"] == "UPSERT":
                    pipeline.upsert(event["source_id"], event["text"], event["metadata"])
                else:
                    pipeline.delete(event["source_id"])
                self.mark_done(event["event_id"])
                completed.append(event["event_id"])
            except Exception:
                failed.append(event["event_id"])
        return {"completed": completed, "failed": failed}

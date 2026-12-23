"""Atomic JSON registry for the active embedding of each source record.

VectorStore is append-only today. This registry provides logical replacement
and deletion without changing P1's storage implementation: old vectors remain
as harmless historical records and only the registry's active vector is read.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any


class EmbeddingRegistryError(RuntimeError):
    pass


class EmbeddingRegistry:
    FORMAT_VERSION = 1

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._entries: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if payload.get("format_version") != self.FORMAT_VERSION:
                raise EmbeddingRegistryError("unsupported embedding registry format")
            entries = payload.get("entries")
            if not isinstance(entries, dict):
                raise EmbeddingRegistryError("invalid embedding registry entries")
            for source_id, entry in entries.items():
                if not isinstance(source_id, str) or not isinstance(entry, dict):
                    raise EmbeddingRegistryError("invalid embedding registry entry")
                if not isinstance(entry.get("active"), bool):
                    raise EmbeddingRegistryError(f"invalid active flag for {source_id!r}")
                if entry.get("active") and not isinstance(entry.get("vector_id"), str):
                    raise EmbeddingRegistryError(f"missing vector_id for {source_id!r}")
            self._entries = entries
        except EmbeddingRegistryError:
            raise
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            raise EmbeddingRegistryError(f"cannot read registry {self.path}") from exc

    def _save_locked(self) -> None:
        payload = {"format_version": self.FORMAT_VERSION, "entries": self._entries}
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        fd, temporary = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            # Best-effort directory fsync so the rename is durable on POSIX.
            try:
                dir_fd = os.open(self.path.parent, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise

    def put(self, source_id: str, vector_id: str, dimension: int, metadata: dict[str, Any]) -> int:
        source_id = str(source_id)
        if not source_id:
            raise ValueError("source_id must not be empty")
        if not vector_id:
            raise ValueError("vector_id must not be empty")
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        # Ensure metadata is JSON-serializable before changing registry state.
        safe_metadata = json.loads(json.dumps(metadata, ensure_ascii=False))
        with self._lock:
            previous = self._entries.get(source_id, {})
            generation = int(previous.get("generation", 0)) + 1
            self._entries[source_id] = {
                "active": True,
                "vector_id": vector_id,
                "dimension": int(dimension),
                "generation": generation,
                "metadata": safe_metadata,
            }
            try:
                self._save_locked()
            except Exception:
                if previous:
                    self._entries[source_id] = previous
                else:
                    self._entries.pop(source_id, None)
                raise
            return generation

    def deactivate(self, source_id: str) -> bool:
        source_id = str(source_id)
        with self._lock:
            previous = self._entries.get(source_id)
            if not previous or not previous.get("active", False):
                return False
            updated = dict(previous)
            updated["active"] = False
            self._entries[source_id] = updated
            try:
                self._save_locked()
            except Exception:
                self._entries[source_id] = previous
                raise
            return True

    def get(self, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._entries.get(str(source_id))
            return None if entry is None else json.loads(json.dumps(entry))

    def active_entries(self) -> list[tuple[str, dict[str, Any]]]:
        with self._lock:
            return [
                (source_id, json.loads(json.dumps(entry)))
                for source_id, entry in self._entries.items()
                if entry.get("active", False)
            ]

    def count_active(self) -> int:
        with self._lock:
            return sum(1 for entry in self._entries.values() if entry.get("active", False))

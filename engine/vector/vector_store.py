"""Persistent vector storage backed by FoodBridge's own slotted-page engine.

Each vector is stored as a BLOB-page record with its source-record identifier.
The index is intentionally a sequential scan in this P1 module; P2's HNSW
index is a separate layer and can be rebuilt from iter_vectors() after restart.
"""
from __future__ import annotations
import math, struct
from typing import Iterable, Iterator
from ..storage.page import PageType, PageFullError, PAGE_SIZE, HEADER_SIZE, SLOT_SIZE

_MAGIC = b"FBVS1"
_REC_HEAD = struct.Struct("<H H")  # source id bytes, vector dimension

class VectorStoreError(Exception): pass

class VectorStore:
    def __init__(self, name: str, buffer_pool, *, file_id: int | None = None):
        self.name, self.bp = name, buffer_pool
        self.file_id = file_id if file_id is not None else buffer_pool.disk.open_file(name)
        self._ensure_initialized()

    def _ensure_initialized(self):
        ids = self.bp.disk.data_page_ids(self.file_id)
        if not ids:
            page = self.bp.new_page(self.file_id, PageType.META)
            try: page.insert_record(_MAGIC)
            finally: self.bp.unpin_page(self.file_id, page.page_id, True)
            return
        page = self.bp.fetch_page(self.file_id, ids[0])
        try:
            try: marker = page.get_record(0)
            except (KeyError, IndexError): marker = b""
            if marker != _MAGIC: raise VectorStoreError("file is not a FoodBridge vector store")
        finally: self.bp.unpin_page(self.file_id, page.page_id, False)

    @staticmethod
    def _encode(source_id, vector: Iterable[float]) -> bytes:
        sid = str(source_id).encode("utf-8")
        values = [float(v) for v in vector]
        if not sid or len(sid) > 65535: raise ValueError("source_id must encode to 1..65535 UTF-8 bytes")
        if not values or len(values) > 65535: raise ValueError("vector dimension must be 1..65535")
        if any(not math.isfinite(v) for v in values): raise ValueError("vector values must be finite")
        return _REC_HEAD.pack(len(sid), len(values)) + sid + struct.pack(f"<{len(values)}d", *values)

    @staticmethod
    def _decode(raw: bytes):
        if len(raw) < _REC_HEAD.size: raise VectorStoreError("corrupt vector record")
        slen, dim = _REC_HEAD.unpack_from(raw)
        end = _REC_HEAD.size + slen
        if not slen or not dim or end + dim * 8 != len(raw): raise VectorStoreError("corrupt vector record lengths")
        try: sid = raw[_REC_HEAD.size:end].decode("utf-8")
        except UnicodeDecodeError as exc: raise VectorStoreError("invalid source id encoding") from exc
        vec = struct.unpack_from(f"<{dim}d", raw, end)
        return sid, tuple(vec)

    def add(self, source_id, vector: Iterable[float]) -> tuple[int, int]:
        raw = self._encode(source_id, vector)
        if len(raw) + SLOT_SIZE > PAGE_SIZE - HEADER_SIZE:
            raise ValueError("vector record is too large for a 4096-byte page")
        page_ids = self.bp.disk.data_page_ids(self.file_id)
        # First data page is metadata; append to the last data page if possible.
        for pid in reversed(page_ids[1:]):
            page = self.bp.fetch_page(self.file_id, pid)
            try:
                try: slot = page.insert_record(raw)
                except PageFullError: continue
                self.bp.unpin_page(self.file_id, pid, True)
                return pid, slot
            except Exception:
                self.bp.unpin_page(self.file_id, pid, False)
                raise
            finally:
                # If insertion succeeded, it was already unpinned above.
                if self.bp.pin_count(self.file_id, pid):
                    self.bp.unpin_page(self.file_id, pid, False)
        page = self.bp.new_page(self.file_id, PageType.BLOB)
        try:
            try:
                slot = page.insert_record(raw)
            except PageFullError as exc:
                raise ValueError("vector record is too large for a 4096-byte page") from exc
            pid = page.page_id
        finally: self.bp.unpin_page(self.file_id, page.page_id, True)
        return pid, slot

    insert = add

    def iter_vectors(self) -> Iterator[tuple[str, tuple[float, ...]]]:
        for pid in self.bp.disk.data_page_ids(self.file_id)[1:]:
            page = self.bp.fetch_page(self.file_id, pid)
            try: records = list(page.records())
            finally: self.bp.unpin_page(self.file_id, pid, False)
            for _slot, raw in records: yield self._decode(raw)

    def get(self, source_id) -> tuple[float, ...] | None:
        wanted = str(source_id)
        for sid, vector in self.iter_vectors():
            if sid == wanted: return vector
        return None

    def get_by_source(self, source_id): return self.get(source_id)

    def count(self) -> int: return sum(1 for _ in self.iter_vectors())

    def close(self): self.bp.flush_all(); self.bp.disk.sync()

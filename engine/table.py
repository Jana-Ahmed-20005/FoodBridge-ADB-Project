"""Unified table API over row or column layout.  Owner: P3

Everything above storage (indexes, query executor) talks only to Table.
"""
from typing import Iterator
from .storage.buffer_pool import BufferPool
from .storage.record import Schema


class Table:
    def __init__(self, name: str, schema: Schema, buffer_pool: BufferPool, layout: str = "row"):
        if layout not in ("row", "column"):
            raise ValueError("layout must be 'row' or 'column'")
        self.name = name
        self.schema = schema
        self.layout = layout
        self.bp = buffer_pool
        self.store = None  # HeapFile or ColumnStore

    def insert(self, record: dict): raise NotImplementedError
    def get(self, rid) -> dict: raise NotImplementedError
    def delete(self, rid) -> None: raise NotImplementedError
    def scan(self, columns: list[str] | None = None) -> Iterator: raise NotImplementedError

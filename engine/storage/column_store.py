"""Column-oriented layout: one file per column.  Owner: P3

Fixed-width column: row i -> page i // values_per_page, position i % values_per_page.
VARCHAR column: offset array + data area per page.
Deletes: separate deletion bitmap.
"""
from typing import Iterator
from .buffer_pool import BufferPool
from .record import Schema


class ColumnStore:
    def __init__(self, name: str, schema: Schema, buffer_pool: BufferPool):
        self.name = name
        self.schema = schema
        self.bp = buffer_pool
        self.num_rows = 0

    def insert(self, record: dict) -> int: raise NotImplementedError
    def get_row(self, row_id: int) -> dict: raise NotImplementedError
    def scan_column(self, col: str) -> Iterator: raise NotImplementedError
    def scan_columns(self, cols: list[str]) -> Iterator[dict]: raise NotImplementedError
    def delete(self, row_id: int) -> None: raise NotImplementedError

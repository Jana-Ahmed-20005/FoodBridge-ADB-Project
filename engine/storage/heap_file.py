"""Row-oriented layout.  Owner: P3"""
from typing import Iterator, NamedTuple
from .buffer_pool import BufferPool
from .record import Schema


class RID(NamedTuple):
    page_id: int
    slot_id: int


class HeapFile:
    def __init__(self, name: str, schema: Schema, buffer_pool: BufferPool):
        self.name = name
        self.schema = schema
        self.bp = buffer_pool
        self.free_space_map: dict[int, int] = {}   # page_id -> free bytes

    def insert(self, record: dict) -> RID: raise NotImplementedError
    def get(self, rid: RID) -> dict: raise NotImplementedError
    def update(self, rid: RID, record: dict) -> RID: raise NotImplementedError
    def delete(self, rid: RID) -> None: raise NotImplementedError
    def scan(self) -> Iterator[tuple[RID, dict]]: raise NotImplementedError

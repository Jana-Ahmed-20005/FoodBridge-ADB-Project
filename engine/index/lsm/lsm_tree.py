"""LSM Tree.  Owner: P2

get: memtable -> SSTables newest to oldest.
Compaction: when level 0 has `l0_limit` tables, merge into level 1.
Limitation (fixed by WAL in M4): memtable lost on crash before flush.
"""
from typing import Iterator
from .memtable import MemTable


class LSMTree:
    def __init__(self, name: str, data_dir: str, l0_limit: int = 4):
        self.name = name
        self.data_dir = data_dir
        self.memtable = MemTable()
        self.levels: list[list] = [[], []]
        self.l0_limit = l0_limit

    def put(self, key, value) -> None: raise NotImplementedError
    def get(self, key): raise NotImplementedError
    def delete(self, key) -> None: raise NotImplementedError
    def range_scan(self, lo, hi) -> Iterator: raise NotImplementedError
    def flush(self) -> None: raise NotImplementedError
    def compact(self) -> None: raise NotImplementedError

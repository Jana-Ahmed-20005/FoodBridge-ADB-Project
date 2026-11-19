"""B+ Tree whose nodes are pages in the buffer pool.  Owner: P1

Internal: [p0, k1, p1, k2, p2, ...]
Leaf:     [(key, RID), ...] + next_leaf_page_id
Meta page stores root_page_id. Order derived from page size and key size.
Duplicates: composite key (key, RID).
Delete: no merge/redistribute (documented limitation).
"""
from typing import Iterator
from ..storage.buffer_pool import BufferPool


class BPlusTree:
    def __init__(self, name: str, buffer_pool: BufferPool, key_type: str):
        self.name = name
        self.bp = buffer_pool
        self.key_type = key_type
        self.root_page_id: int | None = None

    def insert(self, key, rid) -> None: raise NotImplementedError
    def search(self, key) -> list: raise NotImplementedError
    def range_search(self, lo, hi) -> Iterator: raise NotImplementedError
    def delete(self, key, rid) -> None: raise NotImplementedError

    # helpers
    def _find_leaf(self, key) -> int: raise NotImplementedError
    def _split_leaf(self, page_id: int): raise NotImplementedError
    def _split_internal(self, page_id: int): raise NotImplementedError

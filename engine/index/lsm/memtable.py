"""In-memory sorted write buffer.  Owner: P2"""
import bisect

TOMBSTONE = object()


class MemTable:
    def __init__(self, max_entries: int = 10_000):
        self.keys: list = []
        self.values: dict = {}
        self.max_entries = max_entries

    def put(self, key, value) -> None: raise NotImplementedError
    def get(self, key): raise NotImplementedError
    def delete(self, key) -> None: raise NotImplementedError   # stores TOMBSTONE
    def is_full(self) -> bool: return len(self.keys) >= self.max_entries
    def items(self): raise NotImplementedError                 # sorted (key, value)

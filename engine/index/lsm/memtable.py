"""MemTable: the in-memory, sorted part of the LSM tree.

Owner: P2

Every write lands here first, which is why LSM writes are fast: no disk I/O,
just an insert into a sorted list. When the table gets big enough the LSM tree
writes it out as one SSTable and starts a fresh one.

A delete doesn't remove anything. It stores TOMBSTONE, a marker that says
"this key was deleted". The marker has to survive into the SSTables, otherwise
an older SSTable that still has the key would make it reappear on reads.
"""
import bisect


class _Tombstone:
    def __repr__(self):
        return "TOMBSTONE"


TOMBSTONE = _Tombstone()


class MemTable:
    def __init__(self, max_entries: int = 10_000, max_bytes: int = 4 * 1024 * 1024):
        self.keys: list = []        # kept sorted, for range scans and flushing
        self.values: dict = {}      # key -> value or TOMBSTONE, for fast lookups
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.approx_bytes = 0       # rough size; only used to decide when to flush

    def put(self, key, value) -> None:
        if value is None:
            raise ValueError("None can't be stored; use delete() to remove a key")
        self._set(key, value)

    def delete(self, key) -> None:
        self._set(key, TOMBSTONE)

    def get(self, key):
        """Return the value, TOMBSTONE if deleted here, or None if never seen."""
        return self.values.get(key)

    def is_full(self) -> bool:
        return len(self.keys) >= self.max_entries or self.approx_bytes >= self.max_bytes

    def items(self, lo=None, hi=None):
        """Yield (key, value) in key order, lo <= key <= hi (None = unbounded).

        Tombstones are included: the caller decides what they mean.
        """
        start = 0 if lo is None else bisect.bisect_left(self.keys, lo)
        for i in range(start, len(self.keys)):
            key = self.keys[i]
            if hi is not None and key > hi:
                break
            yield key, self.values[key]

    def __len__(self):
        return len(self.keys)

    def _set(self, key, value) -> None:
        if key is None:
            raise ValueError("Keys can't be None")
        if key not in self.values:
            bisect.insort(self.keys, key)
        self.values[key] = value
        # Good enough for a flush threshold; exact sizes come from the SSTable writer.
        self.approx_bytes += len(repr(key)) + (len(repr(value)) if value is not TOMBSTONE else 0)

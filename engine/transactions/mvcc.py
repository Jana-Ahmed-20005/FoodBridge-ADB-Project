"""Small in-memory MVCC foundation. Storage persistence is a later integration step."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Version:
    value: Any
    created_ts: int
    deleted: bool = False


class MVCCStore:
    """Version chains keyed by (table, logical_key).

    A transaction sees the newest committed version whose timestamp is <= its
    snapshot timestamp. Writes are published only at commit. This class is an
    isolated MVCC primitive; it does not yet replace Table/HeapFile storage.
    """
    def __init__(self):
        self._versions: dict[tuple[str, Any], list[Version]] = {}
        self._clock = 0

    @property
    def clock(self) -> int:
        return self._clock

    def read(self, table: str, key: Any, snapshot_ts: int):
        chain = self._versions.get((table, key), ())
        for version in reversed(chain):
            if version.created_ts <= snapshot_ts:
                return None if version.deleted else version.value
        return None

    def publish(self, writes: dict[tuple[str, Any], tuple[Any, bool]]) -> int:
        """Atomically publish one transaction's staged key/value changes."""
        self._clock += 1
        commit_ts = self._clock
        for key, (value, deleted) in writes.items():
            self._versions.setdefault(key, []).append(Version(value, commit_ts, deleted))
        return commit_ts

    def versions(self, table: str, key: Any) -> tuple[Version, ...]:
        return tuple(self._versions.get((table, key), ()))

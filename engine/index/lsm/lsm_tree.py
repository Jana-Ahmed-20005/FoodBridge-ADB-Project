"""LSM Tree (Log-Structured Merge tree): an index built for heavy writes.

Owner: P2

Why it exists in FoodBridge: temperature_readings gets a reading from every
sensor every minute, and inventory_events is an append-only log. A B+ Tree
would update pages in place for every single insert. The LSM tree instead:

  1. puts every write into the MemTable (memory only, very fast),
  2. when the MemTable is full, writes it out as one sorted SSTable (one
     sequential file write instead of thousands of random page updates),
  3. when level 0 has too many SSTables, merges them into level 1
     (compaction), dropping overwritten values and deleted keys.

Levels used here:
    level 0: SSTables straight from flushes. Their key ranges overlap, so a
             lookup has to check them newest -> oldest.
    level 1: one SSTable, the result of the last compaction.
Real systems have more levels; two are enough to show the idea and measure it.

Reads check, in order: MemTable -> level 0 (newest first) -> level 1. The first
place that knows the key wins, and TOMBSTONE means "deleted".

On disk, everything lives in <data_dir>/<name>/:
    MANIFEST                which SSTables belong to which level (JSON metadata)
    L0-000001.sst, ...      the SSTables

Known limitation until M4: the MemTable only lives in memory. close() flushes
it, but a crash before that loses the most recent writes. The write-ahead log
in M4 fixes this.
"""
import heapq
import json
import os
from dataclasses import dataclass
from typing import Iterator

from .memtable import TOMBSTONE, MemTable
from .sstable import SSTable

MANIFEST = "MANIFEST"


@dataclass
class LSMStats:
    puts: int = 0
    deletes: int = 0
    gets: int = 0
    flushes: int = 0
    compactions: int = 0
    memtable_hits: int = 0

    def as_dict(self, tree: "LSMTree") -> dict:
        tables = tree.all_tables()
        return {
            **self.__dict__,
            "block_reads": sum(t.block_reads for t in tables),
            "bloom_negatives": sum(t.bloom_negatives for t in tables),
            "l0_tables": len(tree.levels[0]),
            "l1_tables": len(tree.levels[1]),
            "disk_bytes": sum(t.file_size for t in tables),
        }


class LSMTree:
    def __init__(self, name: str, data_dir: str, l0_limit: int = 4,
                 memtable_entries: int = 10_000, memtable_bytes: int = 4 * 1024 * 1024,
                 bloom_fp_rate: float = 0.01):
        if l0_limit < 1:
            raise ValueError("l0_limit must be at least 1")

        self.name = name
        self.data_dir = data_dir
        self.dir = os.path.join(data_dir, name)
        self.l0_limit = l0_limit
        self.bloom_fp_rate = bloom_fp_rate
        self._memtable_entries = memtable_entries
        self._memtable_bytes = memtable_bytes

        self.memtable = self._new_memtable()
        self.levels: list[list[SSTable]] = [[], []]   # level 0 is ordered oldest -> newest
        self.stats = LSMStats()
        self._next_file_no = 1

        os.makedirs(self.dir, exist_ok=True)
        self._load_manifest()

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    def put(self, key, value) -> None:
        self.memtable.put(key, value)
        self.stats.puts += 1
        if self.memtable.is_full():
            self.flush()

    def delete(self, key) -> None:
        # Always write a tombstone, even if the key looks absent: an older
        # SSTable might still hold it.
        self.memtable.delete(key)
        self.stats.deletes += 1
        if self.memtable.is_full():
            self.flush()

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def get(self, key):
        """Return the current value for key, or None if missing or deleted."""
        self.stats.gets += 1

        value = self.memtable.get(key)
        if value is not None:
            self.stats.memtable_hits += 1
            return None if value is TOMBSTONE else value

        for table in self._tables_newest_first():
            value = table.get(key)
            if value is not None:
                return None if value is TOMBSTONE else value

        return None

    def range_scan(self, lo=None, hi=None) -> Iterator:
        """Yield (key, value) for live keys with lo <= key <= hi, in key order.

        Every source (MemTable and each SSTable) is already sorted, so we do a
        k-way merge. When several sources have the same key, the newest one
        wins; if that newest version is a tombstone the key is skipped.
        """
        sources = [list(self.memtable.items(lo, hi))]
        sources += [t.scan(lo, hi) for t in self._tables_newest_first()]

        for key, value in _merge_newest_wins(sources):
            if value is not TOMBSTONE:
                yield key, value

    def items(self) -> Iterator:
        return self.range_scan()

    # ------------------------------------------------------------------
    # Flush and compaction
    # ------------------------------------------------------------------

    def flush(self) -> None:
        """Write the MemTable to a new level-0 SSTable."""
        if len(self.memtable) == 0:
            return

        path = self._new_table_path(level=0)
        table = SSTable.write(path, list(self.memtable.items()), fp_rate=self.bloom_fp_rate)
        self.levels[0].append(table)
        self._save_manifest()

        self.memtable = self._new_memtable()
        self.stats.flushes += 1

        if len(self.levels[0]) >= self.l0_limit:
            self.compact()

    def compact(self) -> None:
        """Merge all of level 0 and level 1 into a single new level-1 SSTable.

        Level 1 is the bottom level, so nothing older exists below it. That
        means tombstones can finally be dropped here: there is no older copy
        left for them to hide.
        """
        old_tables = self.levels[0] + self.levels[1]
        if not old_tables:
            return

        sources = [t.scan() for t in self._tables_newest_first()]
        live = [(key, value) for key, value in _merge_newest_wins(sources)
                if value is not TOMBSTONE]

        new_levels = [[], []]
        if live:
            path = self._new_table_path(level=1)
            new_levels[1].append(SSTable.write(path, live, fp_rate=self.bloom_fp_rate))

        # Switch the manifest first, delete old files after. If we crash in
        # between, the old files are just orphans that _load_manifest cleans up.
        self.levels = new_levels
        self._save_manifest()
        for t in old_tables:
            _remove_quietly(t.path)

        self.stats.compactions += 1

    def close(self) -> None:
        self.flush()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    def all_tables(self) -> list[SSTable]:
        return self.levels[0] + self.levels[1]

    def stats_dict(self) -> dict:
        return self.stats.as_dict(self)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _new_memtable(self) -> MemTable:
        return MemTable(self._memtable_entries, self._memtable_bytes)

    def _tables_newest_first(self) -> list[SSTable]:
        return list(reversed(self.levels[0])) + self.levels[1]

    def _new_table_path(self, level: int) -> str:
        name = f"L{level}-{self._next_file_no:06d}.sst"
        self._next_file_no += 1
        return os.path.join(self.dir, name)

    def _save_manifest(self) -> None:
        manifest = {
            "next_file_no": self._next_file_no,
            "levels": [[os.path.basename(t.path) for t in level] for level in self.levels],
        }
        tmp = os.path.join(self.dir, MANIFEST + ".tmp")
        with open(tmp, "w") as f:
            json.dump(manifest, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, os.path.join(self.dir, MANIFEST))

    def _load_manifest(self) -> None:
        path = os.path.join(self.dir, MANIFEST)
        listed = set()

        if os.path.exists(path):
            with open(path) as f:
                manifest = json.load(f)
            self._next_file_no = manifest["next_file_no"]
            self.levels = [
                [SSTable(os.path.join(self.dir, name)) for name in level]
                for level in manifest["levels"]
            ]
            listed = {name for level in manifest["levels"] for name in level}

        # Anything not in the manifest is left over from a crash (a flush or a
        # compaction that never finished) and can be deleted safely.
        for name in os.listdir(self.dir):
            if name.endswith((".sst", ".tmp")) and name not in listed:
                _remove_quietly(os.path.join(self.dir, name))


def _merge_newest_wins(sources):
    """Merge sorted (key, value) streams; sources[0] is the newest.

    Every source is already sorted, so heapq.merge gives one sorted stream.
    Sorting on (key, source position) puts the newest version of each key
    first; the older versions right behind it are skipped. Tombstones are
    passed through so the caller decides what to do with them.
    """
    def tagged(source, priority):
        for key, value in source:
            yield key, priority, value

    merged = heapq.merge(*(tagged(src, p) for p, src in enumerate(sources)),
                         key=lambda item: (item[0], item[1]))

    previous = _NOTHING
    for key, _priority, value in merged:
        if previous is not _NOTHING and key == previous:
            continue
        previous = key
        yield key, value


_NOTHING = object()


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass

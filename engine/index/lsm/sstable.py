"""SSTable: an immutable, sorted file of key/value entries.

Owner: P2

Once written, an SSTable is never modified. Updates and deletes go into newer
SSTables, and compaction later merges old ones away. Never modifying files is
what makes the LSM write path simple and crash-friendly.

File layout
-----------
    | data blocks | sparse index | bloom filter | footer (40 bytes) |

Data block: entries packed back to back until the block reaches ~4 KB.
    entry = key_len (u32) | key | flag (u8: 0 = value, 1 = tombstone)
            | value_len (u32) | value

Sparse index: one entry per block, not per key.
    count (u32), then for each block: key_len (u32) | first key | offset (u64) | size (u32)
A lookup binary-searches this small index (kept in memory) and then reads
exactly one block from disk.

Bloom filter: lets get() skip the file without reading any block.

Footer: magic | index offset/size | bloom offset/size | entry count
"""
import bisect
import os
import struct
from typing import Iterator

from . import serde
from .bloom import BloomFilter
from .memtable import TOMBSTONE

MAGIC = b"FBSST001"
_FOOTER = "<8sQIQIQ"
_FOOTER_SIZE = struct.calcsize(_FOOTER)   # 40 bytes
BLOCK_SIZE = 4096

_FLAG_VALUE = 0
_FLAG_TOMBSTONE = 1


class SSTable:
    def __init__(self, path: str):
        """Open an existing SSTable: load its footer, index and bloom filter."""
        self.path = path
        self.block_reads = 0       # how many data blocks we read from disk
        self.bloom_negatives = 0   # how many lookups the bloom filter saved

        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            if file_size < _FOOTER_SIZE:
                raise ValueError(f"{path} is too small to be an SSTable")

            f.seek(file_size - _FOOTER_SIZE)
            magic, index_off, index_size, bloom_off, bloom_size, count = \
                struct.unpack(_FOOTER, f.read(_FOOTER_SIZE))
            if magic != MAGIC:
                raise ValueError(f"{path} is not an SSTable")

            f.seek(index_off)
            index_raw = f.read(index_size)
            f.seek(bloom_off)
            self.bloom = BloomFilter.from_bytes(f.read(bloom_size))

        self.entry_count = count
        self.file_size = file_size
        self.first_keys: list = []
        self.block_offsets: list[int] = []
        self.block_sizes: list[int] = []
        self._parse_index(index_raw)

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    @classmethod
    def write(cls, path: str, sorted_items, expected_count: int | None = None,
              fp_rate: float = 0.01) -> "SSTable":
        """Write (key, value) pairs, already sorted by key, to a new SSTable.

        value may be TOMBSTONE. The file is written under a temporary name and
        renamed at the end, so a crash never leaves a half-written SSTable that
        looks valid.
        """
        items = sorted_items if isinstance(sorted_items, list) else list(sorted_items)
        bloom = BloomFilter.for_capacity(expected_count or len(items), fp_rate)

        tmp_path = path + ".tmp"
        index_entries = []          # (first_key_bytes, offset, size)
        block = bytearray()
        block_first_key = None
        offset = 0
        previous_key = None

        with open(tmp_path, "wb") as f:
            for key, value in items:
                if previous_key is not None and not previous_key < key:
                    raise ValueError("SSTable input must be strictly sorted by key")
                previous_key = key

                key_bytes = serde.encode(key)
                bloom.add(key_bytes)

                if value is TOMBSTONE:
                    flag, value_bytes = _FLAG_TOMBSTONE, b""
                else:
                    flag, value_bytes = _FLAG_VALUE, serde.encode(value)

                if block_first_key is None:
                    block_first_key = key_bytes
                block += struct.pack("<I", len(key_bytes)) + key_bytes
                block += struct.pack("<BI", flag, len(value_bytes)) + value_bytes

                if len(block) >= BLOCK_SIZE:
                    f.write(block)
                    index_entries.append((block_first_key, offset, len(block)))
                    offset += len(block)
                    block = bytearray()
                    block_first_key = None

            if block:
                f.write(block)
                index_entries.append((block_first_key, offset, len(block)))
                offset += len(block)

            index_raw = bytearray(struct.pack("<I", len(index_entries)))
            for first_key, block_off, size in index_entries:
                index_raw += struct.pack("<I", len(first_key)) + first_key
                index_raw += struct.pack("<QI", block_off, size)

            bloom_raw = bloom.to_bytes()
            index_off = offset
            bloom_off = index_off + len(index_raw)

            f.write(index_raw)
            f.write(bloom_raw)
            f.write(struct.pack(_FOOTER, MAGIC, index_off, len(index_raw),
                                bloom_off, len(bloom_raw), len(items)))
            f.flush()
            os.fsync(f.fileno())

        os.replace(tmp_path, path)
        return cls(path)

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def get(self, key):
        """Return the value, TOMBSTONE, or None if the key isn't in this file."""
        if not self.first_keys:
            return None

        if not self.bloom.might_contain(serde.encode(key)):
            self.bloom_negatives += 1
            return None

        # The key can only be in the last block whose first key is <= key.
        block_no = bisect.bisect_right(self.first_keys, key) - 1
        if block_no < 0:
            return None

        for k, v in self._read_block(block_no):
            if k == key:
                return v
            if k > key:
                break
        return None

    def scan(self, lo=None, hi=None) -> Iterator:
        """Yield (key, value) with lo <= key <= hi, in order. Tombstones included."""
        if not self.first_keys:
            return

        start = 0
        if lo is not None:
            start = max(0, bisect.bisect_right(self.first_keys, lo) - 1)

        for block_no in range(start, len(self.first_keys)):
            if hi is not None and self.first_keys[block_no] > hi:
                return
            for k, v in self._read_block(block_no):
                if lo is not None and k < lo:
                    continue
                if hi is not None and k > hi:
                    return
                yield k, v

    def min_key(self):
        return self.first_keys[0] if self.first_keys else None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _parse_index(self, raw: bytes) -> None:
        (count,) = struct.unpack_from("<I", raw, 0)
        pos = 4
        for _ in range(count):
            (klen,) = struct.unpack_from("<I", raw, pos)
            pos += 4
            key = serde.decode(raw[pos:pos + klen])
            pos += klen
            block_off, size = struct.unpack_from("<QI", raw, pos)
            pos += 12
            self.first_keys.append(key)
            self.block_offsets.append(block_off)
            self.block_sizes.append(size)

    def _read_block(self, block_no: int):
        with open(self.path, "rb") as f:
            f.seek(self.block_offsets[block_no])
            data = f.read(self.block_sizes[block_no])
        self.block_reads += 1

        pos = 0
        entries = []
        while pos < len(data):
            (klen,) = struct.unpack_from("<I", data, pos)
            pos += 4
            key = serde.decode(data[pos:pos + klen])
            pos += klen
            flag, vlen = struct.unpack_from("<BI", data, pos)
            pos += 5
            if flag == _FLAG_TOMBSTONE:
                value = TOMBSTONE
            else:
                value = serde.decode(data[pos:pos + vlen])
            pos += vlen
            entries.append((key, value))
        return entries

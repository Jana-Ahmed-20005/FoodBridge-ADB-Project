"""Tests for SSTables, the MemTable and the key encoding (M2, P2)."""
import pytest

from engine.index.lsm import serde
from engine.index.lsm.memtable import TOMBSTONE, MemTable
from engine.index.lsm.sstable import SSTable


# ---- serde ---------------------------------------------------------------

@pytest.mark.parametrize("value", [
    0, -5, 2**62, 3.25, True, False, "", "Dairy", "مخزن", b"\x00\xff",
    ("S-17", 1732100000), (1, (2, "x")), (),
])
def test_serde_roundtrip(value):
    assert serde.decode(serde.encode(value)) == value
    assert type(serde.decode(serde.encode(value))) is type(value)


def test_serde_rejects_unsupported_types():
    with pytest.raises(TypeError):
        serde.encode({"a": 1})
    with pytest.raises(TypeError):
        serde.encode(None)


# ---- memtable ------------------------------------------------------------

def test_memtable_keeps_keys_sorted_and_latest_value():
    m = MemTable()
    for k in [5, 1, 3, 1]:
        m.put(k, f"v{k}")
    m.put(3, "new")
    assert list(m.items()) == [(1, "v1"), (3, "new"), (5, "v5")]


def test_memtable_delete_leaves_a_tombstone():
    m = MemTable()
    m.put("a", 1)
    m.delete("a")
    m.delete("never-existed")
    assert m.get("a") is TOMBSTONE
    assert m.get("never-existed") is TOMBSTONE
    assert m.get("other") is None


def test_memtable_range():
    m = MemTable()
    for k in range(10):
        m.put(k, k)
    assert [k for k, _ in m.items(3, 6)] == [3, 4, 5, 6]
    assert [k for k, _ in m.items(None, 1)] == [0, 1]
    assert [k for k, _ in m.items(8)] == [8, 9]


def test_memtable_full():
    m = MemTable(max_entries=3)
    for k in range(3):
        assert not m.is_full()
        m.put(k, k)
    assert m.is_full()


def test_memtable_rejects_none():
    with pytest.raises(ValueError):
        MemTable().put("a", None)


# ---- sstable -------------------------------------------------------------

def build(tmp_path, n=5000, name="t.sst"):
    items = [((f"S-{i % 50:02d}", i), (i, i % 7)) for i in range(n)]
    items.sort()
    return SSTable.write(str(tmp_path / name), items), dict(items)


def test_sstable_point_lookups(tmp_path):
    table, ref = build(tmp_path)
    assert len(table.first_keys) > 1                 # really several blocks
    for key, value in list(ref.items())[::97]:
        assert table.get(key) == value
    assert table.get(("S-99", 1)) is None


def test_sstable_lookup_reads_one_block(tmp_path):
    table, ref = build(tmp_path)
    key = list(ref)[2500]
    table.block_reads = 0
    table.get(key)
    assert table.block_reads == 1


def test_bloom_filter_skips_missing_keys(tmp_path):
    table, _ = build(tmp_path)
    misses = [("NOPE", i) for i in range(1000)]
    for k in misses:
        assert table.get(k) is None
    assert table.bloom_negatives > 950               # most skipped without I/O


def test_sstable_range_scan(tmp_path):
    table, ref = build(tmp_path)
    lo, hi = ("S-10", 0), ("S-12", 10**9)
    expected = [(k, v) for k, v in sorted(ref.items()) if lo <= k <= hi]
    assert list(table.scan(lo, hi)) == expected
    assert len(list(table.scan())) == len(ref)


def test_sstable_survives_reopen_and_keeps_tombstones(tmp_path):
    path = str(tmp_path / "x.sst")
    SSTable.write(path, [(1, "a"), (2, TOMBSTONE), (3, "c")])
    table = SSTable(path)
    assert table.get(2) is TOMBSTONE
    assert list(table.scan()) == [(1, "a"), (2, TOMBSTONE), (3, "c")]
    assert table.entry_count == 3


def test_sstable_requires_sorted_input(tmp_path):
    with pytest.raises(ValueError):
        SSTable.write(str(tmp_path / "bad.sst"), [(2, "b"), (1, "a")])
    assert not (tmp_path / "bad.sst").exists()


def test_not_an_sstable(tmp_path):
    (tmp_path / "junk.sst").write_bytes(b"x" * 100)
    with pytest.raises(ValueError):
        SSTable(str(tmp_path / "junk.sst"))

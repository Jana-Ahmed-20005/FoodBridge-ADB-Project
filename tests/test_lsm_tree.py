"""Tests for the LSM tree (M2, P2)."""
import os
import random

import pytest

from engine.index.lsm.lsm_tree import LSMTree


def small_tree(tmp_path, **kw):
    # Tiny MemTable so flushes and compactions actually happen in tests.
    kw.setdefault("memtable_entries", 50)
    kw.setdefault("l0_limit", 3)
    return LSMTree("readings", str(tmp_path), **kw)


def test_put_and_get(tmp_path):
    t = small_tree(tmp_path)
    t.put(("S-1", 100), 4.5)
    assert t.get(("S-1", 100)) == 4.5
    assert t.get(("S-1", 101)) is None


def test_overwrite_returns_newest_value_across_flushes(tmp_path):
    t = small_tree(tmp_path)
    t.put("k", "old")
    t.flush()
    t.put("k", "new")
    assert t.get("k") == "new"
    t.flush()
    assert t.get("k") == "new"


def test_delete_hides_older_value_in_sstables(tmp_path):
    t = small_tree(tmp_path)
    t.put("k", "v")
    t.flush()                       # "v" is now on disk
    t.delete("k")                   # tombstone in memory
    assert t.get("k") is None
    t.flush()                       # tombstone on disk too
    assert t.get("k") is None
    assert "k" not in dict(t.items())


def test_flush_and_compaction_happen_automatically(tmp_path):
    t = small_tree(tmp_path)
    for i in range(500):
        t.put(i, i)
    s = t.stats_dict()
    assert s["flushes"] >= 9
    assert s["compactions"] >= 3
    assert s["l0_tables"] < 3
    assert all(t.get(i) == i for i in range(500))


def test_compaction_drops_tombstones_and_old_versions(tmp_path):
    t = small_tree(tmp_path, memtable_entries=1000)
    for i in range(100):
        t.put(i, "v1")
    t.flush()
    for i in range(100):
        t.put(i, "v2")
    for i in range(0, 100, 2):
        t.delete(i)
    t.flush()
    t.compact()
    assert len(t.levels[0]) == 0 and len(t.levels[1]) == 1
    assert t.levels[1][0].entry_count == 50        # only live keys remain
    assert dict(t.items()) == {i: "v2" for i in range(1, 100, 2)}


def test_deleting_everything_leaves_no_files(tmp_path):
    t = small_tree(tmp_path)
    for i in range(10):
        t.put(i, i)
    t.flush()
    for i in range(10):
        t.delete(i)
    t.flush()
    t.compact()
    assert t.all_tables() == []
    assert [f for f in os.listdir(t.dir) if f.endswith(".sst")] == []


def test_range_scan_merges_memory_and_disk(tmp_path):
    t = small_tree(tmp_path)
    for i in range(0, 300, 3):
        t.put(i, "a")
    t.flush()
    for i in range(0, 300, 5):
        t.put(i, "b")               # some overwrite, some new
    t.delete(30)
    got = list(t.range_scan(20, 60))
    expected = {}
    for i in range(0, 300, 3):
        expected[i] = "a"
    for i in range(0, 300, 5):
        expected[i] = "b"
    del expected[30]
    assert got == [(k, expected[k]) for k in sorted(expected) if 20 <= k <= 60]


def test_composite_keys_scan_one_sensor(tmp_path):
    """The real FoodBridge use: all readings of one sensor in a time window."""
    t = small_tree(tmp_path)
    for ts in range(0, 600, 60):
        for sensor in ("S-01", "S-02", "S-03"):
            t.put((sensor, ts), 4.0)
    window = list(t.range_scan(("S-02", 120), ("S-02", 300)))
    assert [k for k, _ in window] == [("S-02", ts) for ts in range(120, 301, 60)]


def test_data_survives_close_and_reopen(tmp_path):
    t = small_tree(tmp_path)
    for i in range(237):
        t.put(i, f"v{i}")
    t.delete(5)
    t.close()                       # flushes the MemTable

    t2 = small_tree(tmp_path)
    assert t2.get(5) is None
    assert t2.get(236) == "v236"
    assert len(list(t2.items())) == 236


def test_unflushed_writes_are_lost_on_crash(tmp_path):
    """Documented limitation until the WAL arrives in M4."""
    t = small_tree(tmp_path, memtable_entries=1000)
    t.put("on-disk", 1)
    t.flush()
    t.put("in-memory-only", 2)
    # no close(): simulate the process dying
    t2 = small_tree(tmp_path)
    assert t2.get("on-disk") == 1
    assert t2.get("in-memory-only") is None


def test_leftover_files_from_a_crash_are_cleaned_up(tmp_path):
    t = small_tree(tmp_path)
    t.put(1, 1)
    t.close()
    junk = os.path.join(t.dir, "L0-999999.sst")
    with open(junk, "wb") as f:
        f.write(b"half written")
    small_tree(tmp_path)
    assert not os.path.exists(junk)


def test_bloom_filters_save_reads(tmp_path):
    t = small_tree(tmp_path, l0_limit=100)          # keep several L0 tables
    for i in range(400):
        t.put(i, i)
    t.flush()
    for i in range(400):
        assert t.get(i) == i
    s = t.stats_dict()
    # Each lookup touches about one block: the other tables are skipped
    # by their bloom filters.
    assert s["block_reads"] < 400 * 1.3
    assert s["bloom_negatives"] > 400 * 3


def test_matches_a_dict_under_random_operations(tmp_path):
    """The main correctness test: thousands of random ops vs a plain dict."""
    rng = random.Random(42)
    t = small_tree(tmp_path, memtable_entries=64, l0_limit=4)
    ref = {}
    for step in range(20_000):
        key = rng.randrange(2000)
        op = rng.random()
        if op < 0.6:
            t.put(key, step)
            ref[key] = step
        elif op < 0.8:
            t.delete(key)
            ref.pop(key, None)
        else:
            assert t.get(key) == ref.get(key)
        if step % 5000 == 4999:
            lo, hi = sorted(rng.sample(range(2000), 2))
            assert list(t.range_scan(lo, hi)) == sorted((k, v) for k, v in ref.items() if lo <= k <= hi)

    assert dict(t.items()) == ref
    t.close()
    assert dict(small_tree(tmp_path).items()) == ref

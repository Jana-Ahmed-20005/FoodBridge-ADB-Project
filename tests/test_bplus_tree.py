"""Tests for bplus_tree (M2). Owner: P1

Most tests run on SimpleBufferPool (a tiny LRU pool defined below) so the tree
can be verified independently of P2's BufferPool; the `real` variant of the
`make_tree` fixture runs the same tests on the project's BufferPool and is
skipped automatically until that class is implemented.
"""
import bisect
import math
import os
import random
from collections import OrderedDict

import pytest

from engine.index.bplus_tree import BPlusTree, MAX_NODE_BYTES
from engine.storage.buffer_pool import BufferPool
from engine.storage.disk_manager import DiskManager
from engine.storage.heap_file import RID
from engine.storage.page import Page, PageType, PAGE_SIZE

N_OPS = int(os.environ.get("BPTREE_RANDOM_OPS", "100000"))


class SimpleBufferPool:
    """Minimal LRU buffer pool with the same API as engine.storage.BufferPool."""

    def __init__(self, disk, num_frames=8):
        self.disk = disk
        self.num_frames = num_frames
        self.pages = OrderedDict()          # (file_id, page_id) -> [page, pins, dirty]

    def _make_room(self):
        while len(self.pages) >= self.num_frames:
            for key, (page, pins, dirty) in self.pages.items():
                if pins == 0:
                    if dirty:
                        self.disk.write_page(key[0], key[1], page.data)
                    del self.pages[key]
                    break
            else:
                raise RuntimeError("all frames pinned")

    def fetch_page(self, file_id, page_id):
        key = (file_id, page_id)
        if key in self.pages:
            self.pages.move_to_end(key)
        else:
            self._make_room()
            data = self.disk.read_page(file_id, page_id)
            self.pages[key] = [Page(page_id, data=data), 0, False]
        self.pages[key][1] += 1
        return self.pages[key][0]

    def unpin_page(self, file_id, page_id, is_dirty):
        entry = self.pages[(file_id, page_id)]
        assert entry[1] > 0, "unpin of an unpinned page"
        entry[1] -= 1
        entry[2] = entry[2] or is_dirty

    def new_page(self, file_id):
        page_id = self.disk.allocate_page(file_id)
        return self.fetch_page(file_id, page_id)

    def flush_page(self, file_id, page_id):
        entry = self.pages[(file_id, page_id)]
        self.disk.write_page(file_id, page_id, entry[0].data)
        entry[2] = False

    def flush_all(self):
        for (fid, pid), entry in self.pages.items():
            if entry[2]:
                self.disk.write_page(fid, pid, entry[0].data)
                entry[2] = False

    def total_pins(self):
        return sum(e[1] for e in self.pages.values())


@pytest.fixture(params=["simple", "real"])
def make_tree(request, tmp_path):
    """Returns make(name, key_type, frames) -> tree. Also tracks pools for restarts."""
    state = {"disks": []}

    def new_pool(frames):
        disk = DiskManager(str(tmp_path))
        state["disks"].append(disk)
        if request.param == "simple":
            return SimpleBufferPool(disk, frames)
        pool = BufferPool(disk, frames)
        try:
            pool.new_page(disk.open_file("probe.tmp"))
        except NotImplementedError:
            pytest.skip("real BufferPool not implemented yet")
        return pool

    def make(name="idx", key_type="INT", frames=8):
        return BPlusTree(name, new_pool(frames), key_type)

    make.restart = lambda tree, frames=8: _restart(tree, state, new_pool, frames)
    yield make
    for d in state["disks"]:
        try:
            d.close()
        except Exception:
            pass


def _restart(tree, state, new_pool, frames):
    tree.flush()
    tree.bp.disk.close()
    return BPlusTree(tree.name, new_pool(frames), tree.key_type)


def rid(i):
    return RID(i // 100 + 1, i % 100)


def reference_range(ref, lo, hi):
    return [r for (k, r) in sorted(ref) if (lo is None or k >= lo) and (hi is None or k <= hi)]


# ----------------------------------------------------------------------
# Basics
# ----------------------------------------------------------------------

def test_empty_tree(make_tree):
    t = make_tree()

    assert t.search(5) == []
    assert list(t.range_search(0, 100)) == []
    assert list(t.range_search(None, None)) == []
    assert t.height() == 1
    assert t.delete(5, rid(1)) is False


def test_insert_and_search(make_tree):
    t = make_tree()

    for i in range(50):
        assert t.insert(i, rid(i)) is True

    for i in range(50):
        assert t.search(i) == [rid(i)]

    assert t.search(999) == []


def test_search_returns_rid_objects(make_tree):
    t = make_tree()
    t.insert(1, (3, 4))

    (r,) = t.search(1)

    assert isinstance(r, RID)
    assert (r.page_id, r.slot_id) == (3, 4)


def test_duplicate_keys_store_all_rids(make_tree):
    t = make_tree()

    for i in range(2000):                       # forces duplicates to span leaves
        t.insert(3, rid(i))
    t.insert(2, rid(5000))
    t.insert(4, rid(5001))

    assert t.search(3) == sorted(rid(i) for i in range(2000))
    assert t.search(2) == [rid(5000)]
    assert t.search(4) == [rid(5001)]
    assert t.height() >= 2


def test_inserting_same_pair_twice_is_idempotent(make_tree):
    t = make_tree()

    assert t.insert(1, rid(1)) is True
    assert t.insert(1, rid(1)) is False
    assert t.search(1) == [rid(1)]


# ----------------------------------------------------------------------
# Splits under different insertion orders
# ----------------------------------------------------------------------

@pytest.mark.parametrize("order", ["sorted", "reverse", "random"])
def test_splits_keep_tree_correct(make_tree, order):
    t = make_tree(frames=6)
    keys = list(range(5000))
    if order == "reverse":
        keys.reverse()
    elif order == "random":
        random.Random(1).shuffle(keys)

    for k in keys:
        t.insert(k, rid(k))

    assert t.height() >= 2
    assert [r for r in t.range_search(None, None)] == [rid(k) for k in range(5000)]
    for k in random.Random(2).sample(range(5000), 200):
        assert t.search(k) == [rid(k)]


def test_root_split_creates_new_root(make_tree):
    t = make_tree()
    first_root = t.root_page_id

    for i in range(2000):
        t.insert(i, rid(i))

    assert t.root_page_id != first_root
    assert t.height() >= 2


def test_leaf_chain_is_sorted_and_complete(make_tree):
    t = make_tree()
    keys = list(range(3000))
    random.Random(7).shuffle(keys)
    for k in keys:
        t.insert(k, rid(k))

    got = [k for k, _ in t.range_entries(None, None)]

    assert got == sorted(keys)
    assert t.leaf_count() > 1


def test_node_never_exceeds_one_page(make_tree):
    t = make_tree(key_type="VARCHAR")
    rng = random.Random(3)
    for i in range(1500):
        t.insert("k" * rng.randint(1, 200) + str(i), rid(i))

    t.flush()
    for pid in range(1, t.bp.disk.num_pages(t.file_id)):
        page = Page(pid, data=t.bp.disk.read_page(t.file_id, pid))
        assert page.verify_checksum()
        assert len(page.get_record(0)) <= MAX_NODE_BYTES


# ----------------------------------------------------------------------
# Range queries
# ----------------------------------------------------------------------

def test_range_is_inclusive_on_both_ends(make_tree):
    t = make_tree()
    for i in range(100):
        t.insert(i, rid(i))

    assert list(t.range_search(10, 14)) == [rid(i) for i in range(10, 15)]


def test_range_open_ended_and_empty(make_tree):
    t = make_tree()
    for i in range(100):
        t.insert(i, rid(i))

    assert list(t.range_search(95, None)) == [rid(i) for i in range(95, 100)]
    assert list(t.range_search(None, 2)) == [rid(i) for i in range(0, 3)]
    assert list(t.range_search(50, 40)) == []
    assert list(t.range_search(500, 600)) == []
    assert list(t.range_search(-10, -1)) == []


def test_range_with_duplicates_returns_all(make_tree):
    t = make_tree()
    for i in range(1000):
        t.insert(i % 10, rid(i))

    assert len(list(t.range_search(3, 5))) == 300


def test_range_is_lazy_and_ordered(make_tree):
    t = make_tree()
    for i in range(1000):
        t.insert(i, rid(i))

    it = t.range_search(0, 999)

    assert next(it) == rid(0)
    assert next(it) == rid(1)


# ----------------------------------------------------------------------
# Delete (no merge)
# ----------------------------------------------------------------------

def test_delete_removes_only_that_pair(make_tree):
    t = make_tree()
    t.insert(7, rid(1))
    t.insert(7, rid(2))

    assert t.delete(7, rid(1)) is True

    assert t.search(7) == [rid(2)]
    assert t.delete(7, rid(1)) is False


def test_delete_everything_then_reuse(make_tree):
    t = make_tree(frames=6)
    for i in range(3000):
        t.insert(i, rid(i))
    for i in range(3000):
        assert t.delete(i, rid(i)) is True

    assert list(t.range_search(None, None)) == []
    assert t.search(5) == []

    for i in range(0, 3000, 3):
        t.insert(i, rid(i))

    assert list(t.range_search(None, None)) == [rid(i) for i in range(0, 3000, 3)]


def test_deleted_entries_do_not_come_back_after_more_inserts(make_tree):
    t = make_tree()
    for i in range(2000):
        t.insert(i, rid(i))
    for i in range(0, 2000, 2):
        t.delete(i, rid(i))
    for i in range(2000, 3000):
        t.insert(i, rid(i))

    got = [k for k, _ in t.range_entries(None, None)]

    assert got == list(range(1, 2000, 2)) + list(range(2000, 3000))


# ----------------------------------------------------------------------
# Key types
# ----------------------------------------------------------------------

def test_varchar_keys_including_unicode(make_tree):
    t = make_tree(key_type="VARCHAR")
    words = ["DON-%05d" % i for i in range(1500)] + ["أرز", "خبز", "🍚"]
    for i, w in enumerate(words):
        t.insert(w, rid(i))

    assert t.search("DON-00042") == [rid(42)]
    assert t.search("أرز") == [rid(1500)]
    assert [k for k, _ in t.range_entries("DON-00010", "DON-00013")] == [
        "DON-00010", "DON-00011", "DON-00012", "DON-00013"]


def test_varchar_key_too_long_is_rejected(make_tree):
    t = make_tree(key_type="VARCHAR")

    with pytest.raises(ValueError):
        t.insert("x" * 300, rid(1))


def test_float_keys_and_int_accepted(make_tree):
    t = make_tree(key_type="FLOAT")
    for i in range(500):
        t.insert(i / 4, rid(i))
    t.insert(-3, rid(900))

    assert t.search(2.5) == [rid(10)]
    assert t.search(-3.0) == [rid(900)]
    assert t.range_entries(-5, -1) is not None
    assert [k for k, _ in t.range_entries(-5, 0.5)] == [-3.0, 0.0, 0.25, 0.5]


def test_nan_key_rejected(make_tree):
    t = make_tree(key_type="FLOAT")

    with pytest.raises(ValueError):
        t.insert(math.nan, rid(1))


def test_negative_and_extreme_int_keys(make_tree):
    t = make_tree()
    keys = [-(2 ** 63), -1, 0, 1, 2 ** 63 - 1]
    for i, k in enumerate(keys):
        t.insert(k, rid(i))

    assert [k for k, _ in t.range_entries(None, None)] == keys


def test_wrong_key_types_rejected(make_tree):
    t = make_tree()

    with pytest.raises(TypeError):
        t.insert("abc", rid(1))
    with pytest.raises(TypeError):
        t.insert(True, rid(1))
    with pytest.raises(ValueError):
        t.insert(2 ** 63, rid(1))
    with pytest.raises(TypeError):
        t.insert(1, "not a rid")


def test_composite_key_category_and_warehouse(make_tree):
    t = make_tree(key_type=("INT", "VARCHAR"))
    n = 0
    for cat in range(1, 6):
        for wh in ("WH-CAI-01", "WH-GIZ-01", "WH-ALX-01"):
            for _ in range(300):
                t.insert((cat, wh), rid(n))
                n += 1

    assert len(t.search((3, "WH-GIZ-01"))) == 300
    assert t.search((9, "WH-CAI-01")) == []
    got = list(t.range_search((2, "WH-ALX-01"), (2, "WH-GIZ-01")))
    assert len(got) == 900          # ALX < CAI < GIZ, all three warehouses of category 2


def test_composite_key_must_be_tuple(make_tree):
    t = make_tree(key_type="INT,VARCHAR")

    with pytest.raises(TypeError):
        t.insert(5, rid(1))


def test_bool_keys(make_tree):
    t = make_tree(key_type="BOOL")
    t.insert(True, rid(1))
    t.insert(False, rid(2))

    assert [k for k, _ in t.range_entries(None, None)] == [False, True]


# ----------------------------------------------------------------------
# Persistence
# ----------------------------------------------------------------------

def test_tree_works_after_restart(make_tree):
    t = make_tree(frames=6)
    keys = list(range(6000))
    random.Random(4).shuffle(keys)
    for k in keys:
        t.insert(k, rid(k))
    root_before = t.root_page_id
    for k in range(0, 6000, 7):
        t.delete(k, rid(k))

    t2 = make_tree.restart(t)

    assert t2.root_page_id == root_before
    expected = [k for k in range(6000) if k % 7]
    assert [k for k, _ in t2.range_entries(None, None)] == expected
    assert t2.search(1) == [rid(1)]
    assert t2.search(7) == []

    t2.insert(7, rid(7))                        # still writable after restart
    assert t2.search(7) == [rid(7)]


def test_restart_after_root_split_persists_new_root(make_tree):
    t = make_tree()
    for i in range(1500):
        t.insert(i, rid(i))
    t = make_tree.restart(t)
    for i in range(1500, 40000):
        t.insert(i, rid(i))
    height = t.height()

    t = make_tree.restart(t)

    assert t.height() == height
    assert t.search(39999) == [rid(39999)]


def test_reopen_with_wrong_key_type_is_rejected(make_tree):
    t = make_tree(key_type="INT")
    t.insert(1, rid(1))
    t.flush()
    t.bp.disk.close()

    with pytest.raises(ValueError):
        make_tree(key_type="VARCHAR")


def test_empty_tree_survives_restart(make_tree):
    t = make_tree()

    t = make_tree.restart(t)

    assert t.search(1) == []
    t.insert(1, rid(1))
    assert t.search(1) == [rid(1)]


# ----------------------------------------------------------------------
# Storage-engine integration
# ----------------------------------------------------------------------

def test_every_node_is_a_btree_page_with_valid_checksum(make_tree):
    t = make_tree()
    for i in range(3000):
        t.insert(i, rid(i))
    t.flush()

    types = set()
    for pid in range(1, t.bp.disk.num_pages(t.file_id)):
        page = Page(pid, data=t.bp.disk.read_page(t.file_id, pid))
        assert page.verify_checksum()
        types.add(page.page_type)

    assert types == {PageType.META, PageType.BTREE_LEAF, PageType.BTREE_INTERNAL}


def test_no_pages_stay_pinned(make_tree):
    t = make_tree(frames=4)
    if not isinstance(t.bp, SimpleBufferPool):
        pytest.skip("pin accounting is checked on SimpleBufferPool")

    for i in range(3000):
        t.insert(i, rid(i))
    list(t.range_search(10, 2000))
    t.search(5)
    t.delete(5, rid(5))

    assert t.bp.total_pins() == 0


def test_works_with_a_tiny_buffer_pool(make_tree):
    t = make_tree(frames=3)
    for i in range(4000):
        t.insert((i * 7919) % 4000, rid(i))

    assert len(list(t.range_search(None, None))) == 4000


# ----------------------------------------------------------------------
# Bulk load
# ----------------------------------------------------------------------

def test_bulk_load_matches_incremental_inserts(make_tree):
    items = [(i // 3, rid(i)) for i in range(20000)]

    bulk = make_tree("bulk")
    bulk.bulk_load(items)
    inc = make_tree("inc")
    for k, r in items:
        inc.insert(k, r)

    assert list(bulk.range_entries(None, None)) == list(inc.range_entries(None, None))
    assert bulk.search(100) == inc.search(100)
    assert bulk.num_pages() <= inc.num_pages()


def test_bulk_load_then_modify_and_restart(make_tree):
    t = make_tree()
    t.bulk_load([(i, rid(i)) for i in range(0, 20000, 2)])
    for i in range(1, 2000, 2):
        t.insert(i, rid(i))
    t.delete(10, rid(10))

    t = make_tree.restart(t)

    assert t.search(10) == []
    assert t.search(11) == [rid(11)]
    assert t.search(19998) == [rid(19998)]
    assert len(list(t.range_search(None, None))) == 10000 - 1 + 1000


def test_bulk_load_validation(make_tree):
    t = make_tree()

    with pytest.raises(ValueError):
        t.bulk_load([(2, rid(1)), (1, rid(2))])        # not sorted

    t.insert(1, rid(1))
    with pytest.raises(ValueError):
        t.bulk_load([(5, rid(5))])                     # tree not empty


def test_bulk_load_empty_and_tiny(make_tree):
    t = make_tree()
    t.bulk_load([])
    assert t.search(1) == []

    t2 = make_tree("tiny")
    t2.bulk_load([(1, rid(1))])
    assert t2.search(1) == [rid(1)]


# ----------------------------------------------------------------------
# Correctness against Python reference (plan: 100,000 random operations)
# ----------------------------------------------------------------------

def test_random_operations_match_reference(make_tree):
    rng = random.Random(2026)
    t = make_tree(frames=16)
    ref = []                            # sorted list of (key, RID), the reference model

    def ref_slice(lo, hi):              # entries with lo <= key <= hi
        a = bisect.bisect_left(ref, (lo, (-1, -1)))
        b = bisect.bisect_left(ref, (hi + 1, (-1, -1)))
        return ref[a:b]

    for step in range(N_OPS):
        op = rng.random()
        key = rng.randint(0, 3000)

        if op < 0.45:
            r = rid(rng.randint(0, 200000))
            i = bisect.bisect_left(ref, (key, r))
            present = i < len(ref) and ref[i] == (key, r)
            assert t.insert(key, r) == (not present)
            if not present:
                ref.insert(i, (key, r))

        elif op < 0.65:
            same = ref_slice(key, key)
            if same and rng.random() < 0.8:
                e = rng.choice(same)
            else:
                e = (key, rid(rng.randint(0, 200000)))
            i = bisect.bisect_left(ref, e)
            present = i < len(ref) and ref[i] == e
            assert t.delete(*e) == present
            if present:
                del ref[i]

        elif op < 0.9:
            assert t.search(key) == [r for _, r in ref_slice(key, key)]

        else:
            lo = rng.randint(0, 3000)
            hi = lo + rng.randint(0, 150)
            assert list(t.range_search(lo, hi)) == [r for _, r in ref_slice(lo, hi)]

    assert list(t.range_entries(None, None)) == ref

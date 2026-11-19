"""Tests for the buffer pool (M1, P2)."""
import pytest

from engine.storage.buffer_pool import BufferPool, BufferPoolFullError, CorruptPageError
from engine.storage.disk_manager import DiskManager
from engine.storage.page import PAGE_SIZE, Page, PageType


def make_pool(tmp_path, frames=3, policy="lru", pages=0):
    dm = DiskManager(str(tmp_path))
    fid = dm.open_file("t.tbl")
    bp = BufferPool(dm, frames, policy)
    ids = []
    for i in range(pages):
        page = bp.new_page(fid)
        page.insert_record(f"page {page.page_id}".encode())
        ids.append(page.page_id)
        bp.unpin_page(fid, page.page_id, is_dirty=True)
    bp.flush_all()
    bp.reset_stats()
    dm.reset_stats()
    return dm, bp, fid, ids


def record_of(page):
    return page.get_record(0)


def test_new_page_is_pinned_dirty_and_formatted(tmp_path):
    dm, bp, fid, _ = make_pool(tmp_path)
    page = bp.new_page(fid, PageType.BTREE_LEAF)
    assert page.page_type == PageType.BTREE_LEAF
    assert bp.pin_count(fid, page.page_id) == 1
    bp.unpin_page(fid, page.page_id, is_dirty=False)
    bp.flush_all()
    assert Page(page.page_id, data=dm.read_page(fid, page.page_id)).page_type == PageType.BTREE_LEAF


def test_hits_and_misses(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=3, pages=5)
    # After setup the last 3 pages (3, 4, 5) are cached.
    for pid in (5, 5, 1, 1):
        bp.fetch_page(fid, pid)
        bp.unpin_page(fid, pid, False)
    assert bp.stats.hits == 3            # 5, 5 (second time), 1 (second time)
    assert bp.stats.misses == 1          # 1 (first time)
    assert dm.disk_reads == 1
    assert bp.stats.hit_ratio == 0.75


def test_fetch_returns_the_right_content(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=2, pages=6)
    for pid in ids:
        with bp.page(fid, pid) as page:
            assert record_of(page) == f"page {pid}".encode()


def test_pinned_pages_are_never_evicted(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=2, pages=4)
    p1 = bp.fetch_page(fid, ids[0])
    bp.fetch_page(fid, ids[1])
    with pytest.raises(BufferPoolFullError):
        bp.fetch_page(fid, ids[2])
    # The pinned page is still there and still valid.
    assert record_of(p1) == f"page {ids[0]}".encode()
    bp.unpin_page(fid, ids[0], False)
    bp.fetch_page(fid, ids[2])           # now there is room
    assert not bp.is_cached(fid, ids[0])


def test_failed_fetch_does_not_leak_a_frame(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=1, pages=1)
    with pytest.raises(Exception):
        bp.fetch_page(fid, 999)          # no such page
    with bp.page(fid, ids[0]) as page:   # the single frame is still usable
        assert record_of(page)


def test_dirty_page_is_written_before_eviction(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=1, pages=2)
    with bp.page(fid, ids[0], write=True) as page:
        page.update_record(0, b"changed")
    assert dm.read_page(fid, ids[0]) != bytearray(PAGE_SIZE)   # sanity
    with bp.page(fid, ids[1]):           # forces ids[0] out
        pass
    assert bp.stats.dirty_writebacks == 1
    assert Page(ids[0], data=dm.read_page(fid, ids[0])).get_record(0) == b"changed"


def test_clean_page_is_not_written_on_eviction(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=1, pages=2)
    with bp.page(fid, ids[0]):
        pass
    with bp.page(fid, ids[1]):
        pass
    assert dm.disk_writes == 0
    assert bp.stats.evictions >= 1


def test_dirty_flag_is_sticky(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=2, pages=1)
    p = bp.fetch_page(fid, ids[0])
    p.update_record(0, b"new")
    bp.fetch_page(fid, ids[0])           # second pin by a reader
    bp.unpin_page(fid, ids[0], is_dirty=True)
    bp.unpin_page(fid, ids[0], is_dirty=False)   # must not clear dirty
    bp.flush_all()
    assert Page(ids[0], data=dm.read_page(fid, ids[0])).get_record(0) == b"new"


def test_unpin_errors(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=2, pages=1)
    with pytest.raises(KeyError):
        bp.unpin_page(fid, 77, False)
    bp.fetch_page(fid, ids[0])
    bp.unpin_page(fid, ids[0], False)
    with pytest.raises(RuntimeError):
        bp.unpin_page(fid, ids[0], False)


def test_context_manager_unpins_even_on_error(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=2, pages=1)
    with pytest.raises(ValueError):
        with bp.page(fid, ids[0]):
            raise ValueError("boom")
    assert bp.pin_count(fid, ids[0]) == 0


def test_everything_survives_restart(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=2, pages=10)
    with bp.page(fid, ids[3], write=True) as page:
        page.insert_record(b"second record")
    bp.flush_all()
    dm.close()

    dm2 = DiskManager(str(tmp_path))
    fid2 = dm2.open_file("t.tbl")
    bp2 = BufferPool(dm2, 2)
    with bp2.page(fid2, ids[3]) as page:
        assert page.get_record(1) == b"second record"
    for pid in ids:
        with bp2.page(fid2, pid) as page:
            assert record_of(page) == f"page {pid}".encode()


def test_corrupt_page_is_detected(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=1, pages=2)
    raw = dm.read_page(fid, ids[0])
    raw[100] ^= 0xFF                     # flip some bits on disk
    dm.write_page(fid, ids[0], raw)
    with bp.page(fid, ids[1]):
        pass                             # make sure ids[0] isn't cached
    with pytest.raises(CorruptPageError):
        bp.fetch_page(fid, ids[0])


def test_direct_edits_to_page_data_still_pass_the_checksum(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=1, pages=2)
    with bp.page(fid, ids[0], write=True) as page:
        page.data[3000] = 42             # what a B+ Tree node might do
    with bp.page(fid, ids[1]):
        pass
    with bp.page(fid, ids[0]) as page:
        assert page.data[3000] == 42


def test_delete_page(tmp_path):
    dm, bp, fid, ids = make_pool(tmp_path, frames=2, pages=2)
    bp.fetch_page(fid, ids[0])
    with pytest.raises(RuntimeError):
        bp.delete_page(fid, ids[0])      # still pinned
    bp.unpin_page(fid, ids[0], False)
    bp.delete_page(fid, ids[0])
    assert not bp.is_cached(fid, ids[0])
    assert bp.new_page(fid).page_id == ids[0]   # id is reused


@pytest.mark.parametrize("policy", ["lru", "fifo", "clock"])
def test_every_policy_gives_correct_results(tmp_path, policy):
    import random
    dm, bp, fid, ids = make_pool(tmp_path, frames=4, policy=policy, pages=20)
    rng = random.Random(1)
    for _ in range(500):
        pid = rng.choice(ids)
        with bp.page(fid, pid) as page:
            assert record_of(page) == f"page {pid}".encode()
    assert bp.stats.hits + bp.stats.misses == 500


def test_lru_beats_fifo_on_a_hot_page(tmp_path):
    """One hot page touched between every cold page: LRU keeps it, FIFO doesn't."""
    results = {}
    for policy in ("lru", "fifo"):
        dm, bp, fid, ids = make_pool(tmp_path / policy, frames=3, policy=policy, pages=10)
        hot, cold = ids[0], ids[1:]
        for pid in cold * 5:
            for p in (hot, pid):
                with bp.page(fid, p):
                    pass
        results[policy] = bp.stats.hit_ratio
    assert results["lru"] > results["fifo"]


def test_needs_at_least_one_frame(tmp_path):
    with pytest.raises(ValueError):
        BufferPool(DiskManager(str(tmp_path)), 0)

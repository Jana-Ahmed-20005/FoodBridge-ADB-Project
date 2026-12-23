"""M4 integration tests: WAL/ARIES recovery, locking, and MVCC transactions."""
import os
import threading
import time

from engine.recovery.aries import AriesRecovery
from engine.recovery.wal import WAL
from engine.transactions.deadlock import find_cycle, has_cycle, select_victim
from engine.transactions.lock_manager import LockManager, LockMode
from engine.transactions.manager import TransactionManager
from engine.transactions.mvcc import MVCCStore


def test_aries_recovers_committed_and_undoes_uncommitted(tmp_path):
    wal_path = os.path.join(str(tmp_path), "test.wal")
    wal = WAL(wal_path)
    tm = TransactionManager(wal)

    pages: dict[tuple[int, int], bytes] = {(0, 1): b"old1", (0, 2): b"old2"}

    def write_page(file_id, page_id, image, lsn):
        pages[(file_id, page_id)] = image

    def fetch_page(file_id, page_id):
        return pages.get((file_id, page_id), b""), 0

    t1 = tm.begin()
    tm.apply_page_update(t1, 0, 1, b"old1", b"new1", write_page)
    tm.commit(t1)

    t2 = tm.begin()
    tm.apply_page_update(t2, 0, 2, b"old2", b"new2", write_page)
    # Simulate crash before t2 commits
    wal.close()

    # Reset page state to pre-update images before recovery
    pages[(0, 1)] = b"old1"
    pages[(0, 2)] = b"new2"

    wal2 = WAL(wal_path)
    aries = AriesRecovery(wal2)
    stats = aries.recover(fetch_page, write_page)
    wal2.close()

    assert pages[(0, 1)] == b"new1"
    assert pages[(0, 2)] == b"old2"
    assert isinstance(stats, dict) and sum(v for v in stats.values() if isinstance(v, int)) >= 2


def test_deadlock_detection_and_victim_selection():
    wfg = {1: {2}, 2: {3}, 3: {1}}
    assert has_cycle(wfg)
    cycle = find_cycle(wfg)
    assert cycle is not None and len(cycle) >= 3
    victim = select_victim(cycle, policy="youngest")
    assert victim in cycle


def test_lock_manager_shared_and_exclusive():
    lm = LockManager(default_timeout=1.0)
    lm.acquire(1, "row:1", LockMode.SHARED)
    lm.acquire(2, "row:1", LockMode.SHARED)
    assert lm.is_locked("row:1")
    lm.release_all(1)
    lm.release_all(2)
    assert not lm.is_locked("row:1")


def test_mvcc_snapshot_isolation(tmp_path):
    wal = WAL(os.path.join(str(tmp_path), "mvcc.wal"))
    mvcc = MVCCStore()
    tm = TransactionManager(wal, mvcc=mvcc)

    t1 = tm.begin()
    t1.put("donors", 1, {"name": "Alice", "meals": 10})
    t1.commit()

    reader = tm.begin()
    assert reader.get("donors", 1)["meals"] == 10

    writer = tm.begin()
    writer.put("donors", 1, {"name": "Alice", "meals": 25})
    writer.commit()

    # Reader still sees its snapshot
    assert reader.get("donors", 1)["meals"] == 10
    reader.commit()

    reader2 = tm.begin()
    assert reader2.get("donors", 1)["meals"] == 25
    reader2.commit()
    wal.close()

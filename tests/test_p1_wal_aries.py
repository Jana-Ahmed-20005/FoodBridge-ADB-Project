import os
import pytest
from engine.recovery.log_record import LogRecord, LogType
from engine.recovery.wal import WAL
from engine.recovery.aries import AriesRecovery

class MemPage:
    def __init__(self, image=b"0"*16, lsn=0): self.image, self.page_lsn = image, lsn

class Store:
    def __init__(self): self.pages = {(1, 2): MemPage()}
    def fetch(self, f, p): return self.pages[(f,p)]
    def write(self, f, p, image, lsn): self.pages[(f,p)] = MemPage(image, lsn)

def test_log_record_binary_round_trip_and_crc():
    rec = LogRecord(1, LogType.UPDATE, 7, 1, 2, before_image=b"old", after_image=b"new")
    encoded = rec.encode()
    got, end = LogRecord.decode_from(encoded)
    assert end == len(encoded)
    assert (got.type, got.txid, got.before_image, got.after_image) == (LogType.UPDATE, 7, b"old", b"new")
    damaged = bytearray(encoded); damaged[-1] ^= 1
    with pytest.raises(ValueError): LogRecord.decode_from(damaged)

def test_wal_persistence_and_monotonic_lsn(tmp_path):
    path = tmp_path / "db.wal"
    with WAL(path) as wal:
        wal.begin(1); lsn = wal.log_update(1, 1, 2, b"a", b"b"); wal.commit(1)
        records = wal.read_all()
        assert [r.type for r in records] == [LogType.BEGIN, LogType.UPDATE, LogType.COMMIT, LogType.END]
        assert records[1].lsn == lsn
    with WAL(path) as wal:
        assert len(wal.read_all()) == 4
        assert wal.begin(2) > lsn

def test_wal_forces_log_before_page_write(tmp_path):
    calls = []
    with WAL(tmp_path / "order.wal") as wal:
        lsn = wal.apply_update(1, 1, 2, b"before", b"after", lambda *args: calls.append(args))
        assert calls == [(1, 2, b"after", lsn)]
        assert wal.read_all()[0].type == LogType.UPDATE

def test_aries_redo_and_undo_loser_transaction(tmp_path):
    path = tmp_path / "recovery.wal"
    store = Store()
    before, after = b"A"*16, b"B"*16
    with WAL(path) as wal:
        wal.begin(10)
        wal.log_update(10, 1, 2, before, after)
        # Simulate crash after log is durable but before the page reaches disk.
        wal.flush()
        recovery = AriesRecovery(wal)
        stats = recovery.recover(store.fetch, store.write)
        assert stats["redone"] == 1 and stats["undone"] == 1
        assert store.fetch(1,2).image == before
        assert store.fetch(1,2).page_lsn > 0

def test_committed_transaction_is_redone_not_undone(tmp_path):
    store = Store(); before, after = b"A"*16, b"B"*16
    with WAL(tmp_path / "committed.wal") as wal:
        wal.begin(2); wal.log_update(2, 1, 2, before, after); wal.commit(2)
        stats = AriesRecovery(wal).recover(store.fetch, store.write)
        assert stats["redone"] == 1 and stats["undone"] == 0
        assert store.fetch(1,2).image == after

def test_recovery_resumes_from_existing_clr_without_undoing_twice(tmp_path):
    store = Store(); before, after = b"A"*16, b"B"*16
    with WAL(tmp_path / "clr.wal") as wal:
        begin_lsn = wal.begin(3)
        update_lsn = wal.log_update(3, 1, 2, before, after)
        wal.flush()
        # First recovery crashed after durable CLR and page write, before END.
        clr_lsn = wal.append(LogRecord(0, LogType.CLR, 3, 1, 2,
            undo_next_lsn=begin_lsn, before_image=after, after_image=before), force=True)
        store.write(1, 2, before, clr_lsn)
        result = AriesRecovery(wal).recover(store.fetch, store.write)
        assert result["undone"] == 0
        assert store.fetch(1, 2).image == before

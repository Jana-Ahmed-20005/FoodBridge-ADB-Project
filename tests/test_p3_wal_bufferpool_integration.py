"""P3 integration checks: WAL is attached before startup recovery and
BufferPool writeback forces the WAL through the page LSN."""
from engine.query.executor import DatabaseEngine
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.storage.page import PageType
from engine.recovery.wal import WAL


def test_database_engine_attaches_wal_before_recovery(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as db:
        assert db.bp._wal is db.wal
        assert isinstance(db.recovery_report, dict)
        assert {"transactions", "dirty_pages", "redone", "undone"} <= set(db.recovery_report)


def test_buffer_pool_page_update_forces_wal_and_survives_restart(tmp_path):
    data_dir = str(tmp_path / "db")
    disk = DiskManager(data_dir)
    file_id = disk.open_file("wal_test.tbl")
    bp = BufferPool(disk, 2)
    wal = WAL(tmp_path / "db" / "foodbridge.wal")
    bp._wal = wal

    page = bp.new_page(file_id, PageType.HEAP)
    page_id = page.page_id
    bp.unpin_page(file_id, page_id, True)

    lsn = bp.apply_page_update(
        41, file_id, page_id,
        lambda p: p.insert_record(b"committed-by-wal"),
        wal,
    )
    assert lsn > 0
    bp.flush_page(file_id, page_id)
    wal.close()
    disk.close()

    disk2 = DiskManager(data_dir)
    file_id2 = disk2.open_file("wal_test.tbl")
    bp2 = BufferPool(disk2, 2)
    with bp2.page(file_id2, page_id) as recovered:
        assert recovered.page_lsn == lsn
        assert recovered.get_record(0) == b"committed-by-wal"
    disk2.close()

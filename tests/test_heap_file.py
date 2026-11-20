"""Unit tests for the P3 row-oriented HeapFile."""
import pytest
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.storage.record import Schema, Column, ColumnType
from engine.storage.heap_file import HeapFile, RID


@pytest.fixture
def heap_env(tmp_path):
    dm = DiskManager(str(tmp_path))
    bp = BufferPool(dm, 4)
    schema = Schema([
        Column("id", ColumnType.INT, False),
        Column("name", ColumnType.VARCHAR),
        Column("kg", ColumnType.FLOAT),
    ])
    yield tmp_path, dm, bp, schema
    if dm._files:
        bp.flush_all()
        dm.close()


def test_insert_get_and_scan(heap_env):
    _, _, bp, schema = heap_env
    heap = HeapFile("donations", schema, bp)
    rows = [
        {"id": 1, "name": "rice", "kg": 4.5},
        {"id": 2, "name": "milk", "kg": 2.0},
        {"id": 3, "name": "bread", "kg": 1.25},
    ]
    rids = [heap.insert(row) for row in rows]
    assert [heap.get(rid) for rid in rids] == rows
    assert [(rid, row) for rid, row in heap.scan()] == list(zip(rids, rows))


def test_insert_allocates_more_than_one_page(heap_env):
    _, _, bp, schema = heap_env
    heap = HeapFile("large", schema, bp)
    rids = [heap.insert({"id": i, "name": "x" * 180, "kg": float(i)}) for i in range(100)]
    assert len({rid.page_id for rid in rids}) > 1
    assert [heap.get(rid)["id"] for rid in rids] == list(range(100))


def test_update_keeps_rid_and_changes_values(heap_env):
    _, _, bp, schema = heap_env
    heap = HeapFile("updates", schema, bp)
    rid = heap.insert({"id": 1, "name": "rice", "kg": 2.0})
    returned = heap.update(rid, {"id": 1, "name": "brown rice", "kg": 3.5})
    assert returned == rid
    assert heap.get(rid) == {"id": 1, "name": "brown rice", "kg": 3.5}


def test_update_that_does_not_fit_is_rejected_without_losing_old_row(heap_env):
    _, _, bp, schema = heap_env
    heap = HeapFile("update_limit", schema, bp)
    rid = heap.insert({"id": 1, "name": "a", "kg": 1.0})
    with pytest.raises(ValueError, match="does not fit"):
        heap.update(rid, {"id": 1, "name": "z" * 5000, "kg": 1.0})
    assert heap.get(rid)["name"] == "a"


def test_delete_removes_row_from_get_and_scan(heap_env):
    _, _, bp, schema = heap_env
    heap = HeapFile("deletes", schema, bp)
    rid = heap.insert({"id": 1, "name": "rice", "kg": 1.0})
    heap.delete(rid)
    with pytest.raises((IndexError, ValueError, KeyError)):
        heap.get(rid)
    assert list(heap.scan()) == []


def test_heap_file_survives_restart(heap_env):
    path, dm, bp, schema = heap_env
    heap = HeapFile("restart", schema, bp)
    rid = heap.insert({"id": 8, "name": "beans", "kg": 6.0})
    bp.flush_all()
    dm.close()

    dm2 = DiskManager(str(path))
    bp2 = BufferPool(dm2, 4)
    reopened = HeapFile("restart", schema, bp2)
    assert reopened.get(rid) == {"id": 8, "name": "beans", "kg": 6.0}
    bp2.flush_all()
    dm2.close()

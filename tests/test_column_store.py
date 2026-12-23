"""Unit tests for P3's one-file-per-column storage layout."""
import pytest
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.storage.record import Schema, Column, ColumnType
from engine.storage.column_store import ColumnStore


@pytest.fixture
def column_env(tmp_path):
    dm = DiskManager(str(tmp_path))
    bp = BufferPool(dm, 12)
    schema = Schema([
        Column("id", ColumnType.INT, False),
        Column("category", ColumnType.VARCHAR),
        Column("kg", ColumnType.FLOAT),
    ])
    yield tmp_path, dm, bp, schema
    if dm._files:
        bp.flush_all()
        dm.close()


def test_insert_and_retrieve_rows(column_env):
    _, _, bp, schema = column_env
    store = ColumnStore("inventory", schema, bp)
    row_id = store.insert({"id": 10, "category": "vegetables", "kg": 3.25})
    assert row_id == 0
    assert store.get_row(row_id) == {"id": 10, "category": "vegetables", "kg": 3.25}


def test_scan_one_column_and_multiple_columns(column_env):
    _, _, bp, schema = column_env
    store = ColumnStore("scan", schema, bp)
    store.insert({"id": 1, "category": "rice", "kg": 4.0})
    store.insert({"id": 2, "category": "milk", "kg": 2.0})
    assert list(store.scan_column("id")) == [(0, 1), (1, 2)]
    assert list(store.scan_columns(["category", "kg"])) == [
        {"row_id": 0, "category": "rice", "kg": 4.0},
        {"row_id": 1, "category": "milk", "kg": 2.0},
    ]


def test_delete_hides_row_but_keeps_row_ids_stable(column_env):
    _, _, bp, schema = column_env
    store = ColumnStore("delete", schema, bp)
    first = store.insert({"id": 1, "category": "rice", "kg": 1.0})
    second = store.insert({"id": 2, "category": "milk", "kg": 2.0})
    store.delete(first)
    assert store.get_row(second)["id"] == 2
    assert list(store.scan_column("id")) == [(second, 2)]
    with pytest.raises(KeyError):
        store.get_row(first)


def test_unknown_column_and_invalid_record_are_rejected(column_env):
    _, _, bp, schema = column_env
    store = ColumnStore("validation", schema, bp)
    with pytest.raises(ValueError, match="columns"):
        store.insert({"id": 1, "category": "rice"})
    with pytest.raises(KeyError):
        list(store.scan_column("missing"))
    with pytest.raises(KeyError):
        list(store.scan_columns(["id", "missing"]))


def test_column_metadata_and_rows_survive_restart(column_env):
    path, dm, bp, schema = column_env
    store = ColumnStore("restart_columns", schema, bp)
    row_id = store.insert({"id": 5, "category": "bread", "kg": 2.5})
    bp.flush_all()
    dm.close()

    dm2 = DiskManager(str(path))
    bp2 = BufferPool(dm2, 12)
    reopened = ColumnStore("restart_columns", schema, bp2)
    assert reopened.num_rows == 1
    assert reopened.get_row(row_id) == {"id": 5, "category": "bread", "kg": 2.5}
    bp2.flush_all()
    dm2.close()

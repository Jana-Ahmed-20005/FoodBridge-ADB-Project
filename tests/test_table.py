"""Tests for the unified row/column Table interface."""
import pytest
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.storage.record import Schema, Column, ColumnType
from engine.table import Table


@pytest.fixture
def table_env(tmp_path):
    dm = DiskManager(str(tmp_path))
    bp = BufferPool(dm, 12)
    schema = Schema([
        Column("id", ColumnType.INT, False),
        Column("name", ColumnType.VARCHAR),
        Column("kg", ColumnType.FLOAT),
    ])
    yield tmp_path, dm, bp, schema
    if dm._files:
        bp.flush_all()
        dm.close()


def test_row_table_crud_and_projection(table_env):
    _, _, bp, schema = table_env
    table = Table("row_api", schema, bp, "row")
    rid = table.insert({"id": 1, "name": "rice", "kg": 2.0})
    assert table.get(rid)["name"] == "rice"
    assert list(table.scan(["name"])) == [(rid, {"name": "rice"})]
    table.update(rid, {"id": 1, "name": "brown rice", "kg": 3.0})
    assert table.get(rid)["kg"] == 3.0
    table.delete(rid)
    assert list(table.scan()) == []


def test_column_table_insert_get_and_projection(table_env):
    _, _, bp, schema = table_env
    table = Table("column_api", schema, bp, "column")
    row_id = table.insert({"id": 2, "name": "milk", "kg": 1.5})
    assert table.get(row_id)["id"] == 2
    assert list(table.scan(["name", "kg"])) == [
        {"row_id": row_id, "name": "milk", "kg": 1.5}
    ]


def test_column_table_update_is_explicitly_unsupported(table_env):
    _, _, bp, schema = table_env
    table = Table("column_update", schema, bp, "column")
    row_id = table.insert({"id": 1, "name": "rice", "kg": 1.0})
    with pytest.raises(NotImplementedError, match="not supported"):
        table.update(row_id, {"id": 1, "name": "rice", "kg": 2.0})


def test_invalid_layout_is_rejected(table_env):
    _, _, bp, schema = table_env
    with pytest.raises(ValueError, match="layout"):
        Table("bad_layout", schema, bp, "invalid")

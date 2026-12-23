"""Cross-component restart tests for P3 storage metadata and data."""
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.storage.record import Schema, Column, ColumnType
from engine.storage.heap_file import HeapFile
from engine.storage.column_store import ColumnStore
from engine.storage.object_store import ObjectStore
from engine.catalog import Catalog


def make_schema():
    return Schema([
        Column("id", ColumnType.INT, False),
        Column("name", ColumnType.VARCHAR),
        Column("kg", ColumnType.FLOAT),
    ])


def test_heap_catalog_and_object_data_survive_full_restart(tmp_path):
    schema = make_schema()
    dm1 = DiskManager(str(tmp_path))
    bp1 = BufferPool(dm1, 10)
    heap = HeapFile("donations", schema, bp1)
    rid = heap.insert({"id": 42, "name": "rice", "kg": 7.5})
    objects = ObjectStore(bp1, "objects.blob")
    ref = objects.put(b"certificate bytes")
    catalog = Catalog(str(tmp_path))
    catalog.create_table("donations", schema, "row")
    bp1.flush_all()
    dm1.close()

    dm2 = DiskManager(str(tmp_path))
    bp2 = BufferPool(dm2, 10)
    # Deliberately open files in a different order on restart.
    dm2.open_file("another_file.heap")
    heap2 = HeapFile("donations", schema, bp2)
    objects2 = ObjectStore(bp2, "objects.blob")
    catalog2 = Catalog(str(tmp_path))
    assert heap2.get(rid) == {"id": 42, "name": "rice", "kg": 7.5}
    assert objects2.get(ref) == b"certificate bytes"
    assert catalog2.get_table("donations")["layout"] == "row"
    bp2.flush_all()
    dm2.close()


def test_column_store_survives_full_restart(tmp_path):
    schema = make_schema()
    dm1 = DiskManager(str(tmp_path))
    bp1 = BufferPool(dm1, 12)
    store = ColumnStore("inventory", schema, bp1)
    row_id = store.insert({"id": 9, "name": "milk", "kg": 2.25})
    bp1.flush_all()
    dm1.close()

    dm2 = DiskManager(str(tmp_path))
    bp2 = BufferPool(dm2, 12)
    reopened = ColumnStore("inventory", schema, bp2)
    assert reopened.get_row(row_id) == {"id": 9, "name": "milk", "kg": 2.25}
    bp2.flush_all()
    dm2.close()

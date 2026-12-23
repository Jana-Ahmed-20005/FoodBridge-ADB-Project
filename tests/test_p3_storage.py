
import os, tempfile
import pytest
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.storage.record import Schema, Column, ColumnType
from engine.storage.heap_file import HeapFile, RID
from engine.storage.column_store import ColumnStore
from engine.storage.object_store import ObjectStore, ObjectRef
from engine.catalog import Catalog
from engine.table import Table
from engine.index.index_manager import IndexManager
from engine.storage.codec import AESCodec

@pytest.fixture
def env(tmp_path):
    dm=DiskManager(str(tmp_path)); bp=BufferPool(dm,8)
    schema=Schema([Column("id",ColumnType.INT,False),Column("name",ColumnType.VARCHAR),Column("kg",ColumnType.FLOAT)])
    return tmp_path,dm,bp,schema

def test_heap_insert_get_scan_update_delete(env):
    _,dm,bp,schema=env; h=HeapFile("donations",schema,bp)
    r1=h.insert({"id":1,"name":"rice","kg":4.5})
    r2=h.insert({"id":2,"name":"milk","kg":2.0})
    assert h.get(r1)["name"]=="rice"
    assert [r[1]["id"] for r in h.scan()]==[1,2]
    assert h.update(r1,{"id":1,"name":"rice bag","kg":5.0})==r1
    assert h.get(r1)["kg"]==5.0
    h.delete(r2)
    assert [r[1]["id"] for r in h.scan()]==[1]
    bp.flush_all()

def test_heap_persistence(env):
    path,dm,bp,schema=env; h=HeapFile("persist",schema,bp)
    rid=h.insert({"id":9,"name":"beans","kg":3.0}); bp.flush_all()
    dm2=DiskManager(str(path)); bp2=BufferPool(dm2,4); h2=HeapFile("persist",schema,bp2)
    assert h2.get(rid)["name"]=="beans"

def test_column_store_persistence_and_delete(env):
    path,dm,bp,schema=env; c=ColumnStore("analytics",schema,bp)
    rid=c.insert({"id":7,"name":"bread","kg":1.25})
    assert c.get_row(rid)["kg"]==1.25
    assert list(c.scan_column("id"))==[(0,7)]
    c.delete(rid)
    with pytest.raises(KeyError): c.get_row(rid)
    c2=ColumnStore("analytics",schema,bp)
    assert c2.num_rows==1 and list(c2.scan_column("id"))==[]


def test_object_store_multiple_pages_and_file_identity(env):
    _, dm, bp, _ = env
    a = ObjectStore(bp, "a.blob")
    b = ObjectStore(bp, "b.blob")
    data = os.urandom(9000)
    ref = a.put(data)
    assert isinstance(ref, ObjectRef)
    assert ref.file_name == "a.blob"
    assert a.get(ref) == data
    with pytest.raises(ValueError):
        b.get(ref)
    a.delete(ref)


def test_catalog_round_trip_and_validation(env):
    path,_,_,schema=env; c=Catalog(str(path))
    c.create_table("inventory",schema,"row")
    c.create_index("idx_inventory_id","inventory",["id"],"bplus")
    c2=Catalog(str(path)); info=c2.get_table("inventory")
    assert info["layout"]=="row" and info["schema"].column_names()==["id","name","kg"]
    with pytest.raises(ValueError): c2.create_table("../bad",schema)

def test_table_unified_api(env):
    _,_,bp,schema=env; t=Table("api",schema,bp)
    rid=t.insert({"id":1,"name":"apples","kg":2.0})
    assert t.get(rid)["id"]==1
    assert list(t.scan(["name"]))==[(rid,{"name":"apples"})]

def test_index_manager_thresholds():
    m=IndexManager()
    for _ in range(7): m.record("t","write")
    for _ in range(3): m.record("t","read")
    assert m.recommend("t")=="lsm"
    m.record("r","range")
    assert m.recommend("r")=="bplus"

def test_aes_gcm_authentication():
    codec=AESCodec(key=b"0"*32); raw=b"x"*4096
    encrypted=codec.encode(raw)
    assert codec.decode(encrypted)==raw
    damaged=bytearray(encrypted); damaged[-1]^=1
    with pytest.raises(Exception): codec.decode(damaged)

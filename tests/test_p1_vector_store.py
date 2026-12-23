from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.vector.vector_store import VectorStore

def test_vectors_persist_across_restart(tmp_path):
    dm = DiskManager(str(tmp_path)); bp = BufferPool(dm, 3)
    store = VectorStore("embeddings.vdb", bp)
    store.add("donation:1", [0.1, 0.2, 0.3])
    store.add("charity:8", [1.0, 0.0, -1.0])
    assert store.get("donation:1") == (0.1, 0.2, 0.3)
    store.close(); dm.close()
    dm2 = DiskManager(str(tmp_path)); bp2 = BufferPool(dm2, 2)
    reopened = VectorStore("embeddings.vdb", bp2)
    assert reopened.count() == 2
    assert reopened.get_by_source("charity:8") == (1.0, 0.0, -1.0)
    reopened.close(); dm2.close()

def test_vector_validation(tmp_path):
    dm = DiskManager(str(tmp_path)); bp = BufferPool(dm, 2)
    store = VectorStore("v.vdb", bp)
    import pytest
    with pytest.raises(ValueError): store.add("x", [])
    with pytest.raises(ValueError): store.add("x", [float("nan")])
    dm.close()

def test_vector_store_spills_to_multiple_pages_and_rejects_oversize(tmp_path):
    import pytest
    dm = DiskManager(str(tmp_path)); bp = BufferPool(dm, 2)
    store = VectorStore("large.vdb", bp)
    for i in range(4): store.add(f"v{i}", [float(i)] * 400)
    assert store.count() == 4
    assert store.get("v3") == (3.0,) * 400
    with pytest.raises(ValueError): store.add("too-big", [0.0] * 600)
    store.close(); dm.close()

"""Tests for large-object storage and durable object references."""
import os
import pytest
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.storage.object_store import ObjectStore, ObjectRef


@pytest.fixture
def object_env(tmp_path):
    dm = DiskManager(str(tmp_path))
    bp = BufferPool(dm, 8)
    yield tmp_path, dm, bp
    if dm._files:
        bp.flush_all()
        dm.close()


def test_put_get_small_and_empty_objects(object_env):
    _, _, bp = object_env
    store = ObjectStore(bp, "objects.blob")
    for payload in (b"certificate", b""):
        ref = store.put(payload)
        assert store.get(ref) == payload
        assert ref.size == len(payload)


def test_large_object_spans_multiple_pages(object_env):
    _, _, bp = object_env
    store = ObjectStore(bp, "large.blob")
    payload = os.urandom(20000)
    ref = store.put(payload)
    assert store.get(ref) == payload
    assert ref.size == len(payload)


def test_reference_cannot_be_used_with_another_object_file(object_env):
    _, _, bp = object_env
    first = ObjectStore(bp, "first.blob")
    second = ObjectStore(bp, "second.blob")
    ref = first.put(b"receipt")
    with pytest.raises(ValueError, match="different object file"):
        second.get(ref)


def test_delete_removes_object_pages(object_env):
    _, _, bp = object_env
    store = ObjectStore(bp, "delete.blob")
    ref = store.put(b"delivery receipt" * 500)
    store.delete(ref)
    with pytest.raises(Exception):
        store.get(ref)


def test_object_reference_survives_restart_and_changed_open_order(object_env):
    """Requires ObjectRef to store a stable filename, not a session file_id."""
    path, dm, bp = object_env
    store = ObjectStore(bp, "objects.blob")
    payload = b"FoodBridge food safety certificate"
    ref = store.put(payload)
    bp.flush_all()
    dm.close()

    dm2 = DiskManager(str(path))
    bp2 = BufferPool(dm2, 8)
    # Deliberately change the order in which DiskManager assigns file IDs.
    dm2.open_file("donations.heap")
    reopened = ObjectStore(bp2, "objects.blob")
    assert reopened.get(ref) == payload
    bp2.flush_all()
    dm2.close()

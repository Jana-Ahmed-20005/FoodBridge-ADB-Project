"""Integration tests for embedding update/delete/restart behavior.

These use a deterministic provider so they run offline. They exercise the
actual FoodBridge VectorStore and the persistent embedding registry together.
"""
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.vector.embedding_pipeline import EmbeddingPipeline
from engine.vector.vector_store import VectorStore


class DeterministicProvider:
    def embed(self, text):
        text = text.lower()
        return [float(text.count("bread")), float(text.count("vegetable")), float(len(text))]


def open_pipeline(root):
    disk = DiskManager(str(root))
    pool = BufferPool(disk, 4)
    store = VectorStore("foodbridge_embeddings.vdb", pool)
    pipeline = EmbeddingPipeline(
        DeterministicProvider(), store, str(root / "embedding_registry.json")
    )
    return disk, store, pipeline


def close_pipeline(disk, store):
    store.close()
    disk.close()


def test_embedding_update_delete_and_restart(tmp_path):
    disk, store, pipeline = open_pipeline(tmp_path)
    first = pipeline.upsert(
        "donation:101", "bread available", {"region_id": "north", "status": "available"}
    )
    second = pipeline.upsert(
        "donation:101", "vegetable and bread available",
        {"region_id": "north", "status": "updated"},
    )
    assert second["generation"] == first["generation"] + 1
    assert pipeline.get_vector("donation:101") == (1.0, 1.0, 29.0)
    assert pipeline.registry.get("donation:101")["vector_id"] == second["vector_id"]
    close_pipeline(disk, store)

    # Reopen the actual vector file and JSON registry, as after process restart.
    disk2, store2, pipeline2 = open_pipeline(tmp_path)
    assert pipeline2.get_vector("donation:101") == (1.0, 1.0, 29.0)
    assert pipeline2.registry.get("donation:101")["generation"] == 2
    assert pipeline2.delete("donation:101") is True
    close_pipeline(disk2, store2)

    disk3, store3, pipeline3 = open_pipeline(tmp_path)
    assert pipeline3.get_vector("donation:101") is None
    assert pipeline3.search("bread available") == []
    close_pipeline(disk3, store3)


def test_restart_preserves_other_active_records(tmp_path):
    disk, store, pipeline = open_pipeline(tmp_path)
    pipeline.upsert("donation:1", "bread", {"region_id": 1})
    pipeline.upsert("donation:2", "vegetable", {"region_id": 2})
    close_pipeline(disk, store)

    disk2, store2, reopened = open_pipeline(tmp_path)
    hits = reopened.search("bread", k=2)
    assert len(hits) == 2
    assert {hit.record_id for hit in hits} == {"donation:1", "donation:2"}
    close_pipeline(disk2, store2)

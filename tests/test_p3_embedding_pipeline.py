import math

import pytest

from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.vector.embedding_pipeline import EmbeddingPipeline
from engine.vector.embedding_registry import EmbeddingRegistryError
from engine.vector.vector_store import VectorStore


class TinyDeterministicProvider:
    """Test-only provider; not a semantic production embedding model."""
    def embed(self, text):
        text = text.lower()
        return [float(text.count("food")), float(text.count("bread")), float(len(text))]


@pytest.fixture
def pipeline(tmp_path):
    dm = DiskManager(str(tmp_path))
    bp = BufferPool(dm, 4)
    store = VectorStore("embeddings.vdb", bp)
    service = EmbeddingPipeline(TinyDeterministicProvider(), store, str(tmp_path / "embeddings.json"))
    yield service
    store.close()
    dm.close()


def test_upsert_get_and_generation(pipeline):
    first = pipeline.upsert("donation:1", "food bread", {"region_id": 1})
    second = pipeline.upsert("donation:1", "food food", {"region_id": 2})
    assert first["generation"] == 1
    assert second["generation"] == 2
    assert pipeline.get_vector("donation:1") == (2.0, 0.0, 9.0)
    assert pipeline.registry.get("donation:1")["metadata"]["region_id"] == 2


def test_delete_hides_vector_from_get_and_search(pipeline):
    pipeline.upsert("donation:1", "food bread")
    assert pipeline.delete("donation:1") is True
    assert pipeline.delete("donation:1") is False
    assert pipeline.get_vector("donation:1") is None
    assert pipeline.search("food", k=5) == []


def test_search_returns_active_source_ids_and_metadata(pipeline):
    pipeline.upsert("donation:1", "food bread", {"region_id": 1})
    pipeline.upsert("donation:2", "bread bread", {"region_id": 2})
    hits = pipeline.search("food bread", k=2)
    assert hits[0].record_id == "donation:1"
    assert hits[0].metadata["region_id"] == 1


def test_sync_records_uses_explicit_fields(pipeline):
    result = pipeline.sync_records(
        [
            {"donation_id": 10, "description": "food bread", "region_id": 3},
            {"donation_id": 11, "description": "bread", "region_id": 4},
        ],
        source_id_field="donation_id",
        text_field="description",
        metadata_fields=("region_id",),
    )
    assert [item["source_id"] for item in result] == ["10", "11"]
    assert pipeline.registry.count_active() == 2


def test_invalid_text_or_embedding_is_rejected(tmp_path):
    class BadProvider:
        def embed(self, text):
            return [float("nan")]

    dm = DiskManager(str(tmp_path))
    bp = BufferPool(dm, 2)
    store = VectorStore("bad.vdb", bp)
    service = EmbeddingPipeline(BadProvider(), store, str(tmp_path / "bad.json"))
    with pytest.raises(ValueError, match="finite"):
        service.upsert("x", "non-empty")
    with pytest.raises(ValueError, match="empty"):
        service.upsert("x", "   ")
    store.close()
    dm.close()


def test_registry_survives_restart(tmp_path):
    path = tmp_path / "registry.json"
    from engine.vector.embedding_registry import EmbeddingRegistry
    registry = EmbeddingRegistry(path)
    registry.put("donation:9", "vector-1", 3, {"region_id": 9})
    reopened = EmbeddingRegistry(path)
    assert reopened.get("donation:9")["vector_id"] == "vector-1"
    assert reopened.count_active() == 1


def test_registry_rejects_corrupt_json(tmp_path):
    from engine.vector.embedding_registry import EmbeddingRegistry
    path = tmp_path / "registry.json"
    path.write_text("not-json", encoding="utf-8")
    with pytest.raises(EmbeddingRegistryError):
        EmbeddingRegistry(path)

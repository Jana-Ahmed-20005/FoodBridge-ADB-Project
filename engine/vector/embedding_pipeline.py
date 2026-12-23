"""Embedding generation, versioning, synchronization and exact search."""
from __future__ import annotations

from typing import Any, Iterable
from uuid import uuid4

from .embedding_provider import EmbeddingProvider, validate_embedding
from .embedding_registry import EmbeddingRegistry
from .exact_search import SearchHit, VectorRecord, exact_search
from .vector_store import VectorStore


class EmbeddingPipelineError(RuntimeError):
    pass


class EmbeddingPipeline:
    """Coordinates an injected model, P1 VectorStore and active-vector registry.

    ``registry_path`` should live beside the database files. VectorStore is
    append-only, so upserts create a new vector ID and atomically switch the
    registry pointer. Deletes are logical; historical vector pages are retained.
    """

    def __init__(
        self,
        provider: EmbeddingProvider,
        vector_store: VectorStore,
        registry_path: str,
    ):
        if not callable(getattr(provider, "embed", None)):
            raise TypeError("provider must implement embed(text)")
        if not isinstance(vector_store, VectorStore):
            raise TypeError("vector_store must be a FoodBridge VectorStore")
        self.provider = provider
        self.vector_store = vector_store
        self.registry = EmbeddingRegistry(registry_path)

    @staticmethod
    def _source_id(source_id: Any) -> str:
        result = str(source_id)
        if not result:
            raise ValueError("source_id must not be empty")
        return result

    def embed_text(self, text: str) -> tuple[float, ...]:
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        if not text.strip():
            raise ValueError("text must not be empty")
        return validate_embedding(self.provider.embed(text))

    def upsert(
        self,
        source_id: Any,
        text: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a new embedding version and make it the active version.

        The vector is appended first. If registry persistence fails, the vector
        is an unreachable orphan, not an incorrectly active result.
        """
        sid = self._source_id(source_id)
        vector = self.embed_text(text)
        vector_id = f"{sid}::embedding::{uuid4().hex}"
        safe_metadata = dict(metadata or {})
        safe_metadata.setdefault("source_id", sid)
        self.vector_store.add(vector_id, vector)
        generation = self.registry.put(sid, vector_id, len(vector), safe_metadata)
        return {
            "source_id": sid,
            "vector_id": vector_id,
            "generation": generation,
            "dimension": len(vector),
            "metadata": safe_metadata,
        }

    def delete(self, source_id: Any) -> bool:
        """Logically deactivate the current embedding; old vector bytes remain."""
        return self.registry.deactivate(self._source_id(source_id))

    def get_vector(self, source_id: Any) -> tuple[float, ...] | None:
        entry = self.registry.get(self._source_id(source_id))
        if not entry or not entry["active"]:
            return None
        vector = self.vector_store.get(entry["vector_id"])
        if vector is None:
            raise EmbeddingPipelineError(
                f"active vector {entry['vector_id']!r} is missing from VectorStore"
            )
        if len(vector) != entry["dimension"]:
            raise EmbeddingPipelineError("stored vector dimension disagrees with registry")
        return vector

    def search(
        self,
        query_text: str,
        k: int = 5,
        metric: str = "cosine",
        filter_fn=None,
    ) -> list[SearchHit]:
        """Embed query text and search only currently active source records."""
        query_vector = list(self.embed_text(query_text))
        records: list[VectorRecord] = []
        for source_id, entry in self.registry.active_entries():
            vector = self.vector_store.get(entry["vector_id"])
            if vector is None:
                raise EmbeddingPipelineError(
                    f"active vector {entry['vector_id']!r} is missing from VectorStore"
                )
            if len(vector) != entry["dimension"]:
                raise EmbeddingPipelineError("stored vector dimension disagrees with registry")
            records.append(VectorRecord(
                record_id=source_id,
                vector=list(vector),
                metadata=dict(entry.get("metadata", {})),
            ))
        return exact_search(records, query_vector, k=k, metric=metric, filter_fn=filter_fn)

    def sync_records(
        self,
        records: Iterable[dict[str, Any]],
        *,
        source_id_field: str,
        text_field: str,
        metadata_fields: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Upsert a batch of record dictionaries using explicitly named fields.

        This is deliberately independent of Table/QuerySet until the database
        transaction and record-change hooks are agreed with P1/P2.
        """
        results = []
        for record in records:
            if source_id_field not in record:
                raise KeyError(f"record is missing source ID field {source_id_field!r}")
            if text_field not in record:
                raise KeyError(f"record is missing text field {text_field!r}")
            metadata = {field: record[field] for field in metadata_fields if field in record}
            results.append(self.upsert(record[source_id_field], record[text_field], metadata))
        return results

# P3 Bonus: Embedding Pipeline and Synchronization Foundation

## Scope

This implementation is independent of the unfinished transaction, lock-manager,
record-change-hook, and shard-client integrations. It accepts record dictionaries
through `sync_records()` and uses P1's existing append-only `VectorStore`.

## Components

- `EmbeddingProvider`: injected model interface with `embed(text)`.
- `EmbeddingPipeline`: validates text/model output, writes vectors, tracks active
  versions, supports logical deletion, and performs exact search over active rows.
- `EmbeddingRegistry`: atomically persists the active vector ID, generation,
  dimension, and JSON metadata for each source record.

## Example

```python
pipeline = EmbeddingPipeline(
    provider=my_embedding_model,
    vector_store=vector_store,
    registry_path="data/embeddings.json",
)

pipeline.upsert(
    source_id="donation:100",
    text="Fresh bread and vegetables available for collection",
    metadata={"region_id": 2, "status": "available"},
)

hits = pipeline.search("bread available nearby", k=5)
pipeline.delete("donation:100")
```

## Important boundaries

1. The test provider is deterministic and only tests the contract. It is not a
   semantic embedding model. Inject a real model adapter in application use.
2. VectorStore is append-only. Updating a source creates a new vector ID; the
   registry switches the active pointer. Deletion is logical, so old vector
   records remain physically stored.
3. The vector is appended before the registry is replaced. A registry-write
   failure can leave an unreachable orphan vector, but it will not activate a
   partially registered vector. WAL-backed atomicity is not claimed.
4. `sync_records()` is a manual/batch API. Automatic synchronization after
   Table.insert/update/delete must wait for P1/P2 transaction and storage hooks.
5. Registry JSON and VectorStore are separate persistence resources. Their
   cross-file crash atomicity is not guaranteed until coordinated through WAL.
6. Exact search is a baseline and uses P4's `exact_search`; it is not ANN/HNSW.

## Suggested future integration

After P1/P2 confirm the record mutation and transaction hooks, call `upsert()`
after successful insert/update and `delete()` after successful delete, ideally
through a transactional outbox or WAL-backed change event so vector and source
record state can be reconciled after restart. For sharded records, include the
region/shard identity in metadata and ensure source IDs are globally unique.

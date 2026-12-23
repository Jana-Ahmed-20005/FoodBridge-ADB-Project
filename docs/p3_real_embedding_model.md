# P3: Real semantic embedding model

## What was added

- `SentenceTransformerProvider` adapts a real Sentence Transformers model to
  FoodBridge's existing `EmbeddingProvider.embed(text)` interface.
- Default model: `sentence-transformers/all-MiniLM-L6-v2` (384-dimensional
  sentence embeddings). The provider normalizes vectors by default, which is
  suitable for cosine-similarity search.
- The ML dependency is optional and isolated in `requirements-embeddings.txt`.
- Offline integration tests cover embedding replacement, logical deletion,
  and reopening the vector store and registry after restart.

## Install

Install the optional model package in the project virtual environment:

```powershell
python -m pip install -r requirements-embeddings.txt
```

Sentence Transformers uses PyTorch. If PyTorch is not installed or the
installed build does not match the machine's CUDA setup, install the correct
PyTorch build for that machine before this optional requirements file.

The first model initialization normally downloads the model from Hugging Face.
After it is cached, use `local_files_only=True` to prevent downloads.

## Use with FoodBridge

```python
from engine.storage.disk_manager import DiskManager
from engine.storage.buffer_pool import BufferPool
from engine.vector.vector_store import VectorStore
from engine.vector.embedding_pipeline import EmbeddingPipeline
from engine.vector.sentence_transformer_provider import SentenceTransformerProvider

# Keep these paths under the same persistent database directory.
disk = DiskManager("data")
buffer_pool = BufferPool(disk, 16)
vector_store = VectorStore("foodbridge_embeddings.vdb", buffer_pool)

provider = SentenceTransformerProvider(
    model_name="sentence-transformers/all-MiniLM-L6-v2",
    device="cuda",  # use "cpu" if CUDA is unavailable
    normalize_embeddings=True,
)
pipeline = EmbeddingPipeline(
    provider=provider,
    vector_store=vector_store,
    registry_path="data/embedding_registry.json",
)

pipeline.upsert(
    source_id="donation:101",
    text="Fresh bread and vegetables available for collection",
    metadata={"region_id": 2, "status": "available"},
)
results = pipeline.search("bread and vegetables available nearby", k=5)
for result in results:
    print(result.record_id, result.score, result.metadata)

# When the donation description changes, call upsert again with the same ID.
# When the donation is deleted, call pipeline.delete("donation:101").

vector_store.close()
disk.close()
```

## Model/device choice

Use the same model name and configuration for every stored record and query.
Changing model or embedding dimension requires rebuilding/re-embedding the
collection; do not mix vectors from different models. `device="cuda"` forces
GPU use; `device="cpu"` forces CPU; `device=None` lets the library select.

## Tests

Offline tests (no model download required):

```powershell
python -m pytest -q tests/test_p3_embedding_pipeline.py tests/test_p3_embedding_restart_integration.py tests/test_p3_sentence_transformer_provider.py tests/test_p1_vector_store.py tests/test_vector/test_exact_search.py
```

To test the actual downloaded model manually, run the example above. The unit
tests mock the Sentence Transformers class and therefore do not claim that a
real model has been downloaded or executed.

## Integration boundary / honest status

This is a real model adapter and a usable manual embedding pipeline. It does
not yet automatically hook into `Table.insert/update/delete`, and it does not
make source-row writes plus vector writes one atomic transaction. Those parts
must be connected after P1/P2 agree on WAL, transaction and record-change
interfaces. The registry and VectorStore are separate persistence resources;
crash-atomic cross-file updates are not claimed. VectorStore remains append-only
and deletion is logical. Search currently uses the exact-search baseline, not
P2's ANN/HNSW index.

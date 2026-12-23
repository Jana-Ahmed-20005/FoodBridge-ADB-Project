# P3 Bonus implementation steps

1. Extract `FoodBridge_P3_Bonus_Embedding_Pipeline.zip` into the repository root.
2. Run:

   ```powershell
   python -m pytest -q tests/test_p3_embedding_pipeline.py tests/test_p1_vector_store.py tests/test_vector/test_exact_search.py
   ```

3. Keep the production embedding model outside the database engine. Implement an
   adapter with `embed(text) -> sequence[float]` and inject it into
   `EmbeddingPipeline`.
4. Use globally unique source IDs such as `donation:100` or
   `inventory:batch-55`.
5. Do not wire automatic table-change callbacks yet. Wait for P1/P2's transaction
   and storage hooks, then integrate after successful committed mutations.

## Example integration (application code)

```python
pipeline.upsert(
    source_id=f"donation:{donation_id}",
    text=description,
    metadata={"region_id": region_id, "status": status},
)
```

This is an explicit call example, not a claim that Table operations currently
invoke the pipeline automatically.

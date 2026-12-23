# P1 implementation — M3, M4, M5 and Bonus

This package adds P1-owned components while preserving the existing M1/M2 files.
It does **not** replace the P2/P3/P4 modules or claim their unfinished interfaces
are complete.

## M3 — vectorized execution

Files:
- `engine/query/vectorized.py`: `RecordBatch`, `batch_scan`, `vector_filter`, `vector_project`.
- `engine/query/operators.py`: composable `BatchScan`, `Filter`, `Projection`, `VectorizedPipeline`.

The batch representation is column-oriented Python lists (no NumPy dependency).
`batch_scan(table, batch_size, columns)` consumes the existing `Table.scan()`
contract and accepts either row dictionaries or `(RID, row_dict)` pairs.
Filtering supports `=`, `!=`, `<`, `<=`, `>`, `>=`, `BETWEEN`, `IN`, `IS NULL`,
`IS NOT NULL`, and a caller-supplied predicate. SQL comparison semantics are
used for NULL values (ordinary comparisons do not select NULL rows).

**Integration boundary:** the uploaded repository's `engine/table.py` still has
`Table.scan()` as `NotImplementedError` and is owned by P3. The vectorized layer
is ready to consume that API, and its tests use a Table-compatible fake. Once P3
implements `Table.scan()`, run the integration test against the real Table class.
The query executor is also currently a P4 stub and is not modified here.

## M4 — WAL and ARIES recovery

Files:
- `engine/recovery/log_record.py`: binary, length-delimited, CRC-protected records.
- `engine/recovery/wal.py`: append/read/flush/commit/abort and WAL-before-page helper.
- `engine/recovery/aries.py`: analysis, redo, undo, CLRs and BufferPool page-I/O adapter.
- `engine/storage/page.py`: validated 64-bit `page_lsn` getter/setter; checksum refreshed.

The WAL stores full-page before/after images for UPDATE records. `WAL.apply_update`
forces the WAL record before calling the page writer. `AriesRecovery` is designed
for page-image callbacks; `BufferPoolPageIO` adapts the project's BufferPool.
This is a course-project ARIES subset using full-page images, not a production
implementation with fuzzy checkpoints, log truncation, parallel undo, or torn
write protection. Transactions must use the shared agreed txid/locking contract
with P2/P3 before team-wide integration.

## M5 — sharding

Files:
- `engine/distributed/sharding.py` and `shard_manager.py`: persistent region-to-shard
  metadata, shard/node ownership, reassignment and validation.
- `engine/distributed/router.py`: routes insert/get/region scans to injected shard
  clients using `region_id`.

The router is transport-neutral. P2's Raft/replication and the team's distributed
node/client transport must be connected by the team; this module does not create
network nodes or implement Raft.

## M6 — integration hand-off

P1-specific test coverage is included for page LSN, WAL persistence, recovery,
region routing, vectorized-vs-row results, and vector restart persistence. Full
end-to-end tests involving P2's locks/Raft and P3's Table/MVCC/2PC cannot pass
until those modules and agreed interfaces are implemented and merged.

## Bonus — vector persistence

`engine/vector/vector_store.py` stores source IDs and float64 vectors in BLOB
slotted pages through the existing DiskManager/BufferPool. It supports add/insert,
get by source ID, iteration, count and restart persistence. It deliberately does
not implement ANN; P2 owns HNSW and should rebuild/connect its index from
`iter_vectors()`.

## Tests

Run P1 tests:

```powershell
python -m pytest tests/test_p1_vectorized.py tests/test_p1_wal_aries.py tests/test_p1_sharding.py tests/test_p1_vector_store.py -v
```

Run all tests (full randomized B+ Tree test uses its default workload):

```powershell
python -m pytest tests -v
```

For a quicker local full-suite smoke test on PowerShell:

```powershell
$env:BPTREE_RANDOM_OPS = "1000"
python -m pytest tests -q
Remove-Item Env:BPTREE_RANDOM_OPS
```

## Important integration contracts to agree with teammates

1. P3: `Table.scan(columns=None)` must yield dictionaries or `(RID, dictionary)`.
2. P3: agree on transaction ID allocation and commit/abort logging semantics.
3. P2: agree on page pin/unpin and lock order around WAL page writes.
4. P2/P3: agree on stable shard client methods and region ownership metadata.
5. P2/P4: agree on vector dimension, distance metric and HNSW rebuild policy.

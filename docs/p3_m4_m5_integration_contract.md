# P3 M4/M5 integration contract (initial scaffold)

## What is implemented in this P3 patch

- `DatabaseEngine.transactions` owns a `TransactionManager` and a persistent `foodbridge.wal`.
- `Database.transaction()` / `DatabaseEngine.begin_transaction()` start a WAL-tracked transaction.
- `Transaction.commit()` uses `WAL.commit()`, which forces the COMMIT record before returning.
- `Transaction.abort()` records ABORT and discards its staged MVCC key/value writes.
- `MVCCStore` provides snapshot reads and staged writes for generic `(table, key)` values.
- `TransactionManager.apply_page_update(...)` delegates to P1's WAL method, which forces the update record before calling the supplied page writer.
- `Database.select_vectorized(...)` is an explicit bridge from P3 structured filters to P1 `BatchScan` / `Filter` / `Projection` operators.
- `RoutedOperations` delegates region-based insert/get/scan to P1's injected `ShardRouter`.
- `DistributedTransactionCoordinator` is an initial 2PC control-flow prototype for P3 M5.

## Critical limitations (do not describe as complete ACID yet)

1. `Database.transaction()` does not currently wrap `Table.insert/update/delete`. Existing table writes are still performed by the normal engine path and are not automatically page-image logged.
2. `MVCCStore` is in-memory and is not the version representation used by HeapFile/ColumnStore. It proves snapshot/version semantics in isolation only.
3. `AriesRecovery` is not automatically run during `DatabaseEngine` startup. Startup recovery and transaction undo need integration with P1's page IO adapter.
4. The lock manager is optional. P2's exact interface must be agreed before lock acquisition is used by normal operations.
5. Vectorized execution is exposed as an explicit API path. P4 still needs to add optimizer/plan-based choice and benchmark it against the existing executor.
6. `RoutedOperations` expects P1 shard clients to implement `insert(table, record)`, `get(table, key)`, and `scan(table, **kwargs)`. The key semantics and region filter semantics must be agreed by the team.
7. 2PC currently has no durable coordinator decision log, timeout/retry protocol, or crash recovery. It is a control-flow scaffold only.

## P1 WAL integration contract

P3 transaction lifecycle uses:

- `wal.begin(txid)` on begin.
- `wal.commit(txid)` on commit; P1's implementation forces COMMIT and END before return.
- `wal.abort(txid)` on abort.
- `wal.apply_update(txid, file_id, page_id, before_image, after_image, write_page)` for a page update. P1's method forces the UPDATE record before invoking `write_page`.

**Required next step:** agree how BufferPool/HeapFile obtains the before-image and active txid for every dirty page. Current BufferPool `_write_back` writes directly to DiskManager and has no transaction context or original page image. Do not simply call `log_update` after the page has already been changed; that breaks WAL ordering.

## P2 lock-manager integration contract

The initial expected adapter is:

```python
lock_manager.acquire(txid: int, resource: object, mode: str = "X")
lock_manager.release_all(txid: int)
```

If P2 has different method names/arguments, change the small `LockManagerProtocol`/adapter rather than coupling P3 to P2 internals. P2 should also clarify blocking, timeout, and deadlock-victim behavior.

## P4/P1 vectorized execution contract

P3's `VectorizedSelectAdapter` builds:

`BatchScan(table, batch_size, required_columns) -> Filter* -> Projection`

It currently supports the simple predicates implemented by P1's vector operators (`=`, `!=`, `<`, `<=`, `>`, `>=`, `BETWEEN`). P4 can call this adapter from the physical-plan executor when the selected plan is a compatible table scan. Index scans and joins remain on the existing execution path until separately integrated.

## P1 sharding contract

`RoutedOperations` is a facade over the existing `ShardRouter` and intentionally does not own transport. Each injected shard client should expose:

- `insert(table_name, record)`
- `get(table_name, key)`
- `scan(table_name, **filters)`

A region-scoped insert requires `record["region_id"]`. P1/P3/P4 must agree whether get keys are primary-key values or RIDs, and whether region predicates are always enforced by the shard client.

## P3 M5 2PC next step

The coordinator accepts participant objects with `participant_id`, `prepare(txid) -> bool`, `commit(txid)`, and `abort(txid)`. P1 shard clients can be wrapped as participants once a local participant transaction API is available. A durable coordinator log and recovery of in-doubt decisions are required before claiming fault-tolerant distributed atomic commit.

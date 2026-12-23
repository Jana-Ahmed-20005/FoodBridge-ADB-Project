# P2 Implementation — M3, M4, M5, M6 and Bonus

This README documents Person 2's components added to **FoodBridge-ADB-Project**.
All existing M1/M2 files and P1/P3/P4 modules are preserved, with one small
additive method (`DatabaseEngine.execute_join`) in `engine/query/executor.py`.

## Course Repo Check (`csai302-course`)

Before writing code, we checked the course labs and reused what fit our engine:
- **Reused / adapted:**
  - `labs/lab07/deadlock_demo.py` -> 3-color DFS wait-for cycle detection, extended in `engine/transactions/deadlock.py` to return the cycle path and select a victim.
  - `labs/lab09/raft.py` -> Raft state machine (election, `RequestVote`, `AppendEntries`, log matching, partitions, crash/restart, leases), extended in `engine/distributed/raft.py` to replicate FoodBridge table commands (`insert`, `delete`, `set`).
  - `labs/lab09/vector_search.py` -> multi-layer HNSW graph and diversity heuristic, adapted in `engine/vector/hnsw.py` to support both `cosine` and `euclidean`, string/int IDs, metadata filtering, updates/deletes with rebuild, and integration with P1's `VectorStore` and P4's `VectorRecord`/`SearchHit`.
- **Written custom:**
  - `labs/lab05/executors.py` only implements integer-key index-pair hash joins, so `engine/query/joins.py` was written from scratch for FoodBridge row dicts and `Table` objects (`inner`, `left`, `right`, `full`, composite keys, SQL NULL semantics, collision prefixing).

## Modules Added / Updated

### M3 — Joins
- `engine/query/joins.py`: `nested_loop_join`, `hash_join`, `join_tables`
- `engine/query/executor.py`: added `DatabaseEngine.execute_join(...)`
- `tests/test_p2_joins.py`: correctness tests comparing both algorithms and `Table` / `DatabaseEngine` integration
- `benchmarks/bench_p2_joins.py`: runtime comparison across dataset sizes -> `benchmarks/results/p2_joins.csv`, `benchmarks/plots/p2_joins.png`

### M4 — Lock Manager & Deadlock Detection
- `engine/transactions/__init__.py`
- `engine/transactions/deadlock.py`: `DeadlockError`, `find_cycle`, `has_cycle`, `select_victim`
- `engine/transactions/lock_manager.py`: thread-safe `LockManager` with `LockMode.SHARED` / `LockMode.EXCLUSIVE`, re-entrancy, `S -> X` upgrades, FIFO waiting queues, automatic deadlock detection, victim abort, `release_all`, and timeout handling
- `tests/test_p2_locks_deadlock.py`: compatibility, blocking, upgrades, timeout, 2-tx and 3-tx deadlock cycles

### M5 & M6 — Raft Consensus & Replication
- `engine/distributed/raft.py`: `Cluster`, `RaftNode`, `Entry`, `Message`, `Network`
- `engine/distributed/replication.py`: `ReplicatedShard` (implements P1 `ShardRouter`'s `insert`/`get`/`scan` contract) and `build_replicated_router(shard_manager, ...)`
- `tests/test_p2_raft_replication.py`: election safety, leader failover, follower catch-up, network partition/heal, consistency checks, and `ShardRouter` integration

### Bonus — HNSW ANN Index
- `engine/vector/hnsw.py`: `HNSWIndex` (cosine & euclidean, `add`/`insert`/`update`/`delete`/`rebuild`, `build_from_records`, `build_from_store`, filtered `search`, `layer_sizes`, `memory_bytes_estimate`)
- `tests/test_p2_hnsw.py`: recall@5 vs `exact_search`, updates/deletes/rebuild, metadata filtering, restart rebuild from P1 `VectorStore`
- `benchmarks/bench_bonus.py`: HNSW vs exact search (Recall@10, latency, QPS, distance count, build time, memory) -> `benchmarks/results/bonus_hnsw.csv`, `benchmarks/plots/bonus_hnsw.png`

## Benchmark Summary

- **M3 Joins (`benchmarks/bench_p2_joins.py`, 5 runs/size):**
  - 100×200: NLJ 9.61 ms vs Hash 0.41 ms (23.5× speedup)
  - 300×600: NLJ 87.32 ms vs Hash 1.22 ms (71.3× speedup)
  - 600×1200: NLJ 339.26 ms vs Hash 2.59 ms (131.1× speedup)
  - 1200×2400: NLJ 1375.73 ms vs Hash 4.55 ms (302.6× speedup)
- **Bonus HNSW vs Exact (`benchmarks/bench_bonus.py`, n=1500, dim=32, k=10):**
  - Exact: Recall@10 = 1.000, 18.873 ms/query, 53.0 QPS, 1500 distances
  - HNSW (`ef=16`): Recall@10 = 0.870, 0.228 ms/query, 4389.2 QPS, 312 distances
  - HNSW (`ef=32`): Recall@10 = 0.957, 0.341 ms/query, 2931.6 QPS, 473 distances
  - HNSW (`ef=64`): Recall@10 = 1.000, 0.574 ms/query, 1741.3 QPS, 729 distances
  - HNSW (`ef=128`): Recall@10 = 1.000, 0.990 ms/query, 1010.5 QPS, 1045 distances

## Running Tests & Benchmarks

```bash
# Run all P2 tests (works with unittest or pytest)
python3 -m unittest tests/test_p2_joins.py tests/test_p2_locks_deadlock.py tests/test_p2_raft_replication.py tests/test_p2_hnsw.py -v

# Run benchmarks
python3 benchmarks/bench_p2_joins.py
python3 benchmarks/bench_bonus.py
```

## Integration Notes for Teammates
- **P1 (`ShardRouter` / `VectorStore`):** `ReplicatedShard` plugs directly into `ShardRouter`, and `HNSWIndex.build_from_store(store)` rebuilds directly from `VectorStore.iter_vectors()`.
- **P3 (`TransactionManager` / `MVCC`):** call `lock_manager.acquire(tx_id, resource_id, LockMode.SHARED | LockMode.EXCLUSIVE)`, handle `DeadlockError` by aborting the transaction, and call `lock_manager.release_all(tx_id)` on commit/abort.
- **P4 (`CostBasedOptimizer` / `hybrid_search`):** call `engine.execute_join(...)` or `join_tables(...)`, and wire `HNSWIndex.search(..., filter_fn=...)` into `hybrid_search` for approximate hybrid search.

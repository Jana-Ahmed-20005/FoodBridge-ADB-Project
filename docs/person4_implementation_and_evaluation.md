# FoodBridge ADB Project — Person 4 Implementation & Evaluation

**Owner:** Person 4 (Query Engine, Data, Exact Vector Search, Benchmarks, Testing)  
**Environment:** Windows 11, Python 3.14.10, pytest 9.2.0

---

## 1. Completed & Verified Deliverables

### M3 — Query Processing & Cost-Based Optimization
- **`engine/query/plan.py`**: Structured physical plan nodes (`PlanNode`, `SeqScanNode`, `IndexScanNode`, `FilterNode`, `ProjectNode`) with cost/row estimates and compact inline strings.
- **`engine/query/visualizer.py`**: ASCII execution-plan tree renderer (`format_plan`) and candidate-plan comparison formatter (`format_plan_comparison`).
- **`engine/query/optimizer.py`**: `CostBasedOptimizer` collecting exact table/column statistics (`row_count`, `distinct_count`, `null_count`, `min_value`, `max_value`) via `Table.scan()`, estimating predicate selectivity and operator costs, and selecting the lowest estimated-cost scan path (`SeqScan` vs. B+ Tree / LSM `IndexScan`).
- **`engine/query/executor.py`**: Integrated `CostBasedOptimizer` and `format_plan` into `DatabaseEngine._exec_select()`. Invalidates cached stats on insert. `EXPLAIN SELECT` now returns the full visual plan tree.
- **`tests/test_query/test_optimizer.py`**: 5 unit tests covering statistics collection, selective equality → index scan, unselective equality → seq scan, predicate-less scan, and plan visualization.
- **`benchmarks/bench_m3.py`**: Adapted single-table TPC-H-style query subset on generated FoodBridge data.
  - Raw CSV: `benchmarks/results/m3_queries.csv`
  - Chart: `benchmarks/plots/m3_query_perf.png`

#### Key M3 Benchmark Results (donations=1,000, readings=2,000)
| Query | No Index (SeqScan) | Optimized (Indexed) | Rows | Selected Plan |
|---|---:|---:|---:|---|
| `Q1_point_eq` | 5.657 ms | **0.120 ms** | 1 | `IndexScan` (B+ Tree, ~47× speedup) |
| `Q2_range_between` | 10.343 ms | 13.108 ms | 101 | `SeqScan` |
| `Q3_full_scan` | 5.996 ms | 6.627 ms | 1000 | `SeqScan` |
| `Q4_unselective_eq` | 5.535 ms | 5.624 ms | 17 | `SeqScan` |

### M5 — Exact Vector Search
- **`engine/vector/exact_search.py`**: Deterministic top-k `cosine` similarity and `euclidean` distance search with dimension validation, zero-vector handling, structured metadata filtering, tie-breaking by `record_id`, and `reference_full_scan` verification helper.
- **`tests/test_vector/test_exact_search.py`**: 5 unit tests covering empty datasets, invalid inputs/dimensions, zero vectors, cosine/Euclidean ranking with ties, and filtered reference equivalence.
- **`benchmarks/bench_m5.py`**: Latency and throughput scaling benchmark across `n = 500, 1000, 2500, 5000` (`dim = 32`, `k = 10`).
  - Raw CSV: `benchmarks/results/m5_exact_vector.csv`
  - Chart: `benchmarks/plots/m5_vector_scaling.png`

#### Key M5 Benchmark Results (`dim=32`, `k=10`)
| Dataset Size (`n`) | Metric | Filter | Median Latency (ms) | Throughput (QPS) |
|---:|---|---|---:|---:|
| 500 | cosine | unfiltered | 9.156 | 109.2 |
| 500 | cosine | filtered (Cairo) | 3.936 | 254.1 |
| 1000 | cosine | unfiltered | 18.146 | 55.1 |
| 1000 | cosine | filtered (Cairo) | 7.997 | 125.0 |
| 2500 | cosine | unfiltered | 46.815 | 21.4 |
| 2500 | cosine | filtered (Cairo) | 19.773 | 50.6 |
| 5000 | cosine | unfiltered | 101.897 | 9.8 |
| 5000 | cosine | filtered (Cairo) | 42.529 | 23.5 |

### Bonus — Hybrid Search Foundation
- **`engine/query/hybrid_search.py`**: Combines structured equality/callable filters with exact vector similarity (`hybrid_search`) plus `recall_at_k` helper for future ANN comparison.
- **`tests/test_hybrid_search/test_hybrid_search.py`**: 2 unit tests verifying hybrid filtering and `Recall@k`.

---

## 2. Items Pending Teammate Dependencies
| Task | Owner Needed | Missing API / Module |
|---|---|---|
| Join cost estimation & optimization (M3) | Person 2 | `engine/query/joins.py` (nested-loop & hash join) |
| Deadlock & locking integration tests (M4) | Person 2 | `engine/transactions/lock_manager.py`, `deadlock.py` |
| Crash-injection & recovery tests (M4) | Person 1 | `engine/recovery/wal.py`, `aries.py` |
| Transaction / MVCC tests & `bench_m4.py` (M4) | Person 3 | `engine/transactions/manager.py`, `mvcc.py` |
| Distributed performance benchmarks (M5) | Persons 1–3 | Sharding, Raft replication, 2PC coordinator |
| HNSW/ANN integration & `bench_bonus.py` (Bonus) | Person 2 | `engine/vector/hnsw.py` |

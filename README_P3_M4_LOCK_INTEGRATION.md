# P3 M4 — LockManager integration patch

## Files
- `engine/query/executor.py`: constructs P2's `LockManager` and injects it into P3's `TransactionManager`.
- `engine/transactions/manager.py`: normalizes `LockMode`/`S`/`X`, forwards optional lock timeouts, and aborts transactions after deadlock or lock-timeout exceptions so previously held locks are released.
- `tests/test_p3_transactions.py`: adds engine wiring, shared-to-exclusive upgrade, commit/abort release, and lock-timeout cleanup tests.

## Apply
Copy the three files into the same paths in your repository, replacing the existing files. Review/merge if teammates have made concurrent edits to these files.

## Verify
Run:
```powershell
python -m pytest -q tests/test_p3_transactions.py tests/test_p2_locks_deadlock.py
```

The patch was tested against the supplied latest repository with:
```powershell
python -m pytest -q tests/test_p3_api.py tests/test_p3_api_executor_integration.py tests/test_p3_transactions.py tests/test_p3_vectorized_select_adapter.py tests/test_p3_embedding_pipeline.py tests/test_p3_embedding_restart_integration.py tests/test_p2_locks_deadlock.py tests/test_p2_raft_replication.py tests/test_p2_joins.py tests/test_p2_hnsw.py
```
Result: **60 passed**.

## Scope limitation
This patch connects transaction lifecycle to P2's lock manager. It does **not** make `Database.insert/update/delete` physically transactional, implement page-level WAL/BufferPool integration, or add ARIES startup recovery. Those remain separate M4 tasks. Lock resources are currently caller-defined identifiers; table operations do not yet acquire them automatically.

# P3 M3 — API to query executor integration

## What changed

- `Database.select()` now builds a structured `SelectStmt` and submits it to
  `DatabaseEngine.execute_select_statement()`.
- The executor's public structured entry point delegates to the existing
  `_exec_select()` path, so the existing optimizer, index selection, and plan
  generation are reused.
- Equality and comparison predicates (`=`, `!=`, `<`, `<=`, `>`, `>=`, `between`)
  are pushed into the query executor.
- API-only `in` and `is_null` filters remain residual filters because the
  current parser/executor predicate model does not implement them.
- Sorting and limit are applied by the API after executor results are returned.
  They are not yet physical plan operators.
- If residual filters are used with projection, all columns are fetched first
  and projection is applied after residual filtering.

## Dependency / integration contract for P4

The API now depends on this public method:

```python
DatabaseEngine.execute_select_statement(stmt: SelectStmt) -> ExecutionResult
```

P4 should preserve this method (or provide an equivalent public method with the
same signature) when updating `engine/query/executor.py`. The method should
route the statement through the normal optimizer/executor path, not implement a
separate scan.

## Explicit limitations

- This stage integrates single-table SELECT with P4's existing optimizer.
- JOIN support and join optimization depend on P2's join operators and P4's
  optimizer integration.
- UPDATE/DELETE index maintenance is still deliberately guarded in the
  existing API; it must be coordinated with the actual B+ Tree/LSM delete and
  update semantics before removing those guards.
- This is not transaction support. P3's MVCC/transaction manager is an M4 task.

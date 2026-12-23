# P3 Vectorized SELECT Adapter Contract

`engine.integration.vectorized_select.VectorizedSelectAdapter` is a stateless
scan/filter/project adapter. P4's optimizer remains responsible for selecting
the vectorized plan. It should only dispatch here for compatible sequential
table scans; index scans and joins should continue through the existing path.

```python
adapter = VectorizedSelectAdapter(batch_size=512)
if adapter.can_execute(table, filters=filters, projections=projections):
    rows = adapter.execute(table, filters=filters, projections=projections)
else:
    # Fall back to the ordinary executor.
    ...
```

Both `execute` and `can_execute` accept:

- `filters=None` or a mapping of column names to values / `(operator, value)`
  pairs. Supported operators: `=`, `==`, `!=`, `<>`, `<`, `<=`, `>`, `>=`,
  and `BETWEEN`.
- `projections=None` for all schema columns, or a sequence of column names.

The adapter returns `list[dict]`, matching the executor's row format. It does
not sort, limit, perform joins, use indexes, or implement residual `IN` and
`IS NULL` expressions. `can_execute` returns `False` for unsupported operators,
malformed BETWEEN values, and unknown filter/projection columns. `execute`
raises `ValueError` for an incompatible request so the caller can safely
choose the normal execution path instead.

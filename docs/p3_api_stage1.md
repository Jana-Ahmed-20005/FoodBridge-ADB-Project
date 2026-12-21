# P3 M3 — ORM/API stage 1

This patch adds `engine.api.Database` and `QuerySet` over the existing `DatabaseEngine`.

## Example

```python
from engine.query.executor import DatabaseEngine
from engine.api import Database

with DatabaseEngine(data_dir="data/") as engine:
    engine.init_foodbridge_schema()
    db = Database(engine)
    db.insert("regions", region_id=1, name="Cairo")
    rows = db.table("regions").filter(region_id=(">=", 1)).values("name").all()
    print(rows)
```

## Security boundary

Table and column identifiers are validated against a conservative identifier grammar and then checked against the catalog schema. Filter values are passed as Python values to the structured API; they are never concatenated into SQL. This API therefore does not expose a raw SQL-string interpolation path.

## Current limitations / integration contracts

- `select` currently performs a scan through the existing Table API. P4's query executor/optimizer can later route this API through vectorized operators and indexes.
- `update` and `delete` are currently supported only for row-layout tables without indexes. They deliberately refuse to mutate indexed tables until P4 provides index-key maintenance; silently allowing stale indexes would be incorrect.
- `Database` wraps the existing `DatabaseEngine`; it does not create another storage engine.
- Transactions are not implemented in this stage. M4's transaction manager will later provide transaction-scoped reads/writes and commit/abort behavior.

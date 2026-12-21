"""Safe, ORM-style API over the existing FoodBridge DatabaseEngine.

The API accepts table/column names separately from values. It never builds SQL
strings from user input, so values cannot become executable SQL syntax.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from engine.query.executor import DatabaseEngine

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALLOWED_OPS = {"=", "!=", "<", "<=", ">", ">=", "between", "in", "is_null"}


def _identifier(value: str, kind: str = "identifier") -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"Invalid {kind}: {value!r}")
    return value


def _matches(row: dict[str, Any], filters: dict[str, Any] | None) -> bool:
    """Evaluate structured filters; values are data, never parsed as SQL."""
    if not filters:
        return True
    for column, condition in filters.items():
        value = row.get(column)
        if isinstance(condition, tuple) and len(condition) == 2:
            op, expected = condition
            op = str(op).lower()
        else:
            op, expected = "=", condition
        if op not in _ALLOWED_OPS:
            raise ValueError(f"Unsupported filter operator: {op}")
        if op == "is_null":
            ok = (value is None) is bool(expected)
        elif value is None:
            ok = False
        elif op == "=": ok = value == expected
        elif op == "!=": ok = value != expected
        elif op == "<": ok = value < expected
        elif op == "<=": ok = value <= expected
        elif op == ">": ok = value > expected
        elif op == ">=": ok = value >= expected
        elif op == "between":
            if not isinstance(expected, (tuple, list)) or len(expected) != 2:
                raise ValueError("between expects a (lower, upper) pair")
            ok = expected[0] <= value <= expected[1]
        elif op == "in":
            ok = value in expected
        else:
            ok = False
        if not ok:
            return False
    return True


class QuerySet:
    """Small lazy query builder for one table."""
    def __init__(self, db: "Database", table: str):
        self.db = db
        self.table = _identifier(table, "table name")
        self._filters: dict[str, Any] = {}
        self._columns: list[str] | None = None
        self._limit: int | None = None
        self._order_by: str | None = None
        self._descending = False

    def filter(self, **conditions: Any) -> "QuerySet":
        self._filters.update(conditions)
        return self

    def values(self, *columns: str) -> "QuerySet":
        self._columns = [_identifier(c, "column name") for c in columns] if columns else None
        return self

    def order_by(self, column: str, descending: bool = False) -> "QuerySet":
        self._order_by = _identifier(column, "column name")
        self._descending = bool(descending)
        return self

    def limit(self, count: int) -> "QuerySet":
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("limit must be a non-negative integer")
        self._limit = count
        return self

    def all(self) -> list[dict[str, Any]]:
        return self.db.select(
            self.table, filters=self._filters, columns=self._columns,
            order_by=self._order_by, descending=self._descending, limit=self._limit,
        )

    def first(self) -> dict[str, Any] | None:
        rows = self.limit(1).all()
        return rows[0] if rows else None

    def count(self) -> int:
        return len(self.all())


class Database:
    """P3 facade over DatabaseEngine; does not own or replace storage."""
    def __init__(self, engine: DatabaseEngine):
        if not isinstance(engine, DatabaseEngine):
            raise TypeError("engine must be an existing DatabaseEngine")
        self.engine = engine

    def table(self, name: str) -> QuerySet:
        name = _identifier(name, "table name")
        if name not in self.engine.tables:
            raise KeyError(f"Unknown table: {name}")
        return QuerySet(self, name)

    def insert(self, table: str, **values: Any):
        table = _identifier(table, "table name")
        if table not in self.engine.tables:
            raise KeyError(f"Unknown table: {table}")
        schema = self.engine.tables[table].schema
        unknown = set(values) - set(schema.column_names())
        if unknown:
            raise ValueError(f"Unknown columns: {sorted(unknown)}")
        record = {c.name: values.get(c.name) for c in schema.columns}
        # Existing serializer validates types and nullability.
        return self.engine.insert_record(table, record)

    def select(
        self, table: str, *, filters: dict[str, Any] | None = None,
        columns: Iterable[str] | None = None, order_by: str | None = None,
        descending: bool = False, limit: int | None = None,
    ) -> list[dict[str, Any]]:
        table = _identifier(table, "table name")
        if table not in self.engine.tables:
            raise KeyError(f"Unknown table: {table}")
        schema_cols = set(self.engine.tables[table].schema.column_names())
        for col in (filters or {}):
            _identifier(col, "column name")
            if col not in schema_cols: raise ValueError(f"Unknown column: {col}")
        selected = list(columns) if columns is not None else None
        if selected is not None:
            for col in selected:
                _identifier(col, "column name")
                if col not in schema_cols: raise ValueError(f"Unknown column: {col}")
        if order_by is not None:
            _identifier(order_by, "column name")
            if order_by not in schema_cols: raise ValueError(f"Unknown column: {order_by}")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
            raise ValueError("limit must be a non-negative integer")
        rows = []
        for item in self.engine.tables[table].scan():
            # Row layout yields (RID, row); ColumnStore yields row dictionaries.
            row = item[1] if isinstance(item, tuple) and len(item) == 2 else item
            if self.engine.tables[table].layout == "column":
                row = {k: v for k, v in row.items() if k != "row_id"}
            if _matches(row, filters):
                rows.append(row)
        if order_by is not None:
            rows.sort(key=lambda r: (r[order_by] is None, r[order_by]), reverse=descending)
        if selected is not None:
            rows = [{c: r[c] for c in selected} for r in rows]
        if limit is not None:
            rows = rows[:limit]
        return rows

    def update(self, table: str, filters: dict[str, Any], **changes: Any) -> int:
        table = _identifier(table, "table name")
        if table not in self.engine.tables: raise KeyError(f"Unknown table: {table}")
        if not changes: return 0
        tbl = self.engine.tables[table]
        known = set(tbl.schema.column_names())
        if set(changes) - known: raise ValueError("Update contains unknown columns")
        if tbl.layout != "row":
            raise NotImplementedError("UPDATE is currently supported only for row-layout tables")
        if any(m["table"] == table for m in self.engine.indexes.values()):
            raise NotImplementedError("UPDATE on indexed tables requires P4's index-maintenance integration")
        count = 0
        for rid, old in list(tbl.scan()):
            if _matches(old, filters):
                tbl.update(rid, {**old, **changes})
                count += 1
        return count

    def delete(self, table: str, filters: dict[str, Any]) -> int:
        table = _identifier(table, "table name")
        if table not in self.engine.tables: raise KeyError(f"Unknown table: {table}")
        tbl = self.engine.tables[table]
        if tbl.layout != "row":
            raise NotImplementedError("DELETE is currently supported only for row-layout tables")
        if any(m["table"] == table for m in self.engine.indexes.values()):
            raise NotImplementedError("DELETE on indexed tables requires P4's index-maintenance integration")
        count = 0
        for rid, row in list(tbl.scan()):
            if _matches(row, filters):
                tbl.delete(rid)
                count += 1
        return count

    def close(self) -> None:
        self.engine.close()

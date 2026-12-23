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

    def transaction(self):
        """Start a transaction lifecycle/MVCC context.

        This foundation currently stages MVCC key/value writes; it does not
        yet wrap Table.insert/update/delete in an atomic physical transaction.
        """
        return self.engine.begin_transaction()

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
        """Execute a safe structured SELECT through the query optimizer/executor.

        Equality and comparison predicates are pushed into the M3 executor.
        The API-only ``in`` and ``is_null`` operators are evaluated as residual
        filters after executor execution because the current SQL predicate model
        does not represent them yet.
        """
        table = _identifier(table, "table name")
        if table not in self.engine.tables:
            raise KeyError(f"Unknown table: {table}")

        schema_cols = set(self.engine.tables[table].schema.column_names())
        selected = list(columns) if columns is not None else None
        if selected is not None:
            for col in selected:
                _identifier(col, "column name")
                if col not in schema_cols:
                    raise ValueError(f"Unknown column: {col}")

        if order_by is not None:
            _identifier(order_by, "column name")
            if order_by not in schema_cols:
                raise ValueError(f"Unknown column: {order_by}")

        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit < 0
        ):
            raise ValueError("limit must be a non-negative integer")

        pushed_predicates = []
        residual_filters: dict[str, Any] = {}
        for col, condition in (filters or {}).items():
            _identifier(col, "column name")
            if col not in schema_cols:
                raise ValueError(f"Unknown column: {col}")

            if isinstance(condition, tuple) and len(condition) == 2:
                op, expected = condition
                op = str(op).lower()
            else:
                op, expected = "=", condition

            if op not in _ALLOWED_OPS:
                raise ValueError(f"Unsupported filter operator: {op}")
            if op == "between" and (
                not isinstance(expected, (tuple, list)) or len(expected) != 2
            ):
                raise ValueError("between expects a (lower, upper) pair")
            if op == "in" and not isinstance(expected, (tuple, list, set, frozenset)):
                raise ValueError("in expects a list, tuple, or set of values")
            if op == "is_null" and not isinstance(expected, bool):
                raise ValueError("is_null expects True or False")

            if op in {"=", "!=", "<", "<=", ">", ">=", "between"}:
                from engine.query.parser import Predicate
                pushed_predicates.append(
                    Predicate(column=col, op=op.upper(), value=expected)
                )
            else:
                residual_filters[col] = (op, expected)

        # Residual predicates need their columns available. Sorting also
        # needs its key even when that key is not part of the final projection.
        needs_post_projection = bool(residual_filters) or (
            selected is not None and order_by is not None and order_by not in selected
        )
        if residual_filters:
            executor_columns = None
        elif selected is not None and order_by is not None and order_by not in selected:
            executor_columns = list(dict.fromkeys([*selected, order_by]))
        else:
            executor_columns = selected
        from engine.query.parser import SelectStmt
        stmt = SelectStmt(
            table=table,
            columns=executor_columns,
            predicates=pushed_predicates,
            explain=False,
        )
        result = self.engine.execute_select_statement(stmt)
        rows = result.rows

        if residual_filters:
            rows = [row for row in rows if _matches(row, residual_filters)]

        if order_by is not None:
            rows.sort(
                key=lambda row: (row[order_by] is None, row[order_by]),
                reverse=descending,
            )

        if selected is not None and needs_post_projection:
            rows = [{col: row[col] for col in selected} for row in rows]

        if limit is not None:
            rows = rows[:limit]
        return rows

    def select_vectorized(self, table: str, *, filters: dict[str, Any] | None = None, columns: Iterable[str] | None = None, batch_size: int = 512) -> list[dict[str, Any]]:
        """Run a compatible scan/filter/project query through P1 batch operators.

        This explicit path remains available while P4 integrates automatic
        vectorized plan selection into the optimizer and executor.
        """
        table = _identifier(table, "table name")
        if table not in self.engine.tables:
            raise KeyError(f"Unknown table: {table}")

        schema_cols = set(self.engine.tables[table].schema.column_names())
        selected = list(columns) if columns is not None else None
        if selected is not None:
            for col in selected:
                _identifier(col, "column name")
                if col not in schema_cols:
                    raise ValueError(f"Unknown column: {col}")

        # Keep the API's familiar validation messages before adapter dispatch.
        for col, condition in (filters or {}).items():
            _identifier(col, "column name")
            if col not in schema_cols:
                raise ValueError(f"Unknown column: {col}")
            op, value = condition if isinstance(condition, tuple) and len(condition) == 2 else ("=", condition)
            op = str(op).upper()
            if op not in {"=", "==", "!=", "<>", "<", "<=", ">", ">=", "BETWEEN"}:
                raise ValueError(f"Unsupported vectorized filter operator: {op}")
            if op == "BETWEEN" and (not isinstance(value, (tuple, list)) or len(value) != 2):
                raise ValueError("BETWEEN expects a (lower, upper) pair")

        from engine.integration.vectorized_select import VectorizedSelectAdapter
        adapter = VectorizedSelectAdapter(batch_size=batch_size)
        target = self.engine.tables[table]
        if not adapter.can_execute(target, filters=filters, projections=selected):
            raise ValueError("Query is not supported by the vectorized scan adapter")
        return adapter.execute(target, filters=filters, projections=selected)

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

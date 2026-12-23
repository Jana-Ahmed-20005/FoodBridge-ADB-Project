"""P3 adapter for scan-only vectorized SELECT execution.

The adapter intentionally does not choose plans or inspect indexes. P4's
optimizer should call ``can_execute`` only after it has selected a compatible
sequential table scan, then dispatch to ``execute``. Unsupported expressions
are rejected so the caller can fall back to the ordinary executor.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from engine.query.operators import BatchScan, Filter, Projection


_COMPARISON_OPS = {"=", "==", "!=", "<>", "<", "<=", ">", ">=", "BETWEEN"}


def _normalize_filters(filters: Mapping[str, Any] | None):
    """Return normalized (column, operator, value) entries or None if unsupported."""
    if filters is None:
        return []
    if not isinstance(filters, Mapping):
        return None

    normalized = []
    for column, condition in filters.items():
        if not isinstance(column, str) or not column:
            return None
        if isinstance(condition, tuple) and len(condition) == 2:
            op, value = condition
        else:
            op, value = "=", condition
        op = str(op).strip().upper()
        if op not in _COMPARISON_OPS:
            return None
        if op == "BETWEEN" and (
            not isinstance(value, (tuple, list)) or len(value) != 2
        ):
            return None
        normalized.append((column, op, value))
    return normalized


@dataclass(frozen=True)
class VectorizedSelectAdapter:
    """Stateless vectorized scan adapter returning ordinary row dictionaries."""

    batch_size: int = 512

    def __post_init__(self):
        if isinstance(self.batch_size, bool) or not isinstance(self.batch_size, int) or self.batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")

    def can_execute(self, table, filters=None, projections=None) -> bool:
        """Whether this adapter can safely execute a scan/filter/project query."""
        if table is None or not hasattr(table, "schema") or not callable(getattr(table, "scan", None)):
            return False
        try:
            schema_columns = set(table.schema.column_names())
        except (AttributeError, TypeError):
            return False

        normalized = _normalize_filters(filters)
        if normalized is None or any(column not in schema_columns for column, _, _ in normalized):
            return False

        if projections is not None:
            if isinstance(projections, (str, bytes)) or not isinstance(projections, Sequence):
                return False
            if any(not isinstance(column, str) or column not in schema_columns for column in projections):
                return False
        return True

    def execute(self, table, filters=None, projections=None) -> list[dict[str, Any]]:
        """Execute a compatible sequential scan and return ``list[dict]`` rows.

        Filters use the Database API shape, e.g. ``{"price": (">=", 10)}``
        or ``{"status": "available"}``. Supported operators are equality,
        inequality, ordering comparisons, and BETWEEN. IN/IS NULL and callable
        expressions are deliberately left to the regular executor.
        """
        if not self.can_execute(table, filters, projections):
            raise ValueError("Query is not supported by the vectorized scan adapter")

        schema_columns = list(table.schema.column_names())
        selected = list(projections) if projections is not None else schema_columns
        normalized = _normalize_filters(filters)
        required = list(dict.fromkeys([*selected, *(column for column, _, _ in normalized)]))

        root = BatchScan(table, batch_size=self.batch_size, columns=required)
        for column, op, value in normalized:
            root = Filter(root, column=column, op=op, value=value)
        if selected != required:
            root = Projection(root, selected)

        return [row for batch in root.execute() for row in batch.to_rows()]

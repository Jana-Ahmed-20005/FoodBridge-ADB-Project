"""Small dependency-free vectorized execution primitives (P1, M3).

A batch is column-oriented: each key maps to a list of values of equal length.
The implementation deliberately uses Python lists so the engine has no NumPy
runtime dependency and can operate directly on decoded table records.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence


class BatchError(ValueError):
    pass


@dataclass
class RecordBatch:
    columns: dict[str, list[Any]]
    row_count: int | None = None

    def __post_init__(self):
        if not isinstance(self.columns, dict):
            raise TypeError("columns must be a dictionary")
        lengths = {len(v) for v in self.columns.values()}
        if len(lengths) > 1:
            raise BatchError("all columns in a batch must have equal length")
        inferred = next(iter(lengths), 0)
        if self.row_count is None:
            self.row_count = inferred
        elif self.row_count < 0 or (self.columns and self.row_count != inferred):
            raise BatchError("row_count does not match column lengths")

    def __len__(self) -> int:
        return int(self.row_count or 0)

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(self.columns)

    def to_rows(self) -> list[dict[str, Any]]:
        return [{name: values[i] for name, values in self.columns.items()} for i in range(len(self))]

    @classmethod
    def from_rows(cls, rows: Iterable[Mapping[str, Any]], columns: Sequence[str] | None = None) -> "RecordBatch":
        materialized = list(rows)
        if columns is None:
            columns = list(materialized[0].keys()) if materialized else []
        names = list(columns)
        data = {name: [] for name in names}
        for row in materialized:
            missing = set(names) - set(row)
            if missing:
                raise BatchError(f"row is missing columns: {sorted(missing)}")
            for name in names:
                data[name].append(row[name])
        return cls(data, len(materialized))

    def select(self, columns: Sequence[str]) -> "RecordBatch":
        names = list(columns)
        unknown = set(names) - set(self.columns)
        if unknown:
            raise KeyError(f"unknown columns: {sorted(unknown)}")
        return RecordBatch({name: self.columns[name][:] for name in names}, len(self))

    def filter(self, mask: Sequence[bool]) -> "RecordBatch":
        if len(mask) != len(self):
            raise BatchError("filter mask length must equal batch row count")
        keep = [i for i, flag in enumerate(mask) if bool(flag)]
        return RecordBatch({name: [values[i] for i in keep] for name, values in self.columns.items()}, len(keep))

    def take(self, indices: Sequence[int]) -> "RecordBatch":
        if any(i < 0 or i >= len(self) for i in indices):
            raise IndexError("batch row index out of range")
        return RecordBatch({name: [values[i] for i in indices] for name, values in self.columns.items()}, len(indices))


def chunks(iterable: Iterable[Any], batch_size: int) -> Iterator[list[Any]]:
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
        raise ValueError("batch_size must be a positive integer")
    batch = []
    for item in iterable:
        batch.append(item)
        if len(batch) == batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def batch_scan(table: Any, batch_size: int = 1024, columns: Sequence[str] | None = None) -> Iterator[RecordBatch]:
    """Read Table.scan() incrementally and yield column-oriented batches.

    Supports scans yielding dictionaries or (RID, dictionary) pairs.
    """
    scan = table.scan(columns=columns) if columns is not None else table.scan()
    emitted = False
    for group in chunks(scan, batch_size):
        rows = [item[1] if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], Mapping) else item for item in group]
        emitted = True
        yield RecordBatch.from_rows(rows, columns)
    if not emitted:
        schema = getattr(table, "schema", None)
        names = list(columns) if columns is not None else (schema.column_names() if schema is not None and hasattr(schema, "column_names") else [])
        yield RecordBatch({name: [] for name in names}, 0)


def vector_filter(batch: RecordBatch, predicate: Callable[[Mapping[str, Any]], bool] | None = None, *, column: str | None = None, op: str | None = None, value: Any = None) -> RecordBatch:
    """Filter rows by callable or a single-column comparison."""
    if predicate is None:
        if column is None or op is None:
            raise ValueError("provide predicate or column and op")
        if column not in batch.columns:
            raise KeyError(column)
        funcs = {
            "=": lambda a, b: a is not None and b is not None and a == b,
            "==": lambda a, b: a is not None and b is not None and a == b,
            "!=": lambda a, b: a is not None and b is not None and a != b,
            "<>": lambda a, b: a is not None and b is not None and a != b,
            "<": lambda a, b: a is not None and a < b,
            "<=": lambda a, b: a is not None and a <= b,
            ">": lambda a, b: a is not None and a > b,
            ">=": lambda a, b: a is not None and a >= b,
            "IS NULL": lambda a, b: a is None,
            "IS NOT NULL": lambda a, b: a is not None,
            "BETWEEN": lambda a, b: a is not None and b[0] <= a <= b[1],
            "NOT BETWEEN": lambda a, b: a is not None and not (b[0] <= a <= b[1]),
            "IN": lambda a, b: a is not None and a in b,
            "NOT IN": lambda a, b: a is not None and a not in b,
        }
        if op.upper() not in funcs:
            raise ValueError(f"unsupported filter operator: {op}")
        fn = funcs[op.upper()]
        if op.upper() in ("BETWEEN", "NOT BETWEEN") and (not isinstance(value, (tuple, list)) or len(value) != 2):
            raise ValueError("BETWEEN expects a (lower, upper) pair")
        mask = [fn(v, value) for v in batch.columns[column]]
    else:
        rows = batch.to_rows()
        mask = [bool(predicate(row)) for row in rows]
    return batch.filter(mask)


def vector_project(batch: RecordBatch, columns: Sequence[str]) -> RecordBatch:
    return batch.select(columns)


# Names kept explicit for callers/tests and for future optimized implementations.
VectorizedBatch = RecordBatch
filter_batch = vector_filter
project_batch = vector_project

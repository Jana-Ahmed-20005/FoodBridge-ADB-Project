"""Composable batch operators used by the M3 query pipeline (P1)."""
from __future__ import annotations
from typing import Any, Callable, Iterable, Iterator, Sequence
from .vectorized import RecordBatch, batch_scan, vector_filter, vector_project


class BatchScan:
    def __init__(self, table, batch_size: int = 1024, columns: Sequence[str] | None = None):
        self.table, self.batch_size, self.columns = table, batch_size, columns
    def execute(self) -> Iterator[RecordBatch]:
        yield from batch_scan(self.table, self.batch_size, self.columns)


class Filter:
    def __init__(self, child, predicate: Callable | None = None, *, column=None, op=None, value=None):
        self.child, self.predicate = child, predicate
        self.column, self.op, self.value = column, op, value
    def execute(self):
        for batch in self.child.execute():
            out = vector_filter(batch, self.predicate, column=self.column, op=self.op, value=self.value)
            if len(out):
                yield out


class Projection:
    def __init__(self, child, columns: Sequence[str]):
        self.child, self.columns = child, list(columns)
    def execute(self):
        for batch in self.child.execute():
            yield vector_project(batch, self.columns)


class VectorizedPipeline:
    """Convenience runner; produces dictionaries in result order."""
    def __init__(self, table, batch_size=1024, predicate=None, filter_column=None, filter_op=None, filter_value=None, projection=None):
        node = BatchScan(table, batch_size)
        if predicate is not None or filter_column is not None:
            node = Filter(node, predicate, column=filter_column, op=filter_op, value=filter_value)
        if projection is not None:
            node = Projection(node, projection)
        self.root = node
    def execute(self):
        for batch in self.root.execute():
            yield from batch.to_rows()

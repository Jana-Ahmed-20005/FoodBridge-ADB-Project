"""P3 bridge: translate a simple SelectStmt into P1 batch operators.

This is deliberately a separate execution path so P4 can integrate it into
DatabaseEngine's cost-based plan selection without conflicting file edits.
"""
from __future__ import annotations
from dataclasses import dataclass
from engine.query.operators import BatchScan, Filter, Projection
from engine.query.executor import ExecutionResult


@dataclass(frozen=True)
class VectorizedSelectAdapter:
    batch_size: int = 512

    def execute(self, table, stmt) -> ExecutionResult:
        schema_columns = table.schema.column_names()
        selected = list(stmt.columns) if stmt.columns is not None else list(schema_columns)
        required = list(dict.fromkeys([*selected, *(p.column for p in stmt.predicates)]))
        root = BatchScan(table, batch_size=self.batch_size, columns=required)
        for predicate in stmt.predicates:
            op = predicate.op.upper()
            if op == "BETWEEN": op = "BETWEEN"
            root = Filter(root, column=predicate.column, op=op, value=predicate.value)
        if selected != required:
            root = Projection(root, selected)
        rows = [row for batch in root.execute() for row in batch.to_rows()]
        return ExecutionResult(rows=rows, plan=f"VectorizedScan(table={table.name}, batch_size={self.batch_size}, filters={len(stmt.predicates)}, projection={selected})", rows_affected=len(rows))

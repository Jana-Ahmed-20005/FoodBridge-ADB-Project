"""Execution plan nodes for FoodBridge DB query engine (M3).  Owner: P4

Defines structured physical plan operators produced by the cost-based
optimizer and consumed by both the executor and the plan visualizer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .parser import Predicate


@dataclass
class PlanNode:
    """Base class for all physical execution plan operators."""

    estimated_cost: float = 0.0
    estimated_rows: float = 0.0

    def children(self) -> list[PlanNode]:
        return []

    def label(self) -> str:
        return self.__class__.__name__

    def details(self) -> list[str]:
        return []

    def to_inline_str(self) -> str:
        """Compact single-line representation compatible with ExecutionResult.plan."""
        return self.label()


@dataclass
class SeqScanNode(PlanNode):
    """Full sequential scan over a Table."""

    table: str = ""
    layout: str = "row"
    pushed_columns: list[str] | None = None

    def label(self) -> str:
        return "Seq Scan"

    def details(self) -> list[str]:
        info = [f"Table: {self.table}", f"Layout: {self.layout}"]
        if self.pushed_columns is not None:
            info.append(f"Columns: {', '.join(self.pushed_columns)}")
        info.append(f"Estimated Cost: {self.estimated_cost:.2f}")
        info.append(f"Estimated Rows: {self.estimated_rows:.2f}")
        return info

    def to_inline_str(self) -> str:
        return f"SeqScan(table={self.table}, cost={self.estimated_cost:.2f}, rows={self.estimated_rows:.1f})"


@dataclass
class IndexScanNode(PlanNode):
    """Point, prefix, or range lookup using a B+ Tree or LSM index."""

    table: str = ""
    index_name: str = ""
    index_kind: str = "bplus"          # "bplus" or "lsm"
    scan_mode: str = "full_eq"         # "full_eq", "prefix_eq", "prefix_eq_range", "range_0"
    index_columns: list[str] = field(default_factory=list)
    lookup_key: Any = None             # scalar/tuple for eq/prefix_eq
    lo_bound: Any = None               # lower bound for range scans
    hi_bound: Any = None               # upper bound for range scans
    prefix_columns: list[str] = field(default_factory=list)
    range_column: str | None = None

    def label(self) -> str:
        if self.scan_mode in ("range_0", "prefix_eq_range"):
            return "Index Range Scan"
        if self.scan_mode == "prefix_eq":
            return "Index Prefix Scan"
        return "Index Scan"

    def details(self) -> list[str]:
        info = [
            f"Table: {self.table}",
            f"Index: {self.index_name} ({self.index_kind.upper()})",
            f"Columns: {', '.join(self.index_columns)}",
            f"Mode: {self.scan_mode}",
        ]
        if self.scan_mode in ("full_eq", "prefix_eq"):
            info.append(f"Key: {self.lookup_key!r}")
        else:
            info.append(f"Bounds: ({self.lo_bound!r}, {self.hi_bound!r})")
        info.append(f"Estimated Cost: {self.estimated_cost:.2f}")
        info.append(f"Estimated Rows: {self.estimated_rows:.2f}")
        return info

    def to_inline_str(self) -> str:
        if self.scan_mode == "full_eq":
            return (
                f"IndexScan(index={self.index_name}, kind={self.index_kind}, "
                f"table={self.table}, key={self.lookup_key!r}, "
                f"cost={self.estimated_cost:.2f}, rows={self.estimated_rows:.1f})"
            )
        if self.scan_mode == "prefix_eq":
            return (
                f"IndexPrefixScan(index={self.index_name}, kind={self.index_kind}, "
                f"table={self.table}, prefix={self.lookup_key!r}, "
                f"cost={self.estimated_cost:.2f}, rows={self.estimated_rows:.1f})"
            )
        return (
            f"IndexRangeScan(index={self.index_name}, kind={self.index_kind}, "
            f"table={self.table}, bounds=({self.lo_bound!r}, {self.hi_bound!r}), "
            f"cost={self.estimated_cost:.2f}, rows={self.estimated_rows:.1f})"
        )


@dataclass
class FilterNode(PlanNode):
    """Residual predicate evaluation on top of a scan operator."""

    child: PlanNode | None = None
    predicates: list[Predicate] = field(default_factory=list)

    def children(self) -> list[PlanNode]:
        return [self.child] if self.child is not None else []

    def label(self) -> str:
        return "Filter"

    def details(self) -> list[str]:
        conds = " AND ".join(f"{p.column} {p.op} {p.value!r}" for p in self.predicates)
        return [
            f"Condition: {conds}",
            f"Estimated Cost: {self.estimated_cost:.2f}",
            f"Estimated Rows: {self.estimated_rows:.2f}",
        ]

    def to_inline_str(self) -> str:
        child_str = self.child.to_inline_str() if self.child else ""
        conds = " AND ".join(f"{p.column} {p.op} {p.value!r}" for p in self.predicates)
        return f"{child_str} -> Filter({conds})" if child_str else f"Filter({conds})"


@dataclass
class ProjectNode(PlanNode):
    """Column projection operator (root of SELECT execution plans)."""

    child: PlanNode | None = None
    columns: list[str] | None = None   # None means SELECT *

    def children(self) -> list[PlanNode]:
        return [self.child] if self.child is not None else []

    def label(self) -> str:
        return "Projection"

    def details(self) -> list[str]:
        proj = "*" if self.columns is None else ", ".join(self.columns)
        return [
            f"Columns: {proj}",
            f"Estimated Cost: {self.estimated_cost:.2f}",
            f"Estimated Rows: {self.estimated_rows:.2f}",
        ]

    def to_inline_str(self) -> str:
        child_str = self.child.to_inline_str() if self.child else ""
        proj = "*" if self.columns is None else ", ".join(self.columns)
        return f"{child_str} -> Project({proj})" if child_str else f"Project({proj})"


@dataclass
class JoinNode(PlanNode):
    """Physical join operator comparing nested-loop and hash join plans."""

    left: PlanNode | None = None
    right: PlanNode | None = None
    left_on: str | list[str] = ""
    right_on: str | list[str] = ""
    algorithm: str = "hash"
    join_type: str = "inner"

    def children(self) -> list[PlanNode]:
        return [c for c in (self.left, self.right) if c is not None]

    def label(self) -> str:
        return f"Join ({self.algorithm})"

    def details(self) -> list[str]:
        return [
            f"Type: {self.join_type}",
            f"On: {self.left_on} = {self.right_on}",
            f"Estimated Cost: {self.estimated_cost:.2f}",
            f"Estimated Rows: {self.estimated_rows:.2f}",
        ]

    def to_inline_str(self) -> str:
        l_str = self.left.to_inline_str() if self.left else ""
        r_str = self.right.to_inline_str() if self.right else ""
        return f"Join({self.algorithm}, {self.join_type}, {self.left_on}={self.right_on})[{l_str}, {r_str}]"

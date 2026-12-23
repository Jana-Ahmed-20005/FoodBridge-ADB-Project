"""Cost-based query optimizer for FoodBridge DB (M3).  Owner: P4

Collects real table/column statistics via the public Table.scan() API,
estimates predicate selectivity and operator costs, compares candidate
SeqScan and IndexScan plans, and returns the lowest estimated-cost plan.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from engine.integration.vectorized_select import VectorizedSelectAdapter
from engine.table import Table
from .parser import Predicate, SelectStmt
from .plan import FilterNode, IndexScanNode, JoinNode, PlanNode, ProjectNode, SeqScanNode


# Cost model constants (relative I/O and CPU units)
SEQ_PAGE_COST = 1.0
RANDOM_PAGE_COST = 4.0
CPU_TUPLE_COST = 0.01
CPU_INDEX_TUPLE_COST = 0.005
ROWS_PER_PAGE = 50.0  # Approximate tuples per 4 KB page when not tracked by storage


@dataclass
class ColumnStats:
    """Statistics collected for a single column."""

    name: str
    distinct_count: int = 0
    null_count: int = 0
    min_value: Any = None
    max_value: Any = None


@dataclass
class TableStats:
    """Statistics collected for a single table."""

    table: str
    row_count: int = 0
    estimated_pages: float = 1.0
    columns: dict[str, ColumnStats] = field(default_factory=dict)


@dataclass
class OptimizationResult:
    """Output of the optimizer: the chosen plan plus all evaluated candidates."""

    plan: ProjectNode
    scan_plan: SeqScanNode | IndexScanNode
    candidates: list[SeqScanNode | IndexScanNode]
    index_meta: dict[str, Any] | None = None
    table_stats: TableStats | None = None
    use_vectorized: bool = False


class CostBasedOptimizer:
    """Cost-based optimizer for single-table SELECT queries."""

    def __init__(
        self,
        rows_per_page: float = ROWS_PER_PAGE,
        vectorized_adapter: VectorizedSelectAdapter | None = None,
    ):
        self.rows_per_page = rows_per_page
        self.vectorized_adapter = vectorized_adapter
        self._stats_cache: dict[str, TableStats] = {}

    def invalidate_stats(self, table_name: str | None = None) -> None:
        """Clear cached statistics for one table or all tables."""
        if table_name is None:
            self._stats_cache.clear()
        else:
            self._stats_cache.pop(table_name, None)

    def collect_stats(self, tbl: Table, force: bool = False) -> TableStats:
        """Compute exact table and column statistics using Table.scan()."""
        if not force and tbl.name in self._stats_cache:
            return self._stats_cache[tbl.name]

        col_names = tbl.schema.column_names()
        distinct_sets: dict[str, set[Any]] = {c: set() for c in col_names}
        null_counts: dict[str, int] = {c: 0 for c in col_names}
        mins: dict[str, Any] = {c: None for c in col_names}
        maxs: dict[str, Any] = {c: None for c in col_names}
        row_count = 0

        for item in tbl.scan():
            # Row layout yields (RID, row); ColumnStore yields a row dict
            # containing its synthetic row_id field.
            row = item[1] if isinstance(item, tuple) and len(item) == 2 else item
            row_count += 1
            for c in col_names:
                val = row.get(c)
                if val is None:
                    null_counts[c] += 1
                    continue
                try:
                    distinct_sets[c].add(val)
                except TypeError:
                    pass
                try:
                    if mins[c] is None or val < mins[c]:
                        mins[c] = val
                    if maxs[c] is None or val > maxs[c]:
                        maxs[c] = val
                except TypeError:
                    pass

        col_stats = {
            c: ColumnStats(
                name=c,
                distinct_count=len(distinct_sets[c]),
                null_count=null_counts[c],
                min_value=mins[c],
                max_value=maxs[c],
            )
            for c in col_names
        }
        est_pages = max(1.0, math.ceil(row_count / self.rows_per_page)) if row_count > 0 else 1.0
        stats = TableStats(
            table=tbl.name,
            row_count=row_count,
            estimated_pages=est_pages,
            columns=col_stats,
        )
        self._stats_cache[tbl.name] = stats
        return stats

    def estimate_predicate_selectivity(self, pred: Predicate, stats: TableStats) -> float:
        """Estimate the fraction of rows (0.0..1.0] satisfying one predicate."""
        cstats = stats.columns.get(pred.column)
        if stats.row_count == 0 or cstats is None or cstats.distinct_count == 0:
            return 0.1 if pred.op == "=" else 0.33

        ndv = cstats.distinct_count
        op = pred.op

        if op == "=":
            return max(1.0 / max(stats.row_count, 1), 1.0 / ndv)
        if op == "!=":
            return max(0.0, 1.0 - (1.0 / ndv))

        min_v, max_v = cstats.min_value, cstats.max_value
        if op == "BETWEEN" and isinstance(pred.value, tuple) and len(pred.value) == 2:
            lo, hi = pred.value
            if _is_numeric(min_v) and _is_numeric(max_v) and _is_numeric(lo) and _is_numeric(hi) and max_v > min_v:
                clamped_lo = max(float(min_v), float(lo))
                clamped_hi = min(float(max_v), float(hi))
                if clamped_hi < clamped_lo:
                    return 1.0 / max(stats.row_count, 1)
                return max(1.0 / max(stats.row_count, 1), (clamped_hi - clamped_lo) / (float(max_v) - float(min_v)))
            return 0.25

        if op in ("<", "<=", ">", ">="):
            val = pred.value
            if _is_numeric(min_v) and _is_numeric(max_v) and _is_numeric(val) and max_v > min_v:
                span = float(max_v) - float(min_v)
                fval = float(val)
                if op in ("<", "<="):
                    frac = (fval - float(min_v)) / span
                else:
                    frac = (float(max_v) - fval) / span
                return min(1.0, max(1.0 / max(stats.row_count, 1), frac))
            return 0.33

        return 0.5

    def estimate_selectivity(self, predicates: list[Predicate], stats: TableStats) -> float:
        """Combined selectivity assuming predicate independence."""
        if not predicates:
            return 1.0
        sel = 1.0
        for p in predicates:
            sel *= self.estimate_predicate_selectivity(p, stats)
        return max(0.0, min(1.0, sel))

    def _estimate_seq_scan_cost(self, tbl: Table, stats: TableStats, columns: list[str] | None) -> float:
        if tbl.layout == "column" and columns is not None:
            total_cols = max(1, len(tbl.schema.columns))
            col_ratio = max(1, len(columns)) / total_cols
        else:
            col_ratio = 1.0
        io_cost = SEQ_PAGE_COST * stats.estimated_pages * col_ratio
        cpu_cost = CPU_TUPLE_COST * stats.row_count
        return io_cost + cpu_cost

    def _estimate_index_scan_cost(
        self,
        stats: TableStats,
        est_rows: float,
        index_kind: str,
        scan_mode: str = "full_eq",
    ) -> float:
        n = max(1, stats.row_count)
        tree_height = max(1.0, math.log2(n))
        if scan_mode == "full_eq" and est_rows <= 1.0:
            # Point lookup returning <= 1 row avoids scanning the table
            base = 0.25 if index_kind == "bplus" else 0.35
            return base + (CPU_INDEX_TUPLE_COST * tree_height)
        # LSM trees may check multiple levels/SSTables compared to a single B+ Tree descent
        lookup_overhead = tree_height * (1.25 if index_kind == "lsm" else 1.0)
        index_cpu = CPU_INDEX_TUPLE_COST * est_rows
        # Random heap fetches for matching RIDs
        fetch_io = RANDOM_PAGE_COST * min(est_rows, stats.estimated_pages * 2.0)
        return lookup_overhead + index_cpu + fetch_io

    @staticmethod
    def _range_bounds(pred: Predicate) -> tuple[Any, Any]:
        if pred.op == "BETWEEN":
            return pred.value[0], pred.value[1]
        if pred.op in (">", ">="):
            return pred.value, None
        if pred.op in ("<", "<="):
            return None, pred.value
        return None, None

    def _build_index_candidates(
        self,
        tbl: Table,
        predicates: list[Predicate],
        indexes: dict[str, dict[str, Any]],
        stats: TableStats,
    ) -> list[tuple[IndexScanNode, dict[str, Any], set[str]]]:
        """Generate all valid IndexScanNode candidates and their covered columns."""
        if not predicates:
            return []

        eq_preds = {p.column: p for p in predicates if p.op == "="}
        range_preds = {p.column: p for p in predicates if p.op in ("BETWEEN", "<", "<=", ">", ">=")}
        candidates: list[tuple[IndexScanNode, dict[str, Any], set[str]]] = []

        for meta in indexes.values():
            if meta["table"] != tbl.name:
                continue
            cols: list[str] = meta["columns"]
            kind: str = meta["kind"]

            # 1. Full equality match on all index columns
            if all(c in eq_preds for c in cols):
                key = eq_preds[cols[0]].value if len(cols) == 1 else tuple(eq_preds[c].value for c in cols)
                sel = self.estimate_selectivity([eq_preds[c] for c in cols], stats)
                est_rows = max(1.0, stats.row_count * sel) if stats.row_count > 0 else 0.0
                cost = self._estimate_index_scan_cost(stats, est_rows, kind, scan_mode="full_eq")
                node = IndexScanNode(
                    table=tbl.name,
                    index_name=meta["name"],
                    index_kind=kind,
                    scan_mode="full_eq",
                    index_columns=list(cols),
                    lookup_key=key,
                    estimated_cost=cost,
                    estimated_rows=est_rows,
                )
                candidates.append((node, meta, set(cols)))
                continue

            # 2. Leading equality prefix match
            prefix_cols: list[str] = []
            for c in cols:
                if c in eq_preds:
                    prefix_cols.append(c)
                else:
                    break

            if prefix_cols:
                next_idx = len(prefix_cols)
                if next_idx < len(cols) and cols[next_idx] in range_preds and kind == "bplus":
                    rcol = cols[next_idx]
                    rp = range_preds[rcol]
                    prefix = tuple(eq_preds[c].value for c in prefix_cols)
                    lo_val, hi_val = self._range_bounds(rp)
                    lo_key = (*prefix, lo_val) if lo_val is not None else prefix
                    hi_key = (*prefix, hi_val) if hi_val is not None else prefix
                    used_preds = [eq_preds[c] for c in prefix_cols] + [rp]
                    sel = self.estimate_selectivity(used_preds, stats)
                    est_rows = max(1.0, stats.row_count * sel) if stats.row_count > 0 else 0.0
                    cost = self._estimate_index_scan_cost(stats, est_rows, kind)
                    node = IndexScanNode(
                        table=tbl.name,
                        index_name=meta["name"],
                        index_kind=kind,
                        scan_mode="prefix_eq_range",
                        index_columns=list(cols),
                        lo_bound=lo_key,
                        hi_bound=hi_key,
                        prefix_columns=prefix_cols,
                        range_column=rcol,
                        estimated_cost=cost,
                        estimated_rows=est_rows,
                    )
                    candidates.append((node, meta, set(prefix_cols) | {rcol}))
                elif kind == "bplus":
                    prefix = tuple(eq_preds[c].value for c in prefix_cols)
                    used_preds = [eq_preds[c] for c in prefix_cols]
                    sel = self.estimate_selectivity(used_preds, stats)
                    est_rows = max(1.0, stats.row_count * sel) if stats.row_count > 0 else 0.0
                    cost = self._estimate_index_scan_cost(stats, est_rows, kind)
                    node = IndexScanNode(
                        table=tbl.name,
                        index_name=meta["name"],
                        index_kind=kind,
                        scan_mode="prefix_eq",
                        index_columns=list(cols),
                        lookup_key=prefix,
                        prefix_columns=prefix_cols,
                        estimated_cost=cost,
                        estimated_rows=est_rows,
                    )
                    candidates.append((node, meta, set(prefix_cols)))
            elif cols[0] in range_preds:
                # 3. Leading range predicate
                rp = range_preds[cols[0]]
                lo_val, hi_val = self._range_bounds(rp)
                sel = self.estimate_selectivity([rp], stats)
                est_rows = max(1.0, stats.row_count * sel) if stats.row_count > 0 else 0.0
                cost = self._estimate_index_scan_cost(stats, est_rows, kind)
                node = IndexScanNode(
                    table=tbl.name,
                    index_name=meta["name"],
                    index_kind=kind,
                    scan_mode="range_0",
                    index_columns=list(cols),
                    lo_bound=lo_val,
                    hi_bound=hi_val,
                    range_column=cols[0],
                    estimated_cost=cost,
                    estimated_rows=est_rows,
                )
                candidates.append((node, meta, {cols[0]}))

        return candidates

    def optimize_select(
        self,
        stmt: SelectStmt,
        tbl: Table,
        indexes: dict[str, dict[str, Any]],
        force_refresh_stats: bool = False,
    ) -> OptimizationResult:
        """Choose the lowest estimated-cost plan for a single-table SELECT."""
        stats = self.collect_stats(tbl, force=force_refresh_stats)

        # Always consider SeqScan
        seq_cost = self._estimate_seq_scan_cost(tbl, stats, stmt.columns)
        seq_node = SeqScanNode(
            table=tbl.name,
            layout=tbl.layout,
            pushed_columns=list(stmt.columns) if (tbl.layout == "column" and stmt.columns is not None) else None,
            estimated_cost=seq_cost,
            estimated_rows=float(stats.row_count),
        )

        idx_candidates = self._build_index_candidates(tbl, stmt.predicates, indexes, stats)
        all_candidates: list[SeqScanNode | IndexScanNode] = [seq_node] + [c[0] for c in idx_candidates]

        # Select lowest estimated cost; tie-break in favor of IndexScan for determinism
        chosen_scan: SeqScanNode | IndexScanNode = seq_node
        chosen_meta: dict[str, Any] | None = None
        for node, meta, _covered in idx_candidates:
            if node.estimated_cost < chosen_scan.estimated_cost:
                chosen_scan = node
                chosen_meta = meta

        # Build FilterNode if predicates exist
        all_sel = self.estimate_selectivity(stmt.predicates, stats)
        final_rows = (stats.row_count * all_sel) if stats.row_count > 0 else 0.0
        root: PlanNode = chosen_scan
        if stmt.predicates:
            filter_cost = chosen_scan.estimated_cost + CPU_TUPLE_COST * chosen_scan.estimated_rows
            root = FilterNode(
                child=chosen_scan,
                predicates=list(stmt.predicates),
                estimated_cost=filter_cost,
                estimated_rows=final_rows,
            )

        proj_cost = root.estimated_cost + (CPU_TUPLE_COST * 0.1 * root.estimated_rows)
        proj_node = ProjectNode(
            child=root,
            columns=list(stmt.columns) if stmt.columns is not None else None,
            estimated_cost=proj_cost,
            estimated_rows=root.estimated_rows,
        )

        use_vectorized = False
        if isinstance(chosen_scan, SeqScanNode) and self.vectorized_adapter is not None:
            filters = predicates_to_filters(stmt.predicates)
            if filters is not None and self.vectorized_adapter.can_execute(tbl, filters, stmt.columns):
                use_vectorized = True

        return OptimizationResult(
            plan=proj_node,
            scan_plan=chosen_scan,
            candidates=all_candidates,
            index_meta=chosen_meta,
            table_stats=stats,
            use_vectorized=use_vectorized,
        )



    def estimate_join_cost(
        self,
        left_stats: TableStats,
        right_stats: TableStats,
        algorithm: str,
    ) -> float:
        """Estimate join cost for nested_loop vs hash join."""
        l_rows = max(0, left_stats.row_count)
        r_rows = max(0, right_stats.row_count)
        if algorithm == "nested_loop":
            return (
                SEQ_PAGE_COST * left_stats.estimated_pages
                + l_rows * SEQ_PAGE_COST * right_stats.estimated_pages
                + CPU_TUPLE_COST * l_rows * r_rows
            )
        if algorithm == "hash":
            return (
                SEQ_PAGE_COST * (left_stats.estimated_pages + right_stats.estimated_pages)
                + CPU_TUPLE_COST * (l_rows + r_rows) * 1.5
            )
        raise ValueError(f"Unsupported join algorithm: {algorithm}")

    def optimize_join(
        self,
        left_tbl: Table,
        right_tbl: Table,
        left_on: str | list[str],
        right_on: str | list[str] | None = None,
        join_type: str = "inner",
        force_refresh_stats: bool = False,
    ) -> JoinNode:
        """Choose the lowest estimated-cost join algorithm (hash vs nested_loop)."""
        l_stats = self.collect_stats(left_tbl, force=force_refresh_stats)
        r_stats = self.collect_stats(right_tbl, force=force_refresh_stats)
        r_on = left_on if right_on is None else right_on

        l_scan = SeqScanNode(
            table=left_tbl.name,
            layout=left_tbl.layout,
            estimated_cost=self._estimate_seq_scan_cost(left_tbl, l_stats, None),
            estimated_rows=float(l_stats.row_count),
        )
        r_scan = SeqScanNode(
            table=right_tbl.name,
            layout=right_tbl.layout,
            estimated_cost=self._estimate_seq_scan_cost(right_tbl, r_stats, None),
            estimated_rows=float(r_stats.row_count),
        )

        nl_cost = self.estimate_join_cost(l_stats, r_stats, "nested_loop")
        hash_cost = self.estimate_join_cost(l_stats, r_stats, "hash")
        chosen_algo = "hash" if hash_cost <= nl_cost else "nested_loop"
        chosen_cost = min(hash_cost, nl_cost)
        est_rows = float(max(l_stats.row_count, r_stats.row_count))

        return JoinNode(
            left=l_scan,
            right=r_scan,
            left_on=left_on,
            right_on=r_on,
            algorithm=chosen_algo,
            join_type=join_type,
            estimated_cost=chosen_cost,
            estimated_rows=est_rows,
        )


def predicates_to_filters(predicates: list[Predicate]) -> dict[str, Any] | None:
    """Convert SQL Predicate objects into VectorizedSelectAdapter filter dict.

    Returns None if a column appears multiple times so the caller falls back
    safely to the row-based executor.
    """
    filters: dict[str, Any] = {}
    for p in predicates:
        if p.column in filters:
            return None
        filters[p.column] = (p.op, p.value)
    return filters


def _is_numeric(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)

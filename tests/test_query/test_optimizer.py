"""Unit tests for M3 plan nodes, visualizer, and cost-based optimizer.  Owner: P4"""
from __future__ import annotations

import pytest

from engine.query.optimizer import CostBasedOptimizer
from engine.query.parser import Predicate, SelectStmt
from engine.query.plan import FilterNode, IndexScanNode, ProjectNode, SeqScanNode
from engine.query.visualizer import format_plan, format_plan_comparison
from engine.storage.buffer_pool import BufferPool
from engine.storage.disk_manager import DiskManager
from engine.storage.record import Column, ColumnType, Schema
from engine.table import Table


def _make_inventory_table(tmp_path, n_rows: int = 500) -> Table:
    disk = DiskManager(str(tmp_path))
    bp = BufferPool(disk, num_frames=32)
    schema = Schema([
        Column("id", ColumnType.INT, nullable=False),
        Column("warehouse_id", ColumnType.INT, nullable=False),
        Column("category", ColumnType.VARCHAR, nullable=False),
        Column("qty", ColumnType.FLOAT, nullable=False),
    ])
    tbl = Table("inventory", schema, bp, layout="row")
    for i in range(n_rows):
        tbl.insert({
            "id": i,
            "warehouse_id": i % 5,
            "category": "dairy" if i % 2 == 0 else "produce",
            "qty": float(i),
        })
    return tbl


def test_collect_stats_counts_rows_ndv_and_bounds(tmp_path):
    tbl = _make_inventory_table(tmp_path, n_rows=200)
    opt = CostBasedOptimizer()
    stats = opt.collect_stats(tbl)

    assert stats.table == "inventory"
    assert stats.row_count == 200
    assert stats.columns["id"].distinct_count == 200
    assert stats.columns["id"].min_value == 0
    assert stats.columns["id"].max_value == 199
    assert stats.columns["warehouse_id"].distinct_count == 5
    assert stats.columns["category"].distinct_count == 2


def test_optimizer_prefers_index_for_selective_equality(tmp_path):
    tbl = _make_inventory_table(tmp_path, n_rows=1000)
    opt = CostBasedOptimizer()
    indexes = {
        "idx_inv_id": {
            "name": "idx_inv_id",
            "table": "inventory",
            "columns": ["id"],
            "kind": "bplus",
            "index": object(),
        }
    }
    stmt = SelectStmt(
        table="inventory",
        columns=["id", "qty"],
        predicates=[Predicate(column="id", op="=", value=42)],
    )
    res = opt.optimize_select(stmt, tbl, indexes)

    assert isinstance(res.scan_plan, IndexScanNode)
    assert res.scan_plan.index_name == "idx_inv_id"
    assert res.scan_plan.scan_mode == "full_eq"
    assert len(res.candidates) == 2
    seq_cand = [c for c in res.candidates if isinstance(c, SeqScanNode)][0]
    assert res.scan_plan.estimated_cost < seq_cand.estimated_cost


def test_optimizer_prefers_seq_scan_for_unselective_predicate(tmp_path):
    tbl = _make_inventory_table(tmp_path, n_rows=500)
    opt = CostBasedOptimizer()
    indexes = {
        "idx_inv_cat": {
            "name": "idx_inv_cat",
            "table": "inventory",
            "columns": ["category"],
            "kind": "bplus",
            "index": object(),
        }
    }
    stmt = SelectStmt(
        table="inventory",
        columns=None,
        predicates=[Predicate(column="category", op="=", value="dairy")],
    )
    res = opt.optimize_select(stmt, tbl, indexes)

    # 50% selectivity means random heap fetches exceed sequential scan cost
    assert isinstance(res.scan_plan, SeqScanNode)


def test_optimizer_no_predicates_uses_seq_scan(tmp_path):
    tbl = _make_inventory_table(tmp_path, n_rows=100)
    opt = CostBasedOptimizer()
    stmt = SelectStmt(table="inventory", columns=["id"], predicates=[])
    res = opt.optimize_select(stmt, tbl, {})

    assert isinstance(res.scan_plan, SeqScanNode)
    assert isinstance(res.plan, ProjectNode)
    assert isinstance(res.plan.child, SeqScanNode)


def test_visualizer_renders_tree_and_comparison(tmp_path):
    tbl = _make_inventory_table(tmp_path, n_rows=500)
    opt = CostBasedOptimizer()
    indexes = {
        "idx_inv_id": {
            "name": "idx_inv_id",
            "table": "inventory",
            "columns": ["id"],
            "kind": "bplus",
            "index": object(),
        }
    }
    stmt = SelectStmt(
        table="inventory",
        columns=["id", "category"],
        predicates=[Predicate(column="id", op="=", value=10)],
    )
    res = opt.optimize_select(stmt, tbl, indexes)

    tree = format_plan(res.plan)
    assert "Projection" in tree
    assert "Filter" in tree
    assert "Index Scan" in tree
    assert "Estimated Cost:" in tree

    comp = format_plan_comparison(res.scan_plan, res.candidates)
    assert "[SELECTED]" in comp

"""Tests for join cost estimation and JoinNode optimization."""
from engine.query.optimizer import CostBasedOptimizer
from engine.query.plan import JoinNode
from engine.storage.buffer_pool import BufferPool
from engine.storage.disk_manager import DiskManager
from engine.storage.record import Column, ColumnType, Schema
from engine.table import Table


def _make_table(tmp_path, name, cols, rows):
    disk = DiskManager(str(tmp_path))
    bp = BufferPool(disk, num_frames=16)
    schema = Schema([Column(n, t) for n, t in cols])
    tbl = Table(name, schema, bp)
    for r in rows:
        tbl.insert(r)
    return tbl, bp, disk


def test_optimize_join_prefers_hash_for_larger_tables(tmp_path):
    left, l_bp, l_disk = _make_table(
        tmp_path / "l",
        "donors",
        [("donor_id", ColumnType.INT), ("region", ColumnType.VARCHAR)],
        [{"donor_id": i, "region": "Cairo"} for i in range(120)],
    )
    right, r_bp, r_disk = _make_table(
        tmp_path / "r",
        "donations",
        [("donation_id", ColumnType.INT), ("donor_id", ColumnType.INT)],
        [{"donation_id": i, "donor_id": i % 120} for i in range(120)],
    )
    try:
        opt = CostBasedOptimizer()
        node = opt.optimize_join(left, right, "donor_id", "donor_id")
        assert isinstance(node, JoinNode)
        assert node.algorithm == "hash"
        assert node.estimated_cost < opt.estimate_join_cost(
            opt.collect_stats(left), opt.collect_stats(right), "nested_loop"
        )
    finally:
        l_bp.flush_all(); l_disk.close()
        r_bp.flush_all(); r_disk.close()

"""Tests for workload statistics and index recommendations."""
import pytest
from engine.index.index_manager import IndexManager, WorkloadStats, WRITE_THRESHOLD, RANGE_THRESHOLD


def test_empty_workload_defaults_to_bplus():
    manager = IndexManager()
    assert manager.recommend("donations") == "bplus"


def test_write_heavy_workload_recommends_lsm():
    manager = IndexManager()
    for _ in range(7):
        manager.record("inventory", "write")
    for _ in range(3):
        manager.record("inventory", "read")
    assert manager.recommend("inventory") == "lsm"


def test_read_and_range_workload_recommends_bplus():
    manager = IndexManager()
    for _ in range(6):
        manager.record("donations", "range")
    for _ in range(4):
        manager.record("donations", "read")
    assert manager.recommend("donations") == "bplus"


def test_statistics_are_independent_per_table():
    manager = IndexManager()
    for _ in range(9):
        manager.record("inventory", "write")
    manager.record("donations", "read")
    assert manager.recommend("inventory") == "lsm"
    assert manager.recommend("donations") == "bplus"
    assert manager.stats["inventory"] == WorkloadStats(reads=0, writes=9, range_queries=0)


def test_invalid_operation_is_rejected():
    manager = IndexManager()
    with pytest.raises(ValueError, match="op must be"):
        manager.record("inventory", "delete")

"""Tests for P2 M3 join operators (nested-loop join & hash join)."""
from __future__ import annotations

import os
import tempfile
import unittest

from engine.query.executor import DatabaseEngine
from engine.query.joins import hash_join, join_tables, nested_loop_join
from engine.storage.record import Column, ColumnType, Schema


def _canon(rows: list[dict]) -> list[tuple]:
    """Convert row dicts to a deterministically sorted list of tuples for comparison."""
    return sorted(
        (tuple(sorted(r.items(), key=lambda kv: kv[0])) for r in rows),
        key=lambda items: tuple((k, "" if v is None else str(v)) for k, v in items),
    )


class TestJoins(unittest.TestCase):
    def setUp(self) -> None:
        self.warehouses = [
            {"warehouse_id": 1, "name": "Cairo Hub", "region_id": "cairo"},
            {"warehouse_id": 2, "name": "Alex Hub", "region_id": "alex"},
            {"warehouse_id": 3, "name": "Giza Hub", "region_id": "giza"},
            {"warehouse_id": None, "name": "Unknown", "region_id": None},
        ]
        self.shipments = [
            {"shipment_id": 10, "warehouse_id": 1, "qty": 50},
            {"shipment_id": 11, "warehouse_id": 1, "qty": 25},
            {"shipment_id": 12, "warehouse_id": 2, "qty": 40},
            {"shipment_id": 13, "warehouse_id": 99, "qty": 10},
            {"shipment_id": 14, "warehouse_id": None, "qty": 5},
        ]

    def test_inner_join_matches_reference(self) -> None:
        nlj = nested_loop_join(self.warehouses, self.shipments, "warehouse_id", join_type="inner")
        hj = hash_join(self.warehouses, self.shipments, "warehouse_id", join_type="inner")
        self.assertEqual(len(nlj), 3)
        self.assertEqual(_canon(nlj), _canon(hj))
        shipment_ids = sorted(r["shipment_id"] for r in hj)
        self.assertEqual(shipment_ids, [10, 11, 12])

    def test_left_join_preserves_unmatched_and_nulls(self) -> None:
        nlj = nested_loop_join(self.warehouses, self.shipments, "warehouse_id", join_type="left")
        hj = hash_join(self.warehouses, self.shipments, "warehouse_id", join_type="left")
        self.assertEqual(_canon(nlj), _canon(hj))
        self.assertEqual(len(hj), 5)  # 3 matched + Giza + NULL warehouse
        unmatched = [r["name"] for r in hj if r["shipment_id"] is None]
        self.assertEqual(sorted(unmatched), ["Giza Hub", "Unknown"])

    def test_right_join_preserves_unmatched_right(self) -> None:
        nlj = nested_loop_join(self.warehouses, self.shipments, "warehouse_id", join_type="right")
        hj = hash_join(self.warehouses, self.shipments, "warehouse_id", join_type="right")
        self.assertEqual(_canon(nlj), _canon(hj))
        self.assertEqual(len(hj), 5)  # 3 matched + shipment 13 + shipment 14
        unmatched = [r["shipment_id"] for r in hj if r["name"] is None]
        self.assertEqual(sorted(unmatched), [13, 14])

    def test_full_join(self) -> None:
        nlj = nested_loop_join(self.warehouses, self.shipments, "warehouse_id", join_type="full")
        hj = hash_join(self.warehouses, self.shipments, "warehouse_id", join_type="full")
        self.assertEqual(_canon(nlj), _canon(hj))
        self.assertEqual(len(hj), 7)

    def test_different_column_names_and_composite_keys(self) -> None:
        left = [
            {"region": "cairo", "item": "rice", "stock": 100},
            {"region": "alex", "item": "oil", "stock": 40},
        ]
        right = [
            {"reg": "cairo", "itm": "rice", "demand": 70},
            {"reg": "cairo", "itm": "rice", "demand": 20},
            {"reg": "giza", "itm": "rice", "demand": 15},
        ]
        nlj = nested_loop_join(left, right, ["region", "item"], ["reg", "itm"], join_type="inner")
        hj = hash_join(left, right, ["region", "item"], ["reg", "itm"], join_type="inner")
        self.assertEqual(_canon(nlj), _canon(hj))
        self.assertEqual(len(hj), 2)

    def test_database_engine_execute_join(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with DatabaseEngine(data_dir=tmp) as db:
                w_schema = Schema([
                    Column("warehouse_id", ColumnType.INT),
                    Column("region_id", ColumnType.VARCHAR),
                ])
                s_schema = Schema([
                    Column("shipment_id", ColumnType.INT),
                    Column("warehouse_id", ColumnType.INT),
                    Column("qty", ColumnType.INT),
                ])
                db.create_table("warehouses", w_schema)
                db.create_table("shipments", s_schema)
                db.insert_record("warehouses", {"warehouse_id": 1, "region_id": "cairo"})
                db.insert_record("warehouses", {"warehouse_id": 2, "region_id": "alex"})
                db.insert_record("shipments", {"shipment_id": 101, "warehouse_id": 1, "qty": 30})
                db.insert_record("shipments", {"shipment_id": 102, "warehouse_id": 1, "qty": 15})
                db.insert_record("shipments", {"shipment_id": 103, "warehouse_id": 9, "qty": 7})

                res_hash = db.execute_join("warehouses", "shipments", "warehouse_id", algorithm="hash")
                res_nlj = db.execute_join("warehouses", "shipments", "warehouse_id", algorithm="nested_loop")
                self.assertEqual(res_hash.rows_affected, 2)
                self.assertEqual(_canon(res_hash.rows), _canon(res_nlj.rows))
                self.assertIn("Join(algo=hash", res_hash.plan)

                direct = join_tables(db.tables["warehouses"], db.tables["shipments"], "warehouse_id", join_type="left")
                self.assertEqual(len(direct), 3)

    def test_invalid_inputs_raise(self) -> None:
        with self.assertRaises(ValueError):
            hash_join(self.warehouses, self.shipments, "warehouse_id", join_type="cross")
        with self.assertRaises(ValueError):
            nested_loop_join(self.warehouses, self.shipments, ["a", "b"], ["c"])
        with self.assertRaises(ValueError):
            join_tables(self.warehouses, self.shipments, "warehouse_id", algorithm="merge")


if __name__ == "__main__":
    unittest.main()

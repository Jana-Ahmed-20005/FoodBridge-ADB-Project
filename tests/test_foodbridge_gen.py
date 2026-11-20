"""Tests for FoodBridge synthetic data generator (M1/M2)."""
import os
from collections import defaultdict

from data_gen.foodbridge_gen import build_schemas, generate_dataset, write_csvs


def test_deterministic_generation():
    d1 = generate_dataset(regions=5, warehouses=5, donors=20, charities=15, donations=500, readings=2000, seed=123)
    d2 = generate_dataset(regions=5, warehouses=5, donors=20, charities=15, donations=500, readings=2000, seed=123)
    assert d1 == d2


def test_all_13_tables_and_schemas():
    schemas = build_schemas()
    data = generate_dataset(regions=5, warehouses=5, donors=20, charities=15, donations=400, readings=1500, seed=42)
    assert set(data.keys()) == set(schemas.keys())
    assert len(data) == 13
    for tbl, rows in data.items():
        assert len(rows) > 0, f"{tbl} should not be empty"
        expected_cols = set(schemas[tbl].column_names())
        assert set(rows[0].keys()) == expected_cols


def test_mass_balance_and_foreign_keys():
    data = generate_dataset(regions=6, warehouses=6, donors=30, charities=20, donations=1000, readings=5000, seed=7)

    donors = {r["donor_id"] for r in data["donors"]}
    cats = {r["category_id"] for r in data["food_categories"]}
    whs = {r["warehouse_id"] for r in data["warehouses"]}
    charities = {r["charity_id"] for r in data["charities"]}
    inv_map = {r["inventory_id"]: r for r in data["inventory"]}

    for d in data["donations"]:
        assert d["donor_id"] in donors
        assert d["category_id"] in cats

    for t in data["transfers"]:
        src = inv_map[t["from_inventory_id"]]
        dst = inv_map[t["to_inventory_id"]]
        assert src["donation_id"] == t["donation_id"]
        assert dst["donation_id"] == t["donation_id"]
        assert src["warehouse_id"] != dst["warehouse_id"]

    for r in data["temperature_readings"]:
        assert r["inventory_id"] in inv_map

    avail_by_don = defaultdict(float)
    for inv in data["inventory"]:
        assert inv["warehouse_id"] in whs
        assert inv["safety_status"] in {"SAFE", "QUARANTINED", "EXPIRED", "DISCARDED"}
        assert inv["available_kg"] >= 0.0
        avail_by_don[inv["donation_id"]] += inv["available_kg"]

    alloc_by_don = defaultdict(float)
    for a in data["allocations"]:
        assert a["charity_id"] in charities
        inv = inv_map[a["inventory_id"]]
        if a["status"] != "cancelled":
            alloc_by_don[inv["donation_id"]] += a["quantity_kg"]

    discarded_by_don = defaultdict(float)
    inv_ids_with_events = set()
    for ev in data["inventory_events"]:
        inv = inv_map[ev["inventory_id"]]
        inv_ids_with_events.add(ev["inventory_id"])
        if ev["event_type"] == "discard" and ev["quantity_kg"] > 0:
            discarded_by_don[inv["donation_id"]] += ev["quantity_kg"]

    assert inv_ids_with_events == set(inv_map.keys())

    for d in data["donations"]:
        did = d["donation_id"]
        total = avail_by_don[did] + alloc_by_don[did] + discarded_by_don[did]
        assert abs(total - d["original_kg"]) < 1e-2, f"Mass mismatch on donation {did}: {total} != {d['original_kg']}"


def test_write_csvs(tmp_path):
    data = generate_dataset(regions=3, warehouses=3, donors=10, charities=5, donations=50, readings=200, seed=1)
    out = str(tmp_path / "csv_out")
    write_csvs(data, out)
    for name in data:
        assert os.path.exists(os.path.join(out, f"{name}.csv"))

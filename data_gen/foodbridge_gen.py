"""Synthetic FoodBridge data generator (fixed seed).  Owner: P4

Schema (13 tables):
  regions, warehouses, donors, charities, food_categories,
  donations          (immutable: original_kg only)
  inventory          (current available_kg per donation per warehouse; single source of truth)
  allocations, transfers, shipments, charity_needs,
  temperature_readings (write-heavy), inventory_events (write-heavy, append-only)

Consistency rules respected:
- sum(inventory.available_kg for a donation) + active_allocated + discarded == donations.original_kg
- every inventory change has a matching inventory_events row
- every transfer moves kg between two inventory rows of the same donation
- temperature_readings.inventory_id references a valid inventory row; breaches quarantine batches

Usage:
  python -m data_gen.foodbridge_gen --regions 10 --warehouses 10 --donors 200 --charities 100 \
      --donations 100000 --readings 1000000 --seed 42 --out data/
"""
from __future__ import annotations

import argparse
import csv
import os
import random
from datetime import datetime, timedelta

from engine.storage.record import Column, ColumnType, Schema

REGIONS = [
    "Cairo", "Giza", "Alexandria", "Qalyubia", "Sharqia",
    "Gharbia", "Dakahlia", "Suez", "Ismailia", "Port Said",
]

# (name, perishable, max_temp_c, typical shelf life in hours)
FOOD_CATEGORIES = [
    ("Rice", False, 30.0, 24 * 180),
    ("Pasta", False, 30.0, 24 * 180),
    ("Bread", True, 30.0, 24 * 2),
    ("Dairy", True, 4.0, 24 * 5),
    ("Meat", True, 4.0, 24 * 2),
    ("Poultry", True, 4.0, 24 * 2),
    ("Fish", True, 2.0, 24 * 1),
    ("Vegetables", True, 10.0, 24 * 5),
    ("Fruits", True, 10.0, 24 * 5),
    ("Cooked meals", True, 5.0, 12),
    ("Canned goods", False, 30.0, 24 * 365),
    ("Legumes", False, 30.0, 24 * 180),
    ("Oil", False, 30.0, 24 * 365),
    ("Sugar", False, 30.0, 24 * 365),
    ("Baked goods", True, 25.0, 24 * 3),
    ("Frozen food", True, -18.0, 24 * 90),
]

DONOR_TYPES = ["restaurant", "supermarket", "hotel", "bakery"]
WAREHOUSE_KINDS = ["central", "distribution"]
ALLOCATION_STATUS = ["reserved", "picked_up", "delivered", "cancelled"]
SHIPMENT_TYPES = ["pickup", "delivery"]
EVENT_TYPES = ["in", "out", "transfer", "discard"]

BASE_TIME = datetime(2026, 11, 1, 8, 0, 0)
NOW_TIME = datetime(2026, 11, 20, 16, 0, 0)


def _fmt_ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")


def build_schemas() -> dict[str, Schema]:
    """Return engine Schema definitions for all 13 FoodBridge tables."""
    return {
        "regions": Schema([
            Column("region_id", ColumnType.INT, False),
            Column("name", ColumnType.VARCHAR, False),
        ]),
        "warehouses": Schema([
            Column("warehouse_id", ColumnType.INT, False),
            Column("region_id", ColumnType.INT, False),
            Column("name", ColumnType.VARCHAR, False),
            Column("capacity_kg", ColumnType.FLOAT, True),
            Column("cold_storage", ColumnType.BOOL, True),
        ]),
        "donors": Schema([
            Column("donor_id", ColumnType.INT, False),
            Column("region_id", ColumnType.INT, False),
            Column("name", ColumnType.VARCHAR, False),
            Column("donor_type", ColumnType.VARCHAR, True),
        ]),
        "charities": Schema([
            Column("charity_id", ColumnType.INT, False),
            Column("region_id", ColumnType.INT, False),
            Column("name", ColumnType.VARCHAR, False),
            Column("capacity_kg", ColumnType.FLOAT, True),
        ]),
        "food_categories": Schema([
            Column("category_id", ColumnType.INT, False),
            Column("name", ColumnType.VARCHAR, False),
            Column("perishable", ColumnType.BOOL, True),
            Column("max_temp_c", ColumnType.FLOAT, True),
            Column("shelf_life_hours", ColumnType.INT, True),
        ]),
        "donations": Schema([
            Column("donation_id", ColumnType.INT, False),
            Column("donor_id", ColumnType.INT, False),
            Column("category_id", ColumnType.INT, False),
            Column("original_kg", ColumnType.FLOAT, False),
            Column("donated_at", ColumnType.VARCHAR, True),
            Column("expires_at", ColumnType.VARCHAR, True),
        ]),
        "inventory": Schema([
            Column("inventory_id", ColumnType.INT, False),
            Column("donation_id", ColumnType.INT, False),
            Column("warehouse_id", ColumnType.INT, False),
            Column("available_kg", ColumnType.FLOAT, False),
            Column("safety_status", ColumnType.VARCHAR, False),
        ]),
        "allocations": Schema([
            Column("allocation_id", ColumnType.INT, False),
            Column("charity_id", ColumnType.INT, False),
            Column("inventory_id", ColumnType.INT, False),
            Column("quantity_kg", ColumnType.FLOAT, False),
            Column("status", ColumnType.VARCHAR, False),
            Column("created_at", ColumnType.VARCHAR, True),
        ]),
        "transfers": Schema([
            Column("transfer_id", ColumnType.INT, False),
            Column("donation_id", ColumnType.INT, False),
            Column("from_inventory_id", ColumnType.INT, False),
            Column("to_inventory_id", ColumnType.INT, False),
            Column("quantity_kg", ColumnType.FLOAT, False),
            Column("status", ColumnType.VARCHAR, False),
            Column("created_at", ColumnType.VARCHAR, True),
        ]),
        "shipments": Schema([
            Column("shipment_id", ColumnType.INT, False),
            Column("allocation_id", ColumnType.INT, False),
            Column("shipment_type", ColumnType.VARCHAR, False),
            Column("status", ColumnType.VARCHAR, False),
            Column("created_at", ColumnType.VARCHAR, True),
            Column("receipt_object_id", ColumnType.VARCHAR, True),
        ]),
        "charity_needs": Schema([
            Column("need_id", ColumnType.INT, False),
            Column("charity_id", ColumnType.INT, False),
            Column("category_id", ColumnType.INT, False),
            Column("quantity_kg", ColumnType.FLOAT, False),
            Column("week_start", ColumnType.VARCHAR, True),
        ]),
        "temperature_readings": Schema([
            Column("reading_id", ColumnType.INT, False),
            Column("inventory_id", ColumnType.INT, False),
            Column("sensor_id", ColumnType.VARCHAR, True),
            Column("ts", ColumnType.VARCHAR, False),
            Column("temp_c", ColumnType.FLOAT, False),
        ]),
        "inventory_events": Schema([
            Column("event_id", ColumnType.INT, False),
            Column("inventory_id", ColumnType.INT, False),
            Column("event_type", ColumnType.VARCHAR, False),
            Column("quantity_kg", ColumnType.FLOAT, False),
            Column("safety_status", ColumnType.VARCHAR, True),
            Column("ts", ColumnType.VARCHAR, False),
        ]),
    }


def gen_regions(rng: random.Random, n: int) -> list[dict]:
    rows = []
    for i in range(1, n + 1):
        name = REGIONS[i - 1] if i <= len(REGIONS) else f"Region-{i}"
        rows.append({"region_id": i, "name": name})
    return rows


def gen_food_categories() -> list[dict]:
    rows = []
    for i, (name, perishable, max_temp, shelf_hours) in enumerate(FOOD_CATEGORIES, start=1):
        rows.append({
            "category_id": i,
            "name": name,
            "perishable": bool(perishable),
            "max_temp_c": float(max_temp),
            "shelf_life_hours": int(shelf_hours),
        })
    return rows


def gen_warehouses(rng: random.Random, n: int, regions: list[dict]) -> list[dict]:
    if n < 1:
        raise ValueError("n warehouses must be >= 1")
    rows = []
    central_count = min(2, n)
    for i in range(1, n + 1):
        region = regions[(i - 1) % len(regions)]
        is_central = i <= central_count
        kind = "central" if is_central else "distribution"
        cap = round(rng.uniform(40_000.0, 80_000.0) if is_central else rng.uniform(8_000.0, 25_000.0), 2)
        cold = True if is_central else (rng.random() < 0.7)
        rows.append({
            "warehouse_id": i,
            "region_id": region["region_id"],
            "name": f"WH-{region['name'][:3].upper()}-{kind[:4].upper()}-{i:02d}",
            "capacity_kg": cap,
            "cold_storage": cold,
        })
    return rows


def gen_donors(rng: random.Random, n: int, regions: list[dict]) -> list[dict]:
    rows = []
    for i in range(1, n + 1):
        region = rng.choice(regions)
        dtype = rng.choice(DONOR_TYPES)
        rows.append({
            "donor_id": i,
            "region_id": region["region_id"],
            "name": f"Donor-{i:04d}-{dtype}",
            "donor_type": dtype,
        })
    return rows


def gen_charities(rng: random.Random, n: int, regions: list[dict]) -> list[dict]:
    rows = []
    for i in range(1, n + 1):
        region = rng.choice(regions)
        rows.append({
            "charity_id": i,
            "region_id": region["region_id"],
            "name": f"Charity-{i:04d}-{region['name']}",
            "capacity_kg": round(rng.uniform(500.0, 5_000.0), 2),
        })
    return rows


def gen_charity_needs(rng: random.Random, charities: list[dict], categories: list[dict] | None = None) -> list[dict]:
    cats = categories if categories is not None else gen_food_categories()
    rows = []
    need_id = 1
    week_starts = ["2026-11-02", "2026-11-09", "2026-11-16"]
    for charity in charities:
        wk = rng.choice(week_starts)
        for cat in cats:
            rows.append({
                "need_id": need_id,
                "charity_id": charity["charity_id"],
                "category_id": cat["category_id"],
                "quantity_kg": round(rng.uniform(25.0, 400.0), 2),
                "week_start": wk,
            })
            need_id += 1
    return rows


def gen_donations(
    rng: random.Random,
    n: int,
    donors: list[dict],
    categories: list[dict] | None = None,
) -> list[dict]:
    cats = categories if categories is not None else gen_food_categories()
    rows = []
    span_minutes = int((NOW_TIME - BASE_TIME).total_seconds() // 60)
    for i in range(1, n + 1):
        donor = rng.choice(donors)
        cat = rng.choice(cats)
        donated_dt = BASE_TIME + timedelta(minutes=rng.randint(0, span_minutes))
        expires_dt = donated_dt + timedelta(hours=cat["shelf_life_hours"])
        original_kg = round(rng.uniform(20.0, 500.0), 2)
        rows.append({
            "donation_id": i,
            "donor_id": donor["donor_id"],
            "category_id": cat["category_id"],
            "original_kg": original_kg,
            "donated_at": _fmt_ts(donated_dt),
            "expires_at": _fmt_ts(expires_dt),
        })
    return rows


def gen_inventory_and_events(
    rng: random.Random,
    donations: list[dict],
    warehouses: list[dict],
    categories: list[dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Create initial inventory lots (one per donation) and matching 'in' events.

    Marks expired batches as EXPIRED (still accounted in available_kg until discarded).
    """
    cats_by_id = {c["category_id"]: c for c in (categories or gen_food_categories())}
    cold_whs = [w for w in warehouses if w["cold_storage"]] or warehouses
    inventory: list[dict] = []
    events: list[dict] = []

    inv_id = 1
    ev_id = 1
    for d in donations:
        cat = cats_by_id[d["category_id"]]
        needs_cold = cat["max_temp_c"] <= 10.0
        wh = rng.choice(cold_whs if needs_cold else warehouses)

        expires_dt = _parse_ts(d["expires_at"])
        status = "EXPIRED" if expires_dt < NOW_TIME else "SAFE"

        inv_row = {
            "inventory_id": inv_id,
            "donation_id": d["donation_id"],
            "warehouse_id": wh["warehouse_id"],
            "available_kg": d["original_kg"],
            "safety_status": status,
        }
        inventory.append(inv_row)

        events.append({
            "event_id": ev_id,
            "inventory_id": inv_id,
            "event_type": "in",
            "quantity_kg": d["original_kg"],
            "safety_status": status,
            "ts": d["donated_at"],
        })
        inv_id += 1
        ev_id += 1

    return inventory, events


def gen_transfers(
    rng: random.Random,
    inventory: list[dict],
    warehouses: list[dict],
    donations: list[dict] | None = None,
    events: list[dict] | None = None,
    transfer_rate: float = 0.15,
) -> list[dict]:
    """Transfer stock between two inventory rows of the SAME donation."""
    if len(warehouses) < 2:
        return []
    don_map = {d["donation_id"]: d for d in donations} if donations else {}
    wh_ids = [w["warehouse_id"] for w in warehouses]
    transfers: list[dict] = []
    next_inv_id = max((r["inventory_id"] for r in inventory), default=0) + 1
    next_ev_id = max((e["event_id"] for e in events), default=0) + 1
    transfer_id = 1

    initial_count = len(inventory)
    for idx in range(initial_count):
        src = inventory[idx]
        if src["safety_status"] != "SAFE" or src["available_kg"] < 10.0:
            continue
        if rng.random() >= transfer_rate:
            continue

        other_whs = [wid for wid in wh_ids if wid != src["warehouse_id"]]
        if not other_whs:
            continue
        dest_wh = rng.choice(other_whs)
        qty = round(src["available_kg"] * rng.uniform(0.2, 0.5), 2)
        if qty <= 0.0 or qty > src["available_kg"]:
            continue

        don = don_map.get(src["donation_id"])
        base_dt = _parse_ts(don["donated_at"]) if don else BASE_TIME
        ts = _fmt_ts(min(NOW_TIME, base_dt + timedelta(hours=rng.randint(1, 12))))

        src["available_kg"] = round(src["available_kg"] - qty, 2)
        dst = {
            "inventory_id": next_inv_id,
            "donation_id": src["donation_id"],
            "warehouse_id": dest_wh,
            "available_kg": qty,
            "safety_status": "SAFE",
        }
        inventory.append(dst)

        transfers.append({
            "transfer_id": transfer_id,
            "donation_id": src["donation_id"],
            "from_inventory_id": src["inventory_id"],
            "to_inventory_id": dst["inventory_id"],
            "quantity_kg": qty,
            "status": "completed",
            "created_at": ts,
        })

        if events is not None:
            events.append({
                "event_id": next_ev_id,
                "inventory_id": src["inventory_id"],
                "event_type": "transfer",
                "quantity_kg": -qty,
                "safety_status": src["safety_status"],
                "ts": ts,
            })
            next_ev_id += 1
            events.append({
                "event_id": next_ev_id,
                "inventory_id": dst["inventory_id"],
                "event_type": "transfer",
                "quantity_kg": qty,
                "safety_status": dst["safety_status"],
                "ts": ts,
            })
            next_ev_id += 1

        next_inv_id += 1
        transfer_id += 1

    return transfers


def gen_allocations(
    rng: random.Random,
    inventory: list[dict],
    charities: list[dict],
    donations: list[dict] | None = None,
    events: list[dict] | None = None,
    alloc_rate: float = 0.45,
) -> list[dict]:
    """Allocate SAFE inventory to charities and log matching inventory_events."""
    if not charities:
        return []
    don_map = {d["donation_id"]: d for d in donations} if donations else {}
    allocations: list[dict] = []
    next_ev_id = max((e["event_id"] for e in events), default=0) + 1
    alloc_id = 1

    for inv in inventory:
        if inv["safety_status"] != "SAFE" or inv["available_kg"] < 5.0:
            continue
        if rng.random() >= alloc_rate:
            continue

        charity = rng.choice(charities)
        qty = round(inv["available_kg"] * rng.uniform(0.25, 0.85), 2)
        if qty <= 0.0 or qty > inv["available_kg"]:
            continue

        status = rng.choices(ALLOCATION_STATUS, weights=[0.25, 0.25, 0.40, 0.10], k=1)[0]
        don = don_map.get(inv["donation_id"])
        base_dt = _parse_ts(don["donated_at"]) if don else BASE_TIME
        ts = _fmt_ts(min(NOW_TIME, base_dt + timedelta(hours=rng.randint(2, 24))))

        # Cancelled allocations do not consume inventory; active ones decrement available_kg.
        if status != "cancelled":
            inv["available_kg"] = round(inv["available_kg"] - qty, 2)
            if events is not None:
                events.append({
                    "event_id": next_ev_id,
                    "inventory_id": inv["inventory_id"],
                    "event_type": "out",
                    "quantity_kg": qty,
                    "safety_status": inv["safety_status"],
                    "ts": ts,
                })
                next_ev_id += 1

        allocations.append({
            "allocation_id": alloc_id,
            "charity_id": charity["charity_id"],
            "inventory_id": inv["inventory_id"],
            "quantity_kg": qty,
            "status": status,
            "created_at": ts,
        })
        alloc_id += 1

    return allocations


def gen_shipments(
    rng: random.Random,
    allocations: list[dict],
    donations: list[dict] | None = None,
) -> list[dict]:
    shipments: list[dict] = []
    ship_id = 1
    for alloc in allocations:
        if alloc["status"] == "cancelled":
            continue
        base_dt = _parse_ts(alloc["created_at"])
        shipments.append({
            "shipment_id": ship_id,
            "allocation_id": alloc["allocation_id"],
            "shipment_type": "pickup",
            "status": "completed",
            "created_at": _fmt_ts(base_dt + timedelta(minutes=30)),
            "receipt_object_id": f"obj_pickup_{ship_id:06d}",
        })
        ship_id += 1

        if alloc["status"] == "delivered":
            shipments.append({
                "shipment_id": ship_id,
                "allocation_id": alloc["allocation_id"],
                "shipment_type": "delivery",
                "status": "completed",
                "created_at": _fmt_ts(base_dt + timedelta(hours=2)),
                "receipt_object_id": f"obj_delivery_{ship_id:06d}",
            })
            ship_id += 1

    return shipments


def gen_temperature_readings(
    rng: random.Random,
    n: int,
    warehouses: list[dict],
    inventory: list[dict] | None = None,
    donations: list[dict] | None = None,
    categories: list[dict] | None = None,
    events: list[dict] | None = None,
    breach_rate: float = 0.015,
) -> list[dict]:
    """Generate cold-chain sensor readings tied to inventory_id.

    When a perishable batch breaches max_temp_c, transition its safety_status to
    QUARANTINED and append an inventory_events record (without deleting the row).
    """
    if not inventory or n <= 0:
        return []

    cats_by_id = {c["category_id"]: c for c in (categories or gen_food_categories())}
    don_map = {d["donation_id"]: d for d in donations} if donations else {}
    next_ev_id = max((e["event_id"] for e in events), default=0) + 1

    readings: list[dict] = []
    inv_count = len(inventory)
    span_minutes = int((NOW_TIME - BASE_TIME).total_seconds() // 60)

    for i in range(1, n + 1):
        inv = inventory[rng.randrange(inv_count)]
        don = don_map.get(inv["donation_id"])
        cat = cats_by_id.get(don["category_id"]) if don else None
        max_temp = cat["max_temp_c"] if cat else 10.0
        perishable = cat["perishable"] if cat else True

        is_breach = perishable and (rng.random() < breach_rate)
        if is_breach:
            temp_c = round(max_temp + rng.uniform(2.0, 8.0), 2)
        else:
            temp_c = round(max_temp - rng.uniform(1.0, 6.0), 2)

        ts = _fmt_ts(BASE_TIME + timedelta(minutes=rng.randint(0, span_minutes)))
        sensor_id = f"SENS-WH{inv['warehouse_id']:02d}-{(inv['inventory_id'] % 20) + 1:02d}"

        readings.append({
            "reading_id": i,
            "inventory_id": inv["inventory_id"],
            "sensor_id": sensor_id,
            "ts": ts,
            "temp_c": temp_c,
        })

        if is_breach and inv["safety_status"] == "SAFE":
            inv["safety_status"] = "QUARANTINED"
            if events is not None:
                events.append({
                    "event_id": next_ev_id,
                    "inventory_id": inv["inventory_id"],
                    "event_type": "discard",
                    "quantity_kg": 0.0,
                    "safety_status": "QUARANTINED",
                    "ts": ts,
                })
                next_ev_id += 1

    return readings


def _apply_discards(
    rng: random.Random,
    inventory: list[dict],
    events: list[dict],
    discard_rate: float = 0.25,
) -> None:
    """Discard a subset of EXPIRED/QUARANTINED lots so discarded kg is explicitly tracked."""
    next_ev_id = max((e["event_id"] for e in events), default=0) + 1
    for inv in inventory:
        if inv["safety_status"] in ("EXPIRED", "QUARANTINED") and inv["available_kg"] > 0.0:
            if rng.random() < discard_rate:
                qty = inv["available_kg"]
                inv["available_kg"] = 0.0
                inv["safety_status"] = "DISCARDED"
                events.append({
                    "event_id": next_ev_id,
                    "inventory_id": inv["inventory_id"],
                    "event_type": "discard",
                    "quantity_kg": qty,
                    "safety_status": "DISCARDED",
                    "ts": _fmt_ts(NOW_TIME),
                })
                next_ev_id += 1


def generate_dataset(
    regions: int = 10,
    warehouses: int = 10,
    donors: int = 200,
    charities: int = 100,
    donations: int = 100_000,
    readings: int = 1_000_000,
    seed: int = 42,
) -> dict[str, list[dict]]:
    """Generate all 13 tables in memory with full referential and accounting integrity."""
    rng = random.Random(seed)

    reg_rows = gen_regions(rng, regions)
    cat_rows = gen_food_categories()
    wh_rows = gen_warehouses(rng, warehouses, reg_rows)
    donor_rows = gen_donors(rng, donors, reg_rows)
    charity_rows = gen_charities(rng, charities, reg_rows)
    need_rows = gen_charity_needs(rng, charity_rows, cat_rows)
    donation_rows = gen_donations(rng, donations, donor_rows, cat_rows)

    inv_rows, event_rows = gen_inventory_and_events(rng, donation_rows, wh_rows, cat_rows)
    transfer_rows = gen_transfers(rng, inv_rows, wh_rows, donation_rows, event_rows)
    alloc_rows = gen_allocations(rng, inv_rows, charity_rows, donation_rows, event_rows)
    shipment_rows = gen_shipments(rng, alloc_rows, donation_rows)
    reading_rows = gen_temperature_readings(
        rng, readings, wh_rows, inv_rows, donation_rows, cat_rows, event_rows
    )
    _apply_discards(rng, inv_rows, event_rows)

    return {
        "regions": reg_rows,
        "warehouses": wh_rows,
        "donors": donor_rows,
        "charities": charity_rows,
        "food_categories": cat_rows,
        "donations": donation_rows,
        "inventory": inv_rows,
        "allocations": alloc_rows,
        "transfers": transfer_rows,
        "shipments": shipment_rows,
        "charity_needs": need_rows,
        "temperature_readings": reading_rows,
        "inventory_events": event_rows,
    }


def write_csvs(tables: dict[str, list[dict]], out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    schemas = build_schemas()
    for name, rows in tables.items():
        path = os.path.join(out_dir, f"{name}.csv")
        fieldnames = schemas[name].column_names()
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)


def generate(args) -> dict[str, list[dict]]:
    tables = generate_dataset(
        regions=args.regions,
        warehouses=args.warehouses,
        donors=args.donors,
        charities=args.charities,
        donations=args.donations,
        readings=args.readings,
        seed=args.seed,
    )
    if getattr(args, "out", None):
        write_csvs(tables, args.out)
    return tables


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--regions", type=int, default=10)
    ap.add_argument("--warehouses", type=int, default=10)
    ap.add_argument("--donors", type=int, default=200)
    ap.add_argument("--charities", type=int, default=100)
    ap.add_argument("--donations", type=int, default=100_000)
    ap.add_argument("--readings", type=int, default=1_000_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data/")
    generate(ap.parse_args())

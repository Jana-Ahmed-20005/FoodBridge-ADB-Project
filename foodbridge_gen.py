"""Synthetic FoodBridge data generator (fixed seed).  Owner: P4

Schema (13 tables):
  regions, warehouses, donors, charities, food_categories,
  donations          (immutable: original_kg only)
  inventory          (current available_kg per donation per warehouse; single source of truth)
  allocations, transfers, shipments, charity_needs,
  temperature_readings (write-heavy), inventory_events (write-heavy, append-only)

Consistency rules the generator must respect:
  - sum(inventory.available_kg for a donation) + allocated + discarded == donations.original_kg
  - every inventory change has a matching inventory_events row
  - every transfer moves kg between two inventory rows of the same donation

Usage:
  python -m data_gen.foodbridge_gen --regions 10 --warehouses 10 --donors 200 --charities 100 \
      --donations 100000 --readings 1000000 --seed 42 --out data/
"""
import argparse
import random

REGIONS = ["Cairo", "Giza", "Alexandria", "Qalyubia", "Sharqia",
           "Gharbia", "Dakahlia", "Suez", "Ismailia", "Port Said"]

# (name, perishable, max_temp_c, typical shelf life in hours)
FOOD_CATEGORIES = [
    ("Rice", False, 30, 24 * 180), ("Pasta", False, 30, 24 * 180),
    ("Bread", True, 30, 24 * 2), ("Dairy", True, 4, 24 * 5),
    ("Meat", True, 4, 24 * 2), ("Poultry", True, 4, 24 * 2),
    ("Fish", True, 2, 24 * 1), ("Vegetables", True, 10, 24 * 5),
    ("Fruits", True, 10, 24 * 5), ("Cooked meals", True, 5, 12),
    ("Canned goods", False, 30, 24 * 365), ("Legumes", False, 30, 24 * 180),
    ("Oil", False, 30, 24 * 365), ("Sugar", False, 30, 24 * 365),
    ("Baked goods", True, 25, 24 * 3), ("Frozen food", True, -18, 24 * 90),
]
DONOR_TYPES = ["restaurant", "supermarket", "hotel", "bakery"]
WAREHOUSE_KINDS = ["central", "distribution"]
ALLOCATION_STATUS = ["reserved", "picked_up", "delivered", "cancelled"]
SHIPMENT_TYPES = ["pickup", "delivery"]
EVENT_TYPES = ["in", "out", "transfer", "discard"]


def gen_regions(rng, n): raise NotImplementedError
def gen_warehouses(rng, n, regions): raise NotImplementedError          # 2 central, rest distribution
def gen_donors(rng, n, regions): raise NotImplementedError
def gen_charities(rng, n, regions): raise NotImplementedError
def gen_charity_needs(rng, charities): raise NotImplementedError        # one row per charity x category
def gen_donations(rng, n, donors): raise NotImplementedError            # expires_at from shelf life
def gen_inventory_and_events(rng, donations, warehouses): raise NotImplementedError
def gen_allocations(rng, inventory, charities): raise NotImplementedError
def gen_transfers(rng, inventory, warehouses): raise NotImplementedError
def gen_shipments(rng, allocations, donations): raise NotImplementedError
def gen_temperature_readings(rng, n, warehouses): raise NotImplementedError


def generate(args) -> None:
    rng = random.Random(args.seed)
    raise NotImplementedError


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

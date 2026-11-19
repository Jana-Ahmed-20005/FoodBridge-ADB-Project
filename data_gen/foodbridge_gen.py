"""Synthetic FoodBridge data generator (fixed seed).  Owner: P4

Tables: donors, warehouses, charities, food_categories, donations,
        temperature_readings (write-heavy), inventory_events (write-heavy)
Usage:
  python -m data_gen.foodbridge_gen --donors 200 --charities 100 --donations 100000 \
      --readings 1000000 --seed 42 --out data/
"""
import argparse
import random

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
GOVERNORATES = ["Cairo", "Giza", "Alexandria", "Qalyubia", "Sharqia",
                "Gharbia", "Dakahlia", "Suez", "Ismailia", "Port Said"]


def generate(donors: int, charities: int, donations: int, readings: int,
             seed: int, out_dir: str) -> None:
    rng = random.Random(seed)
    raise NotImplementedError


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--donors", type=int, default=200)
    ap.add_argument("--charities", type=int, default=100)
    ap.add_argument("--donations", type=int, default=100_000)
    ap.add_argument("--readings", type=int, default=1_000_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data/")
    a = ap.parse_args()
    generate(a.donors, a.charities, a.donations, a.readings, a.seed, a.out)

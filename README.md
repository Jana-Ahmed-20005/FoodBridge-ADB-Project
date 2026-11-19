# FoodBridge DB

A custom database management system built for **CSAI 302 Advanced Database Systems (Fall 2026)**.
The application domain, **FoodBridge**, redistributes surplus food from restaurants and supermarkets, through central warehouses and distribution centers, to charities and community kitchens. It supplies the data and demo scenarios; the graded work is the DBMS itself.

> Status: Milestones 1–2 in progress. See [`docs/implementation_plan_m1_m2.md`](docs/implementation_plan_m1_m2.md).

## Prerequisites
- Python 3.11+
- `pip install -r requirements.txt`

## Setup
```bash
git clone <repo-url>
cd foodbridge-db
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then set FOODBRIDGE_KEY locally (never commit it)
```

## Generate data
```bash
python -m data_gen.foodbridge_gen --donors 200 --charities 100 --donations 100000 --readings 1000000 --seed 42 --out data/
```

## Run tests
```bash
pytest -q
```

## Run benchmarks
```bash
python -m benchmarks.bench_m1
python -m benchmarks.bench_m2
```
Raw results go to `benchmarks/results/`, charts to `benchmarks/plots/`.

## CLI
```bash
python cli.py --data-dir data/ --buffer-frames 64 --policy lru
```

## Repository layout
See [`docs/architecture.md`](docs/architecture.md).

## Team
| Role | Member |
|---|---|
| P1 — Storage Core | TBD |
| P2 — Memory & Caching | TBD |
| P3 — Layouts & Objects | TBD |
| P4 — Data, Query, Evidence | TBD |

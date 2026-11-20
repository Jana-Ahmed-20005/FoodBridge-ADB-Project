<div align="center">

# ðŸž FoodBridge DB

**A distributed database engine, built from scratch, for redistributing surplus food**

CSAI 302 Â· Advanced Database Systems Â· Fall 2026

</div>

---

## Overview

Every day, restaurants, hotels, and supermarkets throw away food that is still safe to eat, while charities and community kitchens a few kilometers away struggle to feed the people who depend on them. The food exists; what is missing is a reliable system that knows **what** surplus is available, **where** it is, **how long** it stays safe, and **who** needs it most.

**FoodBridge DB** is a custom database management system designed around that problem. It powers a hub-and-spoke redistribution network:

```
Donors (restaurants, supermarkets, hotels)
        â”‚  donate surplus food
        â–¼
Central warehouses â”€â”€â–º Distribution centers
        â”‚  store, monitor, allocate
        â–¼
Charities & community kitchens
```

Every layer of the engine (storage, indexing, query processing, transactions, recovery, and distribution) is implemented by the team. **No external database engine is used** (no SQLite, PostgreSQL, MySQL, or MongoDB). The FoodBridge network provides the real-world workload that drives every design decision.

---

## Why FoodBridge Needs Its Own Database

Food redistribution is a demanding workload. Each requirement of the network maps directly onto a core database component:

| Real-world need | Database challenge | Engine component |
|---|---|---|
| Perishable food must be allocated before it spoils | Fast range queries on expiry time | **B+ Tree** index on `expires_at` |
| Every fridge and delivery truck reports its temperature every minute | Sustained high-volume, append-only writes | **LSM Tree** for sensor data |
| Some tables are read-heavy, others write-heavy | Choosing the right index per workload | **Workload-based index selection** |
| Analysts need totals across millions of records (e.g., food saved per month) | Scanning a few columns over huge tables | **Columnar storage** alongside row storage |
| Two charities must never receive the same meals | Concurrent reservations of limited stock | **MVCC, isolation levels, lock manager** |
| A server crash must not lose an allocation | Durability and crash recovery | **Write-ahead logging + ARIES recovery** |
| A charity in Alexandria may draw from a warehouse in Cairo | Atomic updates across machines | **Sharding, two-phase commit, Raft** |
| Each donation should go to the charities whose needs fit it best | Similarity matching between supply and demand | **Exact top-k vector search** |
| Safety certificates, pickup photos, delivery receipts | Storing large binary files | **Object storage** |
| Food-safety and donor data must be protected at rest | Pluggable encryption | **Page-level encryption hook** |

---

## Key Scenarios

**Expiry-aware allocation.** A restaurant donates 40 kg of cooked meals that expire in four hours. The B+ Tree on `expires_at` surfaces it immediately among all donations expiring soon, so it is allocated first.

**No double allocation.** Two charities try to claim the last 20 kg of dairy at the same moment. Concurrency control guarantees exactly one claim succeeds and the other is rejected cleanly.

**Partial claims as one transaction.** A charity claims 20 of 50 meals. Reducing the donation's available quantity, creating the pickup, and updating the charity's needs happen atomically: all succeed or none do.

**Cold-chain monitoring.** Thousands of temperature readings stream in every minute. When a batch of meat stays above 4 Â°C for too long, the system flags it as unsafe.

**Cross-region transfer.** Food moves from a central warehouse on one node to a distribution center on another. Two-phase commit ensures stock is never lost or counted twice, even if a node fails mid-transfer.

**Smart matching.** Each donation and each charity's weekly needs are represented as vectors of quantities across 16 food categories. Exact top-k similarity search returns the charities whose needs best fit the donation.

---

## Architecture

```mermaid
flowchart TD
    CLI[CLI / API] --> QP[Query Parser]
    QP --> OPT[Cost-Based Optimizer]
    OPT --> EX[Vectorized Executor]
    EX --> TX[Transaction Manager<br/>MVCC Â· Locks Â· WAL]
    EX --> IDX[Index Manager]
    IDX --> BPT[B+ Tree]
    IDX --> LSM[LSM Tree]
    EX --> VEC[Vector Search]
    EX --> TBL[Table API]
    TBL --> ROW[Row Store]
    TBL --> COL[Column Store]
    TBL --> OBJ[Object Store]
    BPT --> BUF[Buffer Pool<br/>LRU Â· FIFO Â· Clock]
    ROW --> BUF
    COL --> BUF
    OBJ --> BUF
    BUF --> DM[Disk Manager]
    DM --> ENC[Encryption Hook]
    ENC --> DISK[(Data Files)]
    TX --> REC[ARIES Recovery]
    EX --> DIST[Distributed Layer<br/>Sharding Â· Replication Â· Raft Â· 2PC]
```

| Layer | Responsibility |
|---|---|
| **Storage** | Slotted 4 KB pages, record serialization, disk manager, buffer pool with configurable replacement policies, row and column layouts |
| **Indexing** | Disk-backed B+ Tree, LSM Tree with bloom filters and compaction, workload-driven index selection, object storage, encryption hook |
| **Query processing** | Injection-safe SQL-like interface, vectorized SELECT and JOIN, multiple join algorithms, cost-based optimizer, query plan visualization |
| **Transactions & recovery** | MVCC with multiple isolation levels, lock manager with deadlock detection, write-ahead logging, ARIES-based crash recovery |
| **Distributed layer** | Sharding by region, replication, Raft consensus, two-phase commit, exact top-k vector search |

A detailed description is available in [docs/architecture.md](docs/architecture.md).

---

## Data Model

| Table | Description | Workload |
|---|---|---|
| `regions` | Areas served by the network; the shard key for distribution | Static |
| `warehouses` | Central warehouses and distribution centers, with capacity and cold storage | Read-mostly |
| `donors` | Restaurants, supermarkets, hotels, and bakeries that donate food | Read-mostly |
| `charities` | Charities and community kitchens, with storage capacity | Read-mostly |
| `food_categories` | 16 categories with perishability and maximum safe temperature | Static |
| `donations` | Original donated lots: category, original quantity, expiry (immutable) | Read-heavy |
| `inventory` | Current available quantity of each lot in each warehouse | Hot, concurrent updates |
| `allocations` | Food reserved for charities and its status | Read/write |
| `transfers` | Movements of stock between warehouses | Write |
| `shipments` | Pickups from donors and deliveries to charities, with receipts | Write |
| `charity_needs` | Weekly need of each charity per food category | Read-mostly |
| `temperature_readings` | Per-minute readings from warehouse and truck sensors | Write-heavy |
| `inventory_events` | Append-only log of every stock change | Write-heavy |

`donations` keeps the original amount only, `inventory` is the single source of truth for what is available now, and `inventory_events` records how it got there.

All data is synthetic and generated reproducibly with a fixed random seed.

---

## Getting Started

### Prerequisites

- Python 3.11+
- Git

### Installation

```bash
git clone https://github.com/Jana-Ahmed-20005/FoodBridge-ADB-Project.git
cd FoodBridge-ADB-Project
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

Set `FOODBRIDGE_KEY` in `.env` to enable page encryption. Keys are read from the environment only and are never committed to the repository.

### Generate the dataset

```bash
python -m data_gen.foodbridge_gen --donors 200 --charities 100 \
    --donations 100000 --readings 1000000 --seed 42 --out data/
```

### Start the CLI

```bash
python cli.py --data-dir db_store/ --load-csv data/ --buffer-frames 64 --policy lru
```

### Example queries

```sql
-- Donations expiring in the next three hours
SELECT donation_id, original_kg
FROM donations
WHERE expires_at BETWEEN '2026-11-20 18:00' AND '2026-11-20 21:00';

-- Temperature history of one sensor
SELECT ts, temp_c
FROM temperature_readings
WHERE sensor_id = 'S-17' AND ts BETWEEN '2026-11-20 00:00' AND '2026-11-20 06:00';

-- Let the engine choose the index type from the observed workload
CREATE INDEX idx_expiry ON donations (expires_at) USING AUTO;
```

---

## Testing & Evaluation

Correctness and performance are measured, not assumed.

```bash
pytest -q                          # correctness and integration tests
python -m benchmarks.bench_m1      # storage benchmarks
python -m benchmarks.bench_m2      # indexing benchmarks
```

**Correctness.** Every index is checked against a reference implementation over hundreds of thousands of random operations. Persistence is verified across restarts, and recovery is verified on injected crashes.

**Performance.** Every experiment follows a reproducible protocol: one warm-up run and five measured runs, reporting mean, standard deviation, median, and 95th-percentile latency, together with machine specifications and the random seed. Comparisons include:

- LRU vs FIFO vs Clock under different access patterns and buffer sizes
- Row vs column layouts for transactional and analytical queries
- B+ Tree vs LSM Tree under read-heavy and write-heavy workloads
- Indexed lookup vs full scan across selectivities
- Join algorithms, isolation levels, recovery time, and single-node vs multi-node throughput

Raw results are saved to `benchmarks/results/` and charts to `benchmarks/plots/`.

---

## Repository Structure

```
FoodBridge-ADB-Project/
â”œâ”€â”€ engine/
â”‚   â”œâ”€â”€ storage/       # pages, records, disk manager, buffer pool, row/column/object stores
â”‚   â”œâ”€â”€ index/         # B+ Tree, LSM Tree, index manager
â”‚   â”œâ”€â”€ query/         # tokenizer, parser, executor
â”‚   â”œâ”€â”€ catalog.py     # schemas and index metadata
â”‚   â””â”€â”€ table.py       # unified table API
â”œâ”€â”€ data_gen/          # reproducible synthetic data generator
â”œâ”€â”€ tests/             # correctness and integration tests
â”œâ”€â”€ benchmarks/        # benchmark scripts, raw results, plots
â”œâ”€â”€ docs/              # architecture, design decisions, plans, report
â””â”€â”€ cli.py             # command-line client
```

---

## Documentation

- [Architecture](docs/architecture.md)
- [Design Decisions](docs/decisions.md)
- [Implementation Plan: Milestones 1â€“2](docs/implementation_plan_m1_m2.md)

---

## Team

| Member | Role | Responsibilities |
|---|---|---|
| TBD | Storage Core | Pages, records, disk manager, B+ Tree |
| TBD | Memory & Caching | Buffer pool, replacement policies, LSM Tree |
| TBD | Layouts & Objects | Row/column layouts, table API, object storage, encryption, index selection |
| TBD | Data, Query & Evaluation | Data generator, query engine, tests, benchmarks |

---

<div align="center">

Developed for **CSAI 302 Advanced Database Systems** Â· School of Computational Sciences and Artificial Intelligence Â· Zewail City

</div>


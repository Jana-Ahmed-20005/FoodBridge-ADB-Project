# Design Decisions

| Topic | Decision |
|---|---|
| Language and runtime | Python 3.11 |
| Allowed libraries | struct, os, zlib (storage); pytest (tests); matplotlib (charts); cryptography (encryption hook only) |
| Forbidden | SQLite or any external DB engine; pickle/JSON as record storage format |
| Page size | 4096 bytes |
| Storage format | Binary slotted pages via `struct`; CSV only for data generation |
| Catalog | JSON metadata file |
| Replacement policies | LRU, FIFO (Clock optional) |
| Layouts | Row (heap file), Column (one file per column) |
| Indexes | B+ Tree (pages in buffer pool), LSM Tree (memtable + SSTables + bloom filter) |
| Index selection rule | write_ratio > 0.6 → LSM; otherwise or range_ratio > 0.3 → B+ Tree |
| Supported query subset (M2) | INSERT, SELECT with `=` / `BETWEEN` / `AND`, CREATE INDEX |
| Application schema (13 tables) | regions, warehouses, donors, charities, food_categories, donations, inventory, allocations, transfers, shipments, charity_needs, temperature_readings, inventory_events |
| Quantity source of truth | donations immutable (original_kg); inventory holds current available_kg per lot per warehouse; inventory_events is the history |
| Shard key (M5) | region_id |
| Index placement | temperature_readings, inventory_events → LSM; all other tables → B+ Tree (e.g. donations on `donation_id` and `expires_at`, inventory on `(warehouse_id, donation_id)`) |
| Measurement plan | 1 warm-up + 5 measured runs; mean, std, p50, p95; fixed seed |
| TPC-H scope | TBD (M3) |
| Transaction scope | TBD (M4) |
| Distributed scope | TBD (M5) |

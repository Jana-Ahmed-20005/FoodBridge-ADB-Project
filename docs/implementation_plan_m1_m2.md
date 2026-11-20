# FoodBridge DB — Implementation Plan for Milestones 1 & 2

**Course:** CSAI 302 Advanced Database Systems, Fall 2026
**Team size:** 4
**Scope of this plan:** Milestone 1 (Storage Engine Foundation, 15 marks) and Milestone 2 (Advanced Indexing System, 15 marks)
**Application domain:** FoodBridge, a hub-and-spoke network that redistributes surplus food from restaurants and supermarkets, through central warehouses and distribution centers, to charities and community kitchens. The domain only supplies data and demo scenarios; the graded work is the custom DBMS.

---

## 0. Decisions to Make Before Writing Code

Record these in `docs/decisions.md` on day one. The project brief explicitly asks teams to document them.

| Decision | Proposal |
|---|---|
| Language | Python 3.11 |
| Allowed libraries | `struct`, `os`, `zlib` for storage; `pytest` for tests; `matplotlib` for charts; `cryptography` for the encryption hook only |
| Forbidden | SQLite, any external DB engine, `pickle` or JSON as the record storage format |
| Page size | 4096 bytes, fixed |
| Storage format | Binary pages written with `struct`. CSV is only used by the data generator |
| Catalog | A JSON file for metadata (table names, schemas, index definitions). This is metadata, not table data, so it is acceptable |
| Benchmark protocol | 1 warm-up run + 5 measured runs; report mean, std, p50, p95; fixed random seed |

---

## 1. Repository Structure

```
foodbridge-db/
├── engine/
│   ├── storage/
│   │   ├── page.py            # slotted page format
│   │   ├── record.py          # schema + record serialization
│   │   ├── disk_manager.py    # read/write pages to files
│   │   ├── buffer_pool.py     # frames, pin/unpin, dirty pages
│   │   ├── replacer.py        # LRU, FIFO (+ optional Clock)
│   │   ├── heap_file.py       # row-oriented layout
│   │   ├── column_store.py    # column-oriented layout
│   │   ├── object_store.py    # M2: blobs
│   │   └── codec.py           # M2: encryption hook
│   ├── index/
│   │   ├── bplus_tree.py
│   │   ├── lsm/
│   │   │   ├── memtable.py
│   │   │   ├── sstable.py
│   │   │   ├── bloom.py
│   │   │   └── lsm_tree.py
│   │   └── index_manager.py   # workload-based auto-select
│   ├── query/
│   │   ├── tokenizer.py
│   │   ├── parser.py
│   │   └── executor.py
│   ├── catalog.py
│   └── table.py               # unified table API
├── data_gen/foodbridge_gen.py
├── tests/
├── benchmarks/
│   ├── bench_m1.py
│   ├── bench_m2.py
│   ├── results/               # raw CSV output
│   └── plots/                 # generated charts
├── docs/
├── cli.py
└── README.md
```

---

## 2. Team Roles (4 People)

| Role | Owner | Milestone 1 | Milestone 2 |
|---|---|---|---|
| **P1 — Storage Core** | Person 1 | `page.py`, `record.py`, `disk_manager.py` | `bplus_tree.py` |
| **P2 — Memory & Caching** | Person 2 | `buffer_pool.py`, `replacer.py` (LRU, FIFO, Clock) | `lsm/` (memtable, SSTable, bloom filter, compaction) |
| **P3 — Layouts & Objects** | Person 3 | `heap_file.py`, `column_store.py`, `table.py`, `catalog.py` | `object_store.py`, `codec.py`, `index_manager.py` |
| **P4 — Data, Query, Evidence** | Person 4 | `foodbridge_gen.py`, test harness, `bench_m1.py` | `tokenizer.py`, `parser.py`, `executor.py`, `bench_m2.py` |

Everyone writes unit tests for their own modules. P4 owns the shared benchmark harness, the result CSVs, and the charts.

**Rule:** agree on every interface in Section 3 and Section 4 during the first meeting. Each stub file in the skeleton already contains the agreed signatures, so people can work in parallel without waiting on each other.

### Phase timeline

| Phase | P1 | P2 | P3 | P4 |
|---|---|---|---|---|
| **Phase 1: Foundation** | Page + Record | DiskManager + page counters | Catalog + Schema types | Data generator + benchmark harness skeleton |
| **Phase 2: M1** | Page tests, checksum, free-space reuse | BufferPool + LRU + FIFO + Clock | HeapFile + ColumnStore + Table API | M1 tests + M1 benchmarks + charts |
| **Phase 3: M2** | B+ Tree | LSM Tree | ObjectStore + Codec + IndexManager | Tokenizer + Parser + Executor + CLI |
| **Phase 4: Evidence** | B+ correctness vs reference | LSM correctness vs reference | Codec/object tests, auto-select demo | M2 benchmarks, charts, README |
| **Phase 5: Submission** | All: architecture doc, decisions doc, review each other's code, tag release | ← | ← | ← |

---

# MILESTONE 1 — Storage Engine Foundation (15 marks)

## 3.1 Page Format: Slotted Page (P1)

```
| Header (24 B) | Slot directory → ....free space.... ← Records |
```

**Header layout**

| Field | Size | Purpose |
|---|---|---|
| `page_id` | 4 B | |
| `num_slots` | 2 B | |
| `free_space_start` | 2 B | end of slot directory |
| `free_space_end` | 2 B | start of record area (records grow from the end of the page) |
| `page_type` | 1 B | heap / column / btree-leaf / btree-internal / blob / meta |
| `flags` | 1 B | reserved |
| `page_lsn` | 8 B | **Unused now; reserved for ARIES in M4** so the format never has to change |
| `checksum` | 4 B | CRC32 of the page body, to detect corruption |

**Slot** = `(offset: 2 B, length: 2 B)`. A deleted record keeps its slot with `length = 0` (tombstone), so existing RIDs never shift.

**RID (Record ID)** = `(page_id, slot_id)`. This is the address that the indexes in M2 point to.

Required operations: `insert_record`, `get_record`, `delete_record`, `update_record` (in place if it fits), `free_space`, `compact` (defragment the record area).

## 3.2 Record Serialization (P1)

- Types: `INT` (8 B), `FLOAT` (8 B), `BOOL` (1 B), `VARCHAR` (2 B length + bytes).
- Every record begins with a **null bitmap** (1 bit per column).
- Fixed-size columns come first, variable-size columns after.

```python
class Schema:
    columns: list[Column]   # name, type, nullable
def serialize(schema, values: dict) -> bytes
def deserialize(schema, data: bytes) -> dict
```

## 3.3 DiskManager (P2 in Phase 1)

```python
class DiskManager:
    def read_page(self, file_id, page_id) -> bytearray
    def write_page(self, file_id, page_id, data)
    def allocate_page(self, file_id) -> int
    def deallocate_page(self, file_id, page_id)   # adds to free list
    def sync(self)                                 # os.fsync
```

- One file per table (and one file per column in the column layout).
- **Page 0 is the file header page** (always 4096 bytes, never encrypted, CRC32-protected): magic, format version (2), encoding mode, physical page size, a random file UUID, a key fingerprint, page count, and the list of freed page ids (up to 1,012; extra freed pages are simply not reused, a documented limitation).
- **Logical vs physical page size:** the engine always sees 4096-byte pages. On disk, an AES-GCM page takes 4128 bytes, so data page `n` starts at `4096 + (n - 1) × physical_page_size`.
- Opening a file with the wrong codec (in either direction) or the wrong key fails immediately with a clear error.
- Counts `disk_reads` and `disk_writes`; the M1 benchmarks need these numbers.

## 3.4 Buffer Pool (P2)

```python
class BufferPool:
    def __init__(self, disk_manager, num_frames, policy="lru")
    def fetch_page(self, file_id, page_id) -> Page   # pin_count += 1
    def unpin_page(self, file_id, page_id, is_dirty)
    def new_page(self, file_id, page_type=PageType.HEAP) -> Page
    def flush_page(self, file_id, page_id)
    def flush_all(self)
    stats: hits, misses, evictions, dirty_writebacks
```

**Each frame holds:** page bytes, `pin_count`, `is_dirty`.
**Page table:** `dict[(file_id, page_id)] -> frame_id`.

**`fetch_page` flow**
1. Page is in the page table → **hit**: increment pin, tell the replacer it was accessed.
2. Not present → **miss**: take a free frame, or ask the replacer for a victim.
3. If the victim is dirty, write it to disk first.
4. Read the requested page into the frame.

Also provided: `delete_page(file_id, page_id)`, and a `with bp.page(file_id, page_id, write=True) as page:` helper that always unpins, even on errors. Pages are checksum-verified when read (`CorruptPageError`) and the checksum is refreshed on write-back.

**Hard rule:** a page with `pin_count > 0` can never be evicted. If every frame is pinned, raise a clear `BufferPoolFullError`.

## 3.5 Replacement Policies (P2)

```python
class Replacer(ABC):
    def record_access(self, frame_id)
    def set_evictable(self, frame_id, evictable: bool)
    def evict(self) -> int | None
```

- **LRU:** `OrderedDict`; every access calls `move_to_end`; evict takes the first evictable entry.
- **FIFO:** `OrderedDict` in arrival order (O(1) removal); access does **not** change the order.
- **Clock:** reference bit plus rotating hand (second chance). Implemented, so the benchmark compares three policies.

Selected by parameter, e.g. `BufferPool(..., policy="fifo")`. This is what *configurable* means in the rubric.

## 3.6 Row Layout: HeapFile (P3)

```python
class HeapFile:
    def insert(self, record) -> RID
    def get(self, rid) -> dict
    def update(self, rid, record) -> RID   # delete + insert if it no longer fits
    def delete(self, rid)
    def scan(self) -> Iterator[tuple[RID, dict]]
```

Maintain a simple **free space map** (free bytes per page) so inserts do not scan every page.

## 3.7 Column Layout: ColumnStore (P3)

- **One file per column**, e.g. `donations.original_kg.col`.
- Fixed-width columns: row `i` lives on page `i // values_per_page` at slot `i % values_per_page`. No directory needed.
- VARCHAR columns: offset array + data area inside each page.
- Deletes: a separate **deletion bitmap** column.

```python
class ColumnStore:
    def insert(self, record) -> int           # row_id
    def get_row(self, row_id) -> dict         # reassembles all columns
    def scan_column(self, col) -> Iterator
    def scan_columns(self, cols) -> Iterator
    def delete(self, row_id)
```

## 3.8 Unified Table API (P3)

```python
t = Table("donations", schema, layout="row" | "column", buffer_pool=bp)
t.insert({...}); t.get(rid); t.scan(); t.delete(rid)
```

Everything above the storage layer (indexes, query executor) talks only to `Table` and never needs to know the layout underneath.

## 3.9 FoodBridge Data Model (P4)

The full schema has 13 tables. All of them are defined in the catalog from M1 so the data generator, benchmarks, and later milestones share one schema. `region_id` is the shard key for M5.

| Table | Key columns | Workload → index |
|---|---|---|
| `regions` | region_id, name (Cairo, Giza, ...) | static · shard key |
| `warehouses` | warehouse_id, region_id, name, kind (central / distribution), capacity_kg, has_cold_storage | read → B+ Tree |
| `donors` | donor_id, region_id, name, donor_type (restaurant / supermarket / hotel / bakery) | read → B+ Tree |
| `charities` | charity_id, region_id, name, storage_capacity_kg | read → B+ Tree |
| `food_categories` | category_id, name, perishable, max_temp_c (16 categories) | static |
| `donations` | donation_id, donor_id, category_id, original_kg, donated_at, expires_at, certificate_ref | read-heavy → B+ Tree |
| `inventory` | donation_id, warehouse_id, available_kg | hot rows → B+ Tree |
| `allocations` | allocation_id, donation_id, charity_id, warehouse_id, kg, status (reserved / picked_up / delivered / cancelled), created_at | read/write → B+ Tree |
| `transfers` | transfer_id, donation_id, from_warehouse, to_warehouse, kg, status, ts | write → B+ Tree |
| `shipments` | shipment_id, type (pickup / delivery), donation_id or allocation_id, status, ts, receipt_ref | write → B+ Tree |
| `charity_needs` | charity_id, category_id, weekly_kg | read → B+ Tree |
| `temperature_readings` | sensor_id, warehouse_id, ts, temp_c | **write-heavy → LSM** |
| `inventory_events` | event_id, donation_id, warehouse_id, event_type (in / out / transfer / discard), kg, ts | **write-heavy → LSM** |

**One source of truth for quantities**
- `donations` is immutable: it stores the original amount only.
- `inventory` is the only place that holds the current available amount, per lot **per warehouse** (a lot can be split across warehouses after a transfer).
- `inventory_events` is the append-only history of every change.
- A claim updates `inventory`, `allocations`, and `inventory_events` together; a transfer updates `inventory` on two warehouses, `transfers`, and `inventory_events` together. In M1–M2 these are plain writes; in M4–M5 they become transactions.

**Why each new table matters later**
- `regions`: shard key (M5) and an extra join dimension (M3).
- `allocations`, `inventory`: the concurrent-claim transaction (M4).
- `transfers`: the cross-node transaction with 2PC (M5).
- `charity_needs`: the 16-dimensional need vector of each charity for exact top-k search (M5).
- `shipments`, `donations.certificate_ref`: object-storage references (M2).

**Dataset (default):** `data_gen/foodbridge_gen.py` generates 10 regions, 10 warehouses (2 central, 8 distribution), 200 donors, 100 charities with needs in all 16 categories, 100,000 donations with their inventory rows, a mix of allocations, transfers, and shipments, and 1,000,000 temperature readings, all with a **fixed seed**. Perishable categories get short expiry windows (hours); dry goods get long ones (months). The dataset must be much larger than the buffer pool, otherwise the cache benchmarks show nothing.

**M1 benchmark tables:** `donations` (row vs column, buffer policies) and `temperature_readings` (column scans).

## 3.10 M1 Tests

| Test | Owner |
|---|---|
| **Persistence:** insert 10,000 records, close, reopen, verify all records. This is the condition for the 5-mark storage criterion | P1 + P3 |
| Page fills up, deletes, and reuses space; checksum detects corruption | P1 |
| Serialization round-trip for every type and for nulls | P1 |
| Pinned pages are never evicted; dirty pages are written before eviction; hit/miss counts are correct | P2 |
| LRU and FIFO produce the expected victim on a fixed access sequence | P2 |
| Row and column layouts return **identical results** for the same query | P3 |

## 3.11 M1 Benchmarks (P4, with P2 and P3)

**Protocol:** 1 warm-up run, then 5 measured runs. Report mean, std, p50, p95. Record machine specs, OS, Python version, dataset size, seed, and the exact command.

**Experiment 1 — Replacement policy comparison**
Three access patterns × buffer sizes of 16, 64, and 256 frames.

| Pattern | Expected result |
|---|---|
| Hot set / Zipfian (donations about to expire are looked up far more often than old ones) | LRU wins |
| Repeated sequential scan larger than the buffer | Both perform badly (sequential flooding). **Important result to explain in the report** |
| Uniform random | Roughly equal |

Metrics: hit ratio, disk reads, elapsed time (ms).

**Experiment 2 — Row vs column layout**

| Query | Expected winner |
|---|---|
| Total `original_kg` donated over all donations (waste-reduction analytics) | Column, by a large margin |
| `AVG(temp_c)` over all temperature readings | Column, by a large margin |
| Fetch one full donation by ID | Row |
| Insert 10,000 donations | Row |

Output: raw CSV in `benchmarks/results/`, labeled charts in `benchmarks/plots/`.

---

# MILESTONE 2 — Advanced Indexing System (15 marks)

## 4.1 Object Storage (P3)

**FoodBridge use:** food-safety certificates from donors (PDF, referenced by `donations.certificate_ref`), and pickup photos and delivery receipts (referenced by `shipments.receipt_ref`).

- A separate blob file. Large blobs are split into chunks stored in **blob pages** (`page_type = blob`) linked by `next_page_id`, all going through the same buffer pool.
- The table record only stores an `object_ref` (first page_id + total size).

```python
class ObjectStore:
    def put(self, data: bytes) -> ObjectRef
    def get(self, ref: ObjectRef) -> bytes
    def delete(self, ref: ObjectRef)
```

## 4.2 Encryption Hook (P3 codec, P2 disk layout)

The requirement is an **extension point**. We implement it with **AES-GCM** rather than AES-CTR: CTR does not detect tampering, and a nonce derived from `(file_id, page_id)` would be reused every time a page is rewritten.

```python
class PageCodec(ABC):
    mode: int        # 0 = none, 1 = AES-GCM (stored in the file header)
    overhead: int    # extra bytes per page on disk (0 or 32)
    def key_id(self) -> bytes                      # 8-byte key fingerprint, never the key
    def encode(self, page_bytes, aad) -> bytes      # before writing to disk
    def decode(self, stored_bytes, aad) -> bytes    # after reading from disk
class NoOpCodec(PageCodec): ...                     # default, used by the benchmarks
class AESGCMCodec(PageCodec): ...                   # "FBG1" | nonce 12 | ciphertext 4096 | tag 16
```

- A fresh random nonce on every write.
- `aad = file_uuid + page_id`, so a page only decrypts at the position it was written to: moving or copying encrypted pages is detected (`PageAuthError`).
- The DiskManager stores `mode`, the physical page size (4096 + overhead), the file UUID and `key_id` in each file header, and validates them on open.
- Nothing above the DiskManager changes: pages stay 4096 bytes for the Page class, the buffer pool, and every index.

**Security rule:** the encryption key must never be hard-coded or committed to GitHub. Read it from an environment variable (`FOODBRIDGE_KEY`, hex) and keep `.env` in `.gitignore`.

**Tests:** raw file is not plaintext; flipped bits, moved pages, pages copied from another file, the wrong key, and the wrong codec are all rejected; the buffer pool works unchanged on encrypted files.

## 4.3 B+ Tree (P1) — 5 marks

**Every node is a page** fetched through the buffer pool. This is what "connected to the storage engine" means in the rubric.

- **Internal node:** `[p0, k1, p1, k2, p2, ...]` — keys and child page IDs.
- **Leaf node:** `[(key, RID), ...]` plus `next_leaf_page_id` for range scans.
- **Order** is computed from page size and key size, not hard-coded.
- A **meta page** stores `root_page_id`; the root changes after a root split.

```python
class BPlusTree:
    def insert(self, key, rid)
    def search(self, key) -> list[RID]
    def range_search(self, lo, hi) -> Iterator[RID]
    def delete(self, key, rid)
```

**Details**
- **Insert:** descend to a leaf; on overflow, split and push the separator key to the parent; propagate splits upward; a root split creates a new root.
- **Duplicate keys** (e.g. thousands of donations with `category_id = 3`): store the composite key `(key, RID)` so every entry is unique.
- **Delete:** remove from the leaf **without merge/redistribute**, and document this as a known limitation (many production systems do the same). Implement merging only if time allows.

**FoodBridge indexes:** `donation_id` (equality), `expires_at` (range: "donations expiring in the next 3 hours" — the most important query in the system, since perishable food must be allocated before it spoils), `(warehouse_id, donation_id)` on `inventory` (composite: "everything available in warehouse W"), and `region_id` on warehouses, donors, and charities.

## 4.4 LSM Tree (P2) — 4 marks

**FoodBridge use:** two genuinely write-heavy tables.
- `temperature_readings`: every fridge, freezer, and delivery truck has a sensor that reports every minute. Food safety depends on this cold-chain data: if a batch stayed above its category's `max_temp_c` too long, it must be discarded. Append-only time series is the textbook LSM workload.
- `inventory_events`: every donation that enters, leaves, or moves between warehouses is appended as an event; current stock is derived from this log.

Key design: `(sensor_id, ts)` for readings and `(donation_id, ts, event_id)` for events. LSM keys must be unique (a second `put` overwrites the first), and one transfer produces two events for the same donation at the same moment, so `event_id` is part of the key. Both keys start with the entity id, so a range scan over one sensor's or one donation's history is sequential.

**Components**

1. **MemTable:** sorted in-memory structure (sorted list + `bisect`, or a skip list). Flush when it reaches a threshold (e.g. 4 MB or 10,000 entries).
2. **SSTable file** (immutable):
   ```
   | Data blocks (sorted key-value) | Sparse index | Bloom filter | Footer |
   ```
   - **Sparse index:** first key of every block, so a lookup binary-searches the index and reads one block.
   - **Bloom filter:** answers "this key is definitely not in this file" without reading it. This shows up clearly in the lookup benchmark.
3. **Deletes are tombstones.**
4. **Compaction:** when Level 0 holds N SSTables (e.g. 4), merge-sort them into one Level 1 SSTable, dropping overwritten values and obsolete tombstones.

```python
class LSMTree:
    def put(self, key, value)
    def get(self, key)             # memtable → SSTables newest to oldest
    def delete(self, key)          # writes a tombstone
    def range_scan(self, lo, hi)   # merge iterator across all levels
```

**Known limitation:** the memtable is lost if the process crashes before a flush. This is acceptable for M2; the WAL in M4 will fix it. Document it.

## 4.5 Workload-Based Index Selection (P3) — 2 marks

```python
class IndexManager:
    # tracks reads, writes, range_queries per table
    def recommend(self, table) -> str   # "bplus" or "lsm"
```

**Documented rule**
- `write_ratio > 0.6` → **LSM**
- otherwise, or if `range_ratio > 0.3` → **B+ Tree**

**Demo:** the sensor-ingest workload on `temperature_readings` (≈95% writes) selects LSM; the lookup workload on `donations`, `charities`, and `charity_needs` (≈90% reads) selects B+ Tree. Optional: simulate a busy evening when restaurants close and donations and allocations flood in, so the workload on `allocations` shifts toward writes and the recommendation changes with it.

## 4.6 Mini Query Language (P4)

The M2 deliverable must "execute simple SQL-like indexed queries". Build a **real tokenizer and parser** (no `eval`, no naive string splitting); M3 requires injection-safe input, so the foundation is ready.

```sql
INSERT INTO donations VALUES (...)
SELECT * FROM donations WHERE donation_id = 'DON-10231'
SELECT donation_id, original_kg FROM donations WHERE expires_at BETWEEN '2026-11-20 18:00' AND '2026-11-20 21:00'
SELECT donation_id, available_kg FROM inventory WHERE warehouse_id = 'WH-CAI-01'
SELECT * FROM charity_needs WHERE charity_id = 'CH-042'
SELECT ts, temp_c FROM temperature_readings WHERE sensor_id = 'S-17' AND ts BETWEEN '2026-11-20 00:00' AND '2026-11-20 06:00'
CREATE INDEX idx_expiry ON donations (expires_at) USING BPLUS | LSM | AUTO
```

**Executor:** if an index exists on the WHERE column, use it; otherwise full scan. Print which access path was chosen. This is the seed of the M3 plan visualization.

## 4.7 M2 Tests

| Test | Owner |
|---|---|
| **B+ Tree vs Python reference:** 100,000 random insert/delete/search/range operations, each result compared with a `dict` and a sorted list | P1 |
| B+ Tree works after restart | P1 |
| Splits under sorted, reverse-sorted, and random insertion order | P1 |
| **LSM vs dict:** same approach; deletes and compaction never resurrect old values | P2 |
| Bloom filter: no false negatives | P2 |
| Object store round-trip for a blob larger than one page | P3 |
| Codec round-trip, tamper detection, wrong key (codec) | P3 |
| Encrypted page layout, moved/copied pages, wrong codec or key on open (disk manager) | P2 |
| Parser rejects malformed input safely | P4 |

## 4.8 M2 Benchmarks (P4, with P1 and P2) — 3 marks

| Experiment | Comparison | Expected result |
|---|---|---|
| Insert throughput | B+ vs LSM (100K inserts) | LSM wins |
| Point lookup | B+ vs LSM, with and without bloom filter | B+ wins or close |
| Expiry-window query | `expires_at` B+ range vs full scan of `donations` | B+ wins for short windows |
| Range scan | B+ vs LSM | B+ wins |
| **Index vs full scan** | Selectivity 0.1%, 1%, 10%, 50% | Index wins at low selectivity; **full scan wins at high selectivity** (important result to explain) |
| Mixed workloads | Read-heavy (90/10) vs write-heavy (10/90) | Justifies the auto-select rule |
| Index size and build time | B+ vs LSM | |

---

## 5. Submission Checklist Against the Rubric

### Milestone 1 (15)
- [ ] Custom pages/records that survive restart — **5**
- [ ] Buffer pool with configurable LRU and FIFO — **3**
- [ ] Row and column layouts, documented — **3**
- [ ] Correctness tests and fair policy/layout benchmarks — **4**

### Milestone 2 (15)
- [ ] B+ Tree equality and range lookup, connected to storage — **5**
- [ ] LSM Tree implemented and tested — **4**
- [ ] Documented workload-based index selection rule — **2**
- [ ] Object storage path and encryption hook — **1**
- [ ] Indexed lookup vs full scan under read/write workloads — **3**

### Package
- [ ] README: prerequisites, setup, commands, dataset loading, demo steps
- [ ] `docs/decisions.md` and `docs/architecture.md` with a diagram
- [ ] Raw CSV results + labeled charts
- [ ] Git tags `m1-submission` and `m2-submission`
- [ ] No secrets in the repo (keys only via environment variables)

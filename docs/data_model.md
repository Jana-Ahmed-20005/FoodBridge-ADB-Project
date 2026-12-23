
# FoodBridge data model decisions

The logical schema remains exactly these 13 tables:

1. `regions`
2. `warehouses`
3. `donors`
4. `charities`
5. `food_categories`
6. `donations`
7. `inventory`
8. `allocations`
9. `transfers`
10. `shipments`
11. `charity_needs`
12. `temperature_readings`
13. `inventory_events`

## Required ownership and invariants

- `donations` is the immutable donation lot record and stores `original_kg`.
- `inventory` stores the current quantity for a donation at a warehouse. It includes `available_kg` and `safety_status`.
- `inventory_events` is append-only and records each quantity/status change.
- Do not decrement `donations.original_kg` when stock is allocated or transferred.
- Account for available, reserved/allocated, and discarded quantities without double counting.

## Temperature-to-batch relationship

`temperature_readings.inventory_id` is a foreign key to `inventory.inventory_id`.
This is the selected design because the reading then identifies the exact food batch
at the exact warehouse location being monitored. A reading without an associated
inventory row is not sufficient evidence to quarantine a specific batch. For truck
monitoring, associate the shipment/truck sensor with the relevant inventory row
through the same FK or add a sensor-assignment relation in a later milestone.

## Food safety status

`inventory.safety_status` is one of:
- `SAFE`
- `QUARANTINED`
- `EXPIRED`
- `DISCARDED`

Allocation must reject every status other than `SAFE`, and must independently
check `expires_at` and available quantity inside the allocation transaction.
A temperature threshold breach should append an `inventory_events` row and
transition the affected inventory row to `QUARANTINED`; never silently delete it.

## Object references

`ObjectRef` is `(file_id, first_page_id, size)`. `file_id` is necessary because
page IDs are local to a file, not globally unique. Page chains must be cycle-checked.

## P1/P2 storage interface agreement selected for P3

- Page size: 4096 bytes; the DiskManager owns allocation and page I/O.
- BufferPool `fetch_page` pins; every fetch/new_page must be paired with `unpin_page`.
  Prefer `with bp.page(file_id, page_id, write=True)` for existing pages.
- `new_page(file_id, PageType)` returns a pinned Page; unpin it exactly once.
- `Page.insert_record(bytes)` returns a slot id; `get_record`, `update_record`,
  `delete_record`, `records`, and `free_space()` are the supported operations.
- RIDs are stable `(page_id, slot_id)`. Deleted slots are tombstones and are not reused.
- An update that cannot fit on the original page fails instead of moving the record
  and silently changing its RID. A future forwarding-pointer design can relax this.
- Each table heap uses `<table>.heap`; each column uses `<table>__<column>.heap`.
- ColumnStore persists its row-id-to-column-RID map in `<table>.columns.json`.
- ObjectStore uses its own named blob file and stores the file id in every ObjectRef.

## Encryption compatibility decision

AES-GCM is selected for authenticated encryption. Its nonce and tag add 28 bytes
to each encrypted page, so the current DiskManager contract (exactly 4096 encoded
bytes at `page_id * 4096`) cannot safely store its envelope. The codec primitive
is implemented, but it is deliberately not wired into DiskManager. Do not use
unauthenticated AES-CTR with a nonce derived only from `(file_id, page_id)`: page
rewrites would reuse the nonce. A later page-format change must reserve envelope
metadata or use a separate authenticated metadata file and versioned nonce scheme.

# FoodBridge real embedding-source configuration

This patch configures embeddings from the actual logical schema in
`docs/schema.sql`. It intentionally embeds only descriptive entities:

| Table | ID | Embedded fields | Metadata |
|---|---|---|---|
| regions | region_id | name | — |
| warehouses | warehouse_id | name, cold_storage | region_id, capacity_kg |
| donors | donor_id | name, donor_type | region_id, donor_type |
| charities | charity_id | name | region_id, capacity_kg |
| food_categories | category_id | name, perishable | max_temp_c, shelf_life_hours |

Operational tables such as inventory, allocations, transfers, shipments,
temperature_readings and inventory_events are not embedded. Their statuses,
quantities and timestamps are structured/volatile fields and should be queried
with relational predicates. The schema does not currently contain free-text
description columns for donations or inventory.

## Setup

```python
from engine.integration.embedding_sync import EmbeddingOutbox
from engine.integration.foodbridge_embedding_config import build_foodbridge_embedding_sync

outbox = EmbeddingOutbox("data/embedding_outbox.sqlite3")
embedding_sync = build_foodbridge_embedding_sync(engine, outbox)
```

For each committed row mutation, call the relevant method with the complete row:

```python
embedding_sync.record_inserted_or_updated("donors", donor_row)
embedding_sync.record_deleted("donors", old_donor_row)
```

Drain pending events using the already-configured `EmbeddingPipeline`:

```python
result = outbox.drain(embedding_pipeline)
```

IDs are table-prefixed (for example `donors:1`) to prevent collisions between
entities with equal numeric IDs. The outbox provides durable at-least-once
processing; it does not make the source-row transaction and vector update one
atomic commit. Call record hooks only after successful source-row commits until
a transactional/WAL-backed outbox is available.

## Validate

```powershell
python -m pytest -v tests/test_p3_foodbridge_embedding_config.py tests/test_p3_embedding_sync_now.py
```

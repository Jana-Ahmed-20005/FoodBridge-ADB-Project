"""Embedding-source configuration for FoodBridge's actual 13-table schema.

Only entities with meaningful descriptive text are indexed. Operational/event
rows (inventory, allocations, transfers, shipments, readings, needs, events)
are intentionally excluded: their status/quantity/timestamp fields are better
handled as structured filters, not semantic text embeddings.
"""
from __future__ import annotations

from engine.integration.embedding_sync import (
    DatabaseEmbeddingSync,
    EmbeddingOutbox,
    EmbeddingSource,
)

# These fields exist in docs/schema.sql. Do not add a description column unless
# the logical schema is deliberately changed and the table is migrated.
FOODBRIDGE_EMBEDDING_SOURCES = (
    EmbeddingSource(
        table="regions",
        source_id_field="region_id",
        text_field="name",
        text_fields=("name",),
        metadata_fields=(),
        source_id_prefix="regions:",
    ),
    EmbeddingSource(
        table="warehouses",
        source_id_field="warehouse_id",
        text_field="name",
        text_fields=("name", "cold_storage"),
        metadata_fields=("region_id", "capacity_kg"),
        source_id_prefix="warehouses:",
    ),
    EmbeddingSource(
        table="donors",
        source_id_field="donor_id",
        text_field="name",
        text_fields=("name", "donor_type"),
        metadata_fields=("region_id", "donor_type"),
        source_id_prefix="donors:",
    ),
    EmbeddingSource(
        table="charities",
        source_id_field="charity_id",
        text_field="name",
        text_fields=("name",),
        metadata_fields=("region_id", "capacity_kg"),
        source_id_prefix="charities:",
    ),
    EmbeddingSource(
        table="food_categories",
        source_id_field="category_id",
        text_field="name",
        text_fields=("name", "perishable"),
        metadata_fields=("max_temp_c", "shelf_life_hours"),
        source_id_prefix="food_categories:",
    ),
)


def build_foodbridge_embedding_sync(
    engine,
    outbox: EmbeddingOutbox,
    *,
    strict: bool = True,
) -> DatabaseEmbeddingSync:
    """Build and validate the configured source mapping against an engine.

    ``strict=True`` requires all five source tables and configured columns to
    exist. Set strict=False only for intentionally partial test databases.
    """
    available = getattr(engine, "tables", None)
    if not isinstance(available, dict):
        raise TypeError("engine must expose its tables dictionary")

    selected = []
    errors = []
    for source in FOODBRIDGE_EMBEDDING_SOURCES:
        table = available.get(source.table)
        if table is None:
            if strict:
                errors.append(f"missing table {source.table!r}")
            continue
        columns = set(table.schema.column_names())
        required = {source.source_id_field, *source.text_fields, *source.metadata_fields}
        missing = sorted(required - columns)
        if missing:
            errors.append(f"{source.table}: missing columns {missing}")
            continue
        selected.append(source)

    if errors:
        raise ValueError("Invalid FoodBridge embedding schema: " + "; ".join(errors))
    return DatabaseEmbeddingSync(outbox, selected)

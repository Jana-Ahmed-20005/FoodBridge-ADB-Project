from engine.integration.embedding_sync import EmbeddingOutbox
from engine.integration.foodbridge_embedding_config import (
    FOODBRIDGE_EMBEDDING_SOURCES,
    build_foodbridge_embedding_sync,
)
from engine.storage.record import Column, ColumnType, Schema


class FakeTable:
    def __init__(self, columns):
        self.schema = Schema([Column(name, typ) for name, typ in columns])


class FakeEngine:
    def __init__(self):
        self.tables = {
            "regions": FakeTable([("region_id", ColumnType.INT), ("name", ColumnType.VARCHAR)]),
            "warehouses": FakeTable([
                ("warehouse_id", ColumnType.INT), ("region_id", ColumnType.INT),
                ("name", ColumnType.VARCHAR), ("capacity_kg", ColumnType.FLOAT),
                ("cold_storage", ColumnType.BOOL),
            ]),
            "donors": FakeTable([
                ("donor_id", ColumnType.INT), ("region_id", ColumnType.INT),
                ("name", ColumnType.VARCHAR), ("donor_type", ColumnType.VARCHAR),
            ]),
            "charities": FakeTable([
                ("charity_id", ColumnType.INT), ("region_id", ColumnType.INT),
                ("name", ColumnType.VARCHAR), ("capacity_kg", ColumnType.FLOAT),
            ]),
            "food_categories": FakeTable([
                ("category_id", ColumnType.INT), ("name", ColumnType.VARCHAR),
                ("perishable", ColumnType.BOOL), ("max_temp_c", ColumnType.FLOAT),
                ("shelf_life_hours", ColumnType.INT),
            ]),
        }


def test_real_foodbridge_source_config_matches_schema(tmp_path):
    sync = build_foodbridge_embedding_sync(
        FakeEngine(), EmbeddingOutbox(str(tmp_path / "outbox.sqlite3"))
    )
    assert set(sync.sources) == {"regions", "warehouses", "donors", "charities", "food_categories"}
    assert len(FOODBRIDGE_EMBEDDING_SOURCES) == 5


def test_source_ids_are_namespaced_and_text_is_composed(tmp_path):
    outbox = EmbeddingOutbox(str(tmp_path / "outbox.sqlite3"))
    sync = build_foodbridge_embedding_sync(FakeEngine(), outbox)
    sync.record_inserted_or_updated("donors", {
        "donor_id": 1, "region_id": 2, "name": "Green Farm", "donor_type": "Farm"
    })
    event = outbox.pending()[0]
    assert event["source_id"] == "donors:1"
    assert event["text"] == "name: Green Farm. donor type: Farm"


def test_missing_schema_column_is_rejected(tmp_path):
    engine = FakeEngine()
    del engine.tables["donors"]
    try:
        build_foodbridge_embedding_sync(engine, EmbeddingOutbox(str(tmp_path / "q.db")))
    except ValueError as exc:
        assert "missing table 'donors'" in str(exc)
    else:
        raise AssertionError("strict configuration should reject missing source tables")

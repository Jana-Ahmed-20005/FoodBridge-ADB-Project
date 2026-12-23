import pytest

from engine.api import Database
from engine.integration.vectorized_select import VectorizedSelectAdapter
from engine.query.executor import DatabaseEngine
from engine.storage.record import Column, ColumnType, Schema


@pytest.fixture
def setup_db(tmp_path):
    engine = DatabaseEngine(data_dir=str(tmp_path / "db"))
    schema = Schema([
        Column("id", ColumnType.INT, False),
        Column("price", ColumnType.FLOAT, False),
        Column("category", ColumnType.VARCHAR, False),
        Column("stock", ColumnType.INT, False),
    ])
    table = engine.create_table("items", schema)
    db = Database(engine)
    for row in [
        {"id": 1, "price": 10.0, "category": "fruit", "stock": 0},
        {"id": 2, "price": 20.0, "category": "vegetable", "stock": 5},
        {"id": 3, "price": 20.0, "category": "fruit", "stock": 10},
        {"id": 4, "price": 30.0, "category": "dairy", "stock": 2},
        {"id": 5, "price": 40.0, "category": "fruit", "stock": 8},
    ]:
        db.insert("items", **row)
    yield engine, db, table
    engine.close()


def test_scan_only_matches_standard_select(setup_db):
    _, db, table = setup_db
    adapter = VectorizedSelectAdapter(batch_size=2)
    assert adapter.can_execute(table)
    assert adapter.execute(table) == db.select("items")


def test_filtered_and_projected_results_match_standard_select(setup_db):
    _, db, table = setup_db
    adapter = VectorizedSelectAdapter(batch_size=2)
    filters = {"price": (">=", 20.0), "stock": ("<", 10)}
    projections = ["id", "category"]
    assert adapter.can_execute(table, filters, projections)
    assert adapter.execute(table, filters, projections) == db.select(
        "items", filters=filters, columns=projections
    )


def test_multiple_predicates_between_and_boundary_values(setup_db):
    _, db, table = setup_db
    adapter = VectorizedSelectAdapter(batch_size=3)
    filters = {"price": ("between", [20.0, 30.0]), "stock": (">=", 2)}
    assert adapter.execute(table, filters, ["id", "price"]) == db.select(
        "items", filters=filters, columns=["id", "price"]
    )
    # BETWEEN is inclusive at both ends.
    assert [r["id"] for r in adapter.execute(table, {"price": ("between", (20.0, 30.0))}, ["id"])] == [2, 3, 4]


def test_empty_result_and_empty_table(setup_db, tmp_path):
    engine, _, table = setup_db
    adapter = VectorizedSelectAdapter(batch_size=2)
    assert adapter.execute(table, {"price": (">", 1000)}) == []

    empty = engine.create_table("empty_items", table.schema)
    assert adapter.can_execute(empty)
    assert adapter.execute(empty) == []
    assert adapter.execute(empty, projections=["id", "category"]) == []


def test_unsupported_filters_are_rejected_for_fallback(setup_db):
    _, _, table = setup_db
    adapter = VectorizedSelectAdapter()
    assert not adapter.can_execute(table, {"id": ("in", [1, 2])})
    assert not adapter.can_execute(table, {"stock": ("is_null", True)})
    assert not adapter.can_execute(table, {"id": ("between", [1])})
    assert not adapter.can_execute(table, lambda row: row["id"] == 1)
    with pytest.raises(ValueError, match="not supported"):
        adapter.execute(table, {"id": ("in", [1, 2])})


def test_missing_filter_or_projection_column_is_rejected(setup_db):
    _, _, table = setup_db
    adapter = VectorizedSelectAdapter()
    assert not adapter.can_execute(table, {"missing": 1})
    assert not adapter.can_execute(table, projections=["missing"])
    with pytest.raises(ValueError, match="not supported"):
        adapter.execute(table, projections=["missing"])


def test_empty_projection_returns_empty_dict_per_matching_row(setup_db):
    _, _, table = setup_db
    adapter = VectorizedSelectAdapter(batch_size=2)
    assert adapter.execute(table, {"id": ("<=", 2)}, projections=[]) == [{}, {}]


def test_invalid_batch_size_is_rejected():
    with pytest.raises(ValueError, match="batch_size"):
        VectorizedSelectAdapter(batch_size=0)

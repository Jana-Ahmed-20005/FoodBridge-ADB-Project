import pytest
from engine.api import Database
from engine.query.executor import DatabaseEngine


def test_orm_api_insert_filter_projection_and_order(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        db.insert("regions", region_id=2, name="Giza")
        db.insert("regions", region_id=1, name="Cairo")
        rows = db.table("regions").filter(region_id=(">=", 1)).values("name").order_by("name").all()
        assert rows == [{"name": "Cairo"}, {"name": "Giza"}]
        assert db.table("regions").filter(name="Giza").first()["region_id"] == 2


def test_structured_values_are_not_sql(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        payload = "x' OR 1=1 --"
        db.insert("regions", region_id=1, name=payload)
        assert db.table("regions").filter(name=payload).count() == 1
        assert db.table("regions").filter(name="Cairo").count() == 0


def test_api_rejects_bad_identifiers_and_columns(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        with pytest.raises(ValueError): db.table("regions; DROP TABLE regions")
        with pytest.raises(ValueError): db.select("regions", columns=["name;--"])


def test_api_update_delete_unindexed_row_table(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        db.insert("regions", region_id=1, name="Cairo")
        assert db.update("regions", {"region_id": 1}, name="New Cairo") == 1
        assert db.table("regions").filter(name="New Cairo").count() == 1
        assert db.delete("regions", {"region_id": 1}) == 1
        assert db.table("regions").count() == 0


def test_api_select_supports_column_layout(tmp_path):
    from engine.storage.record import Schema, Column, ColumnType
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        schema = Schema([Column("id", ColumnType.INT, False), Column("label", ColumnType.VARCHAR, False)])
        engine.create_table("column_demo", schema, layout="column")
        db = Database(engine)
        db.insert("column_demo", id=7, label="sample")
        assert db.table("column_demo").filter(id=7).all() == [{"id": 7, "label": "sample"}]

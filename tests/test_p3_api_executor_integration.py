import pytest

from engine.api import Database
from engine.query.executor import DatabaseEngine


def test_api_select_uses_optimizer_executor(tmp_path, monkeypatch):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        db.insert("regions", region_id=1, name="Cairo")
        db.insert("regions", region_id=2, name="Giza")

        calls = []
        original = engine.execute_select_statement

        def tracked(stmt):
            calls.append(stmt)
            return original(stmt)

        monkeypatch.setattr(engine, "execute_select_statement", tracked)
        rows = db.table("regions").filter(region_id=(">=", 1)).values(
            "name"
        ).order_by("name").limit(1).all()

        assert rows == [{"name": "Cairo"}]
        assert len(calls) == 1
        assert calls[0].table == "regions"
        assert calls[0].columns == ["name"]
        assert calls[0].predicates[0].op == ">="


def test_api_in_and_is_null_residual_filters(tmp_path):
    from engine.storage.record import Column, ColumnType, Schema

    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        schema = Schema([
            Column("id", ColumnType.INT, False),
            Column("label", ColumnType.VARCHAR, True),
        ])
        engine.create_table("demo", schema)
        db = Database(engine)
        db.insert("demo", id=1, label="Cairo")
        db.insert("demo", id=2, label=None)
        db.insert("demo", id=3, label="Giza")

        assert db.table("demo").filter(id=("in", [1, 3])).count() == 2
        assert db.table("demo").filter(label=("is_null", True)).all() == [
            {"id": 2, "label": None}
        ]


def test_api_invalid_filter_operator_and_values(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        with pytest.raises(ValueError, match="Unsupported filter operator"):
            db.select("regions", filters={"region_id": ("LIKE", "1")})
        with pytest.raises(ValueError, match="between expects"):
            db.select("regions", filters={"region_id": ("between", [1])})



def test_api_column_layout_runs_through_optimizer(tmp_path):
    from engine.storage.record import Column, ColumnType, Schema

    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        schema = Schema([
            Column("id", ColumnType.INT, False),
            Column("label", ColumnType.VARCHAR, False),
        ])
        engine.create_table("column_demo", schema, layout="column")
        db = Database(engine)
        db.insert("column_demo", id=7, label="sample")
        db.insert("column_demo", id=8, label="other")
        assert db.table("column_demo").filter(id=7).all() == [
            {"id": 7, "label": "sample"}
        ]



def test_order_by_column_can_be_omitted_from_projection(tmp_path):
    with DatabaseEngine(data_dir=str(tmp_path / "db")) as engine:
        engine.init_foodbridge_schema()
        db = Database(engine)
        db.insert("regions", region_id=2, name="Giza")
        db.insert("regions", region_id=1, name="Cairo")
        assert db.table("regions").values("name").order_by(
            "region_id"
        ).all() == [{"name": "Cairo"}, {"name": "Giza"}]

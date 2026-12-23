"""Equivalence tests comparing row-based and vectorized SELECT execution."""
from engine.query.executor import DatabaseEngine
from engine.query.parser import Predicate, SelectStmt
from engine.storage.record import Column, ColumnType, Schema


def _seed_engine(tmp_path):
    eng = DatabaseEngine(data_dir=str(tmp_path))
    schema = Schema([
        Column("id", ColumnType.INT),
        Column("region", ColumnType.VARCHAR),
        Column("qty", ColumnType.INT),
    ])
    eng.create_table("donations", schema)
    for i in range(50):
        eng.insert_record("donations", {
            "id": i,
            "region": "Cairo" if i % 2 == 0 else "Giza",
            "qty": (i * 7) % 100,
        })
    return eng


def test_vectorized_matches_row_based_select(tmp_path):
    eng = _seed_engine(tmp_path)
    try:
        stmt = SelectStmt(
            table="donations",
            columns=["id", "qty"],
            predicates=[
                Predicate(column="region", op="=", value="Cairo"),
                Predicate(column="qty", op=">=", value=50),
            ],
        )
        # Force vectorized path via default engine
        vec_res = eng.execute_select_statement(stmt)

        # Force row-based fallback by disabling the adapter on the optimizer
        eng.optimizer.vectorized_adapter = None
        row_res = eng.execute_select_statement(stmt)

        assert vec_res.rows == row_res.rows
        assert len(vec_res.rows) > 0
    finally:
        eng.close()


def test_duplicate_column_predicate_falls_back_cleanly(tmp_path):
    eng = _seed_engine(tmp_path)
    try:
        stmt = SelectStmt(
            table="donations",
            columns=["id"],
            predicates=[
                Predicate(column="qty", op=">=", value=20),
                Predicate(column="qty", op="<=", value=60),
            ],
        )
        res = eng.execute_select_statement(stmt)
        assert len(res.rows) > 0
        assert all(isinstance(r["id"], int) for r in res.rows)
    finally:
        eng.close()

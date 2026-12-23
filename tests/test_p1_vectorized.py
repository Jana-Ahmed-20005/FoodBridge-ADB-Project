import pytest
from engine.query.vectorized import RecordBatch, batch_scan, vector_filter, vector_project
from engine.query.operators import VectorizedPipeline

class FakeTable:
    def __init__(self, rows): self.rows = rows
    def scan(self, columns=None):
        for row in self.rows:
            yield {k: row[k] for k in columns} if columns else dict(row)

@pytest.fixture
def rows():
    return [{"id": i, "price": float(i * 10), "name": f"item-{i}"} for i in range(11)]

def test_batch_shape_and_round_trip(rows):
    batch = RecordBatch.from_rows(rows[:4])
    assert len(batch) == 4
    assert batch.to_rows() == rows[:4]
    with pytest.raises(ValueError): RecordBatch({"a": [1], "b": [1, 2]})

def test_batch_scan_batches_and_preserves_all_rows(rows):
    batches = list(batch_scan(FakeTable(rows), batch_size=4))
    assert [len(b) for b in batches] == [4, 4, 3]
    assert [r for b in batches for r in b.to_rows()] == rows

def test_filter_comparisons_and_nulls():
    b = RecordBatch({"x": [None, 1, 2, 3]})
    assert vector_filter(b, column="x", op=">=", value=2).columns["x"] == [2, 3]
    assert vector_filter(b, column="x", op="IS NULL").columns["x"] == [None]
    assert vector_filter(b, column="x", op="!=", value=2).columns["x"] == [1, 3]
    assert vector_filter(b, column="x", op="=", value=None).columns["x"] == []
    assert vector_filter(b, column="x", op="BETWEEN", value=(1, 2)).columns["x"] == [1, 2]

def test_filter_callable_and_projection():
    b = RecordBatch.from_rows([{"a": 1, "b": 5}, {"a": 2, "b": 6}])
    filtered = vector_filter(b, lambda row: row["b"] > 5)
    assert vector_project(filtered, ["a"]).to_rows() == [{"a": 2}]

def test_invalid_masks_and_projection():
    b = RecordBatch({"a": [1, 2]})
    with pytest.raises(ValueError): b.filter([True])
    with pytest.raises(KeyError): b.select(["missing"])

def test_pipeline_matches_record_by_record_results(rows):
    expected = [{"id": r["id"], "name": r["name"]} for r in rows if r["price"] > 50]
    actual = list(VectorizedPipeline(FakeTable(rows), batch_size=3,
        filter_column="price", filter_op=">", filter_value=50,
        projection=["id", "name"]).execute())
    assert actual == expected

def test_empty_scan_and_bad_batch_size():
    class Empty(FakeTable):
        def __init__(self): self.schema = type("S", (), {"column_names": lambda self: ["id"]})()
        def scan(self, columns=None): return iter(())
    batches = list(batch_scan(Empty(), 2))
    assert len(batches) == 1 and batches[0].columns == {"id": []}
    with pytest.raises(ValueError): list(batch_scan(FakeTable([]), 0))

"""Tests for SQL tokenizer and recursive-descent parser (M2)."""
import pytest

from engine.query.parser import CreateIndexStmt, InsertStmt, SelectStmt, parse_sql
from engine.query.tokenizer import QuerySyntaxError, TokenType, tokenize


def test_tokenize_literals_and_operators():
    toks = tokenize("SELECT * FROM donations WHERE donation_id = 42 AND temp_c <= -18.5;")
    types = [t.type for t in toks]
    assert types[0] == TokenType.KEYWORD
    assert TokenType.STAR in types
    assert TokenType.INT in types
    assert TokenType.FLOAT in types
    assert toks[-1].type == TokenType.EOF


def test_parse_select_equality_and_between():
    stmt = parse_sql(
        "SELECT donation_id, original_kg FROM donations "
        "WHERE category_id = 3 AND expires_at BETWEEN '2026-11-20 18:00:00' AND '2026-11-20 21:00:00';"
    )
    assert isinstance(stmt, SelectStmt)
    assert stmt.table == "donations"
    assert stmt.columns == ["donation_id", "original_kg"]
    assert len(stmt.predicates) == 2
    assert stmt.predicates[0].column == "category_id"
    assert stmt.predicates[0].op == "="
    assert stmt.predicates[0].value == 3
    assert stmt.predicates[1].op == "BETWEEN"
    assert stmt.predicates[1].value == ("2026-11-20 18:00:00", "2026-11-20 21:00:00")


def test_parse_insert_and_create_index():
    ins = parse_sql("INSERT INTO regions VALUES (1, 'Cairo')")
    assert isinstance(ins, InsertStmt)
    assert ins.table == "regions"
    assert ins.values == [1, "Cairo"]

    idx = parse_sql("CREATE INDEX idx_expiry ON donations (expires_at) USING BPLUS")
    assert isinstance(idx, CreateIndexStmt)
    assert idx.index_name == "idx_expiry"
    assert idx.table == "donations"
    assert idx.columns == ["expires_at"]
    assert idx.kind == "bplus"


@pytest.mark.parametrize("bad_sql", [
    "",
    "DROP TABLE donations",
    "SELECT * FROM donations; DROP TABLE donations;",
    "SELECT * FROM donations WHERE name = 'unterminated",
    "SELECT * FROM donations WHERE id = 1 OR 1=1",
    "INSERT INTO donations VALUES (1, __import__('os'))",
    "CREATE INDEX idx ON donations () USING BPLUS",
])
def test_rejects_malformed_and_injection_inputs(bad_sql):
    with pytest.raises(QuerySyntaxError):
        parse_sql(bad_sql)

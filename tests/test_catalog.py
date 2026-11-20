"""Tests for persistent table and index metadata."""
import json
import pytest
from engine.catalog import Catalog
from engine.storage.record import Schema, Column, ColumnType


@pytest.fixture
def catalog_schema():
    return Schema([
        Column("donation_id", ColumnType.INT, False),
        Column("category", ColumnType.VARCHAR),
        Column("quantity_kg", ColumnType.FLOAT),
    ])


def test_create_and_reopen_table_definition(tmp_path, catalog_schema):
    catalog = Catalog(str(tmp_path))
    catalog.create_table("donations", catalog_schema, "row")
    reopened = Catalog(str(tmp_path))
    info = reopened.get_table("donations")
    assert info["layout"] == "row"
    assert info["schema"].column_names() == ["donation_id", "category", "quantity_kg"]
    assert [c.type for c in info["schema"].columns] == [
        ColumnType.INT, ColumnType.VARCHAR, ColumnType.FLOAT
    ]


def test_create_and_reopen_index_definition(tmp_path, catalog_schema):
    catalog = Catalog(str(tmp_path))
    catalog.create_table("donations", catalog_schema)
    catalog.create_index("idx_donation_category", "donations", ["category"], "bplus")
    reopened = Catalog(str(tmp_path))
    assert reopened.indexes["idx_donation_category"] == {
        "table": "donations", "columns": ["category"], "kind": "bplus"
    }


def test_duplicate_table_and_index_are_rejected(tmp_path, catalog_schema):
    catalog = Catalog(str(tmp_path))
    catalog.create_table("donations", catalog_schema)
    with pytest.raises(ValueError, match="already exists"):
        catalog.create_table("donations", catalog_schema)
    catalog.create_index("idx1", "donations", "donation_id", "bplus")
    with pytest.raises(ValueError, match="already exists"):
        catalog.create_index("idx1", "donations", "donation_id", "bplus")


def test_invalid_table_layout_and_identifiers_are_rejected(tmp_path, catalog_schema):
    catalog = Catalog(str(tmp_path))
    with pytest.raises(ValueError):
        catalog.create_table("../donations", catalog_schema)
    with pytest.raises(ValueError, match="layout"):
        catalog.create_table("donations", catalog_schema, "invalid")


def test_index_requires_existing_table_columns_and_valid_kind(tmp_path, catalog_schema):
    catalog = Catalog(str(tmp_path))
    with pytest.raises(KeyError):
        catalog.create_index("idx", "missing", "donation_id", "bplus")
    catalog.create_table("donations", catalog_schema)
    with pytest.raises(ValueError):
        catalog.create_index("idx_bad_col", "donations", "missing", "bplus")
    with pytest.raises(ValueError):
        catalog.create_index("idx_bad_kind", "donations", "donation_id", "hash")


def test_catalog_file_is_valid_json_and_contains_metadata(tmp_path, catalog_schema):
    catalog = Catalog(str(tmp_path))
    catalog.create_table("donations", catalog_schema, "column")
    with open(tmp_path / "catalog.json", encoding="utf8") as file:
        data = json.load(file)
    assert data["tables"]["donations"]["layout"] == "column"

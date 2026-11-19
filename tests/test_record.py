"""Tests for record serialization and deserialization (P1)."""

import math
import struct

import pytest

from engine.storage.record import (
    Column,
    ColumnType,
    Schema,
    serialize,
    deserialize,
)


def make_schema():
    return Schema([
        Column("id", ColumnType.INT, nullable=False),
        Column("name", ColumnType.VARCHAR),
        Column("price", ColumnType.FLOAT),
        Column("active", ColumnType.BOOL),
    ])


def test_serialize_and_deserialize_all_types():
    schema = make_schema()
    values = {"id": 10, "name": "Rice", "price": 25.5, "active": True}

    assert deserialize(schema, serialize(schema, values)) == values


def test_roundtrip_with_null_values():
    schema = make_schema()
    values = {"id": 7, "name": None, "price": None, "active": False}

    assert deserialize(schema, serialize(schema, values)) == values


def test_roundtrip_with_all_nullable_columns_null():
    schema = Schema([
        Column("a", ColumnType.INT),
        Column("b", ColumnType.FLOAT),
        Column("c", ColumnType.BOOL),
        Column("d", ColumnType.VARCHAR),
    ])
    values = {"a": None, "b": None, "c": None, "d": None}

    assert deserialize(schema, serialize(schema, values)) == values


def test_null_varchar_between_non_null_varchars():
    schema = Schema([
        Column("a", ColumnType.VARCHAR),
        Column("b", ColumnType.VARCHAR),
        Column("c", ColumnType.VARCHAR),
    ])
    values = {"a": "first", "b": None, "c": "third"}

    assert deserialize(schema, serialize(schema, values)) == values


def test_more_than_eight_columns_use_multiple_bitmap_bytes():
    schema = Schema([Column(f"c{i}", ColumnType.INT) for i in range(20)])
    values = {f"c{i}": (None if i % 3 == 0 else i) for i in range(20)}

    data = serialize(schema, values)

    assert len(data) == 3 + 20 * 8  # 3 bitmap bytes
    assert deserialize(schema, data) == values


def test_roundtrip_with_empty_varchar():
    schema = Schema([Column("name", ColumnType.VARCHAR)])
    values = {"name": ""}

    assert deserialize(schema, serialize(schema, values)) == values


def test_empty_string_is_not_null():
    schema = Schema([Column("name", ColumnType.VARCHAR)])

    assert deserialize(schema, serialize(schema, {"name": ""}))["name"] == ""
    assert deserialize(schema, serialize(schema, {"name": None}))["name"] is None


def test_roundtrip_with_unicode_varchar():
    schema = Schema([Column("name", ColumnType.VARCHAR)])
    values = {"name": "أرز 🍚"}

    assert deserialize(schema, serialize(schema, values)) == values


def test_roundtrip_with_negative_int_and_float():
    schema = Schema([
        Column("quantity", ColumnType.INT),
        Column("temperature", ColumnType.FLOAT),
    ])
    values = {"quantity": -12, "temperature": -3.75}

    assert deserialize(schema, serialize(schema, values)) == values


def test_int64_boundaries():
    schema = Schema([Column("v", ColumnType.INT)])

    for v in (-(2**63), 2**63 - 1, 0):
        assert deserialize(schema, serialize(schema, {"v": v})) == {"v": v}


def test_float_special_values():
    schema = Schema([Column("v", ColumnType.FLOAT)])

    assert deserialize(schema, serialize(schema, {"v": math.inf}))["v"] == math.inf
    assert deserialize(schema, serialize(schema, {"v": -math.inf}))["v"] == -math.inf
    assert math.isnan(deserialize(schema, serialize(schema, {"v": math.nan}))["v"])


def test_int_is_accepted_for_float_column():
    schema = Schema([Column("v", ColumnType.FLOAT)])

    assert deserialize(schema, serialize(schema, {"v": 3}))["v"] == 3.0


def test_roundtrip_with_multiple_varchar_columns():
    schema = Schema([
        Column("first", ColumnType.VARCHAR),
        Column("second", ColumnType.VARCHAR),
    ])
    values = {"first": "Food", "second": "Bridge"}

    assert deserialize(schema, serialize(schema, values)) == values


def test_max_length_varchar():
    schema = Schema([Column("name", ColumnType.VARCHAR)])
    values = {"name": "x" * 65535}

    assert deserialize(schema, serialize(schema, values)) == values


def test_roundtrip_with_no_columns():
    schema = Schema([])

    assert deserialize(schema, serialize(schema, {})) == {}


def test_deserialize_accepts_bytearray():
    schema = make_schema()
    values = {"id": 1, "name": "Milk", "price": 1.5, "active": True}

    data = bytearray(serialize(schema, values))

    assert deserialize(schema, data) == values


def test_serialize_is_deterministic_and_ignores_dict_order():
    schema = make_schema()
    a = {"id": 1, "name": "x", "price": 2.0, "active": True}
    b = {"active": True, "price": 2.0, "name": "x", "id": 1}

    assert serialize(schema, a) == serialize(schema, b)


def test_missing_value_is_rejected():
    schema = Schema([
        Column("id", ColumnType.INT),
        Column("name", ColumnType.VARCHAR),
    ])

    with pytest.raises(ValueError):
        serialize(schema, {"id": 1})


def test_extra_value_is_rejected():
    schema = Schema([Column("id", ColumnType.INT)])

    with pytest.raises(ValueError):
        serialize(schema, {"id": 1, "unknown": "value"})


def test_duplicate_column_names_are_rejected():
    with pytest.raises(ValueError):
        Schema([Column("id", ColumnType.INT), Column("id", ColumnType.FLOAT)])


def test_null_in_non_nullable_column_is_rejected():
    schema = Schema([Column("id", ColumnType.INT, nullable=False)])

    with pytest.raises(ValueError):
        serialize(schema, {"id": None})


def test_non_nullable_null_bit_in_data_is_rejected():
    schema = Schema([Column("id", ColumnType.INT, nullable=False)])
    data = b"\x01" + bytes(8)  # null bit set for a NOT NULL column

    with pytest.raises(ValueError):
        deserialize(schema, data)


@pytest.mark.parametrize(
    "column_type,value",
    [
        (ColumnType.INT, "10"),
        (ColumnType.INT, True),
        (ColumnType.INT, 1.5),
        (ColumnType.FLOAT, "2.5"),
        (ColumnType.FLOAT, True),
        (ColumnType.BOOL, 1),
        (ColumnType.BOOL, "true"),
        (ColumnType.VARCHAR, 123),
        (ColumnType.VARCHAR, b"bytes"),
    ],
)
def test_invalid_value_type_is_rejected(column_type, value):
    schema = Schema([Column("value", column_type)])

    with pytest.raises((TypeError, ValueError)):
        serialize(schema, {"value": value})


@pytest.mark.parametrize("value", [2**63, -(2**63) - 1])
def test_int_out_of_range_is_rejected(value):
    schema = Schema([Column("id", ColumnType.INT)])

    with pytest.raises((OverflowError, ValueError, struct.error)):
        serialize(schema, {"id": value})


def test_float_too_large_is_rejected():
    schema = Schema([Column("v", ColumnType.FLOAT)])

    with pytest.raises(ValueError):
        serialize(schema, {"v": 10**400})


def test_varchar_too_long_is_rejected():
    schema = Schema([Column("name", ColumnType.VARCHAR)])

    with pytest.raises((ValueError, OverflowError)):
        serialize(schema, {"name": "x" * 65536})


def test_varchar_limit_counts_bytes_not_characters():
    schema = Schema([Column("name", ColumnType.VARCHAR)])

    # 40,000 two-byte characters = 80,000 bytes.
    with pytest.raises(ValueError):
        serialize(schema, {"name": "أ" * 40000})


def test_truncated_data_is_rejected():
    schema = Schema([Column("id", ColumnType.INT)])
    data = serialize(schema, {"id": 5})

    with pytest.raises(ValueError):
        deserialize(schema, data[:-1])


def test_empty_data_is_rejected():
    schema = Schema([Column("id", ColumnType.INT)])

    with pytest.raises(ValueError):
        deserialize(schema, b"")


def test_truncated_varchar_is_rejected():
    schema = Schema([Column("name", ColumnType.VARCHAR)])
    data = serialize(schema, {"name": "Rice"})

    with pytest.raises(ValueError):
        deserialize(schema, data[:-1])


def test_extra_trailing_data_is_rejected():
    schema = Schema([Column("id", ColumnType.INT)])
    data = serialize(schema, {"id": 5})

    with pytest.raises(ValueError):
        deserialize(schema, data + b"extra")


def test_invalid_utf8_is_rejected():
    schema = Schema([Column("name", ColumnType.VARCHAR)])
    # bitmap, VARCHAR length = 1, invalid UTF-8 payload.
    data = b"\x00\x01\x00\xff"

    with pytest.raises((ValueError, UnicodeDecodeError)):
        deserialize(schema, data)


def test_invalid_bool_byte_is_rejected():
    schema = Schema([Column("flag", ColumnType.BOOL)])

    with pytest.raises(ValueError):
        deserialize(schema, b"\x00\x02")


def test_boolean_encoding_roundtrip_for_false_and_true():
    schema = Schema([Column("flag", ColumnType.BOOL)])

    assert deserialize(schema, serialize(schema, {"flag": False})) == {"flag": False}
    assert deserialize(schema, serialize(schema, {"flag": True})) == {"flag": True}


def test_record_fits_in_page():
    """A typical FoodBridge row must fit into a slotted page."""
    from engine.storage.page import Page

    schema = Schema([
        Column("donation_id", ColumnType.VARCHAR, nullable=False),
        Column("quantity_kg", ColumnType.FLOAT),
        Column("status", ColumnType.VARCHAR),
    ])
    values = {"donation_id": "DON-10231", "quantity_kg": 12.5, "status": "available"}

    page = Page(1)
    slot = page.insert_record(serialize(schema, values))

    assert deserialize(schema, page.get_record(slot)) == values

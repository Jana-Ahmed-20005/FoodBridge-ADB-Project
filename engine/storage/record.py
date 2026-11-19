"""Schema and record serialization. Owner: P1

Record layout:
null bitmap | fixed-size columns | variable-size columns

INT = 8 bytes
FLOAT = 8 bytes
BOOL = 1 byte
VARCHAR = 2-byte length + UTF-8 bytes

NULL handling: the bit for the column is set in the bitmap. Fixed-size columns
still occupy their slot (zero placeholder) so offsets stay constant; a NULL
VARCHAR writes nothing in the variable section.
"""

import struct
from dataclasses import dataclass
from enum import Enum


class ColumnType(Enum):
    INT = "INT"
    FLOAT = "FLOAT"
    BOOL = "BOOL"
    VARCHAR = "VARCHAR"


@dataclass
class Column:
    name: str
    type: ColumnType
    nullable: bool = True


@dataclass
class Schema:
    columns: list[Column]

    def __post_init__(self):
        # Validate once at creation instead of on every serialize/deserialize.
        names = [c.name for c in self.columns]

        if len(names) != len(set(names)):
            raise ValueError("Duplicate column names are not allowed")

    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


def serialize(schema: Schema, values: dict) -> bytes:
    """Serialize a record dictionary into bytes."""

    if not isinstance(schema, Schema):
        raise TypeError("schema must be a Schema object")

    if not isinstance(values, dict):
        raise TypeError("values must be a dictionary")

    columns = schema.columns

    # Every column must have a value, and no unknown keys are allowed.
    for column in columns:
        if column.name not in values:
            raise ValueError(f"Missing value for column: {column.name}")

    if len(values) != len(columns):
        known = set(schema.column_names())
        extra = sorted(str(k) for k in values if k not in known)
        raise ValueError(f"Unknown columns: {extra}")

    bitmap_size = (len(columns) + 7) // 8
    null_bitmap = bytearray(bitmap_size)

    fixed_data = bytearray()
    variable_data = bytearray()

    for index, column in enumerate(columns):

        value = values[column.name]

        # NULL values.
        if value is None:

            if not column.nullable:
                raise ValueError(f"Column '{column.name}' cannot be NULL")

            null_bitmap[index // 8] |= (1 << (index % 8))

            if column.type == ColumnType.INT:
                fixed_data.extend(struct.pack("<q", 0))
            elif column.type == ColumnType.FLOAT:
                fixed_data.extend(struct.pack("<d", 0.0))
            elif column.type == ColumnType.BOOL:
                fixed_data.extend(struct.pack("<?", False))

            continue

        # Non-NULL values.
        if column.type == ColumnType.INT:

            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"Column '{column.name}' must be an integer")

            try:
                fixed_data.extend(struct.pack("<q", value))
            except struct.error as error:
                raise ValueError(
                    f"Integer value out of range for '{column.name}'"
                ) from error

        elif column.type == ColumnType.FLOAT:

            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"Column '{column.name}' must be a number")

            try:
                fixed_data.extend(struct.pack("<d", float(value)))
            except (struct.error, OverflowError) as error:
                raise ValueError(
                    f"Invalid float value for '{column.name}'"
                ) from error

        elif column.type == ColumnType.BOOL:

            if not isinstance(value, bool):
                raise TypeError(f"Column '{column.name}' must be a boolean")

            fixed_data.extend(struct.pack("<?", value))

        elif column.type == ColumnType.VARCHAR:

            if not isinstance(value, str):
                raise TypeError(f"Column '{column.name}' must be a string")

            encoded_value = value.encode("utf-8")

            if len(encoded_value) > 65535:
                raise ValueError(
                    f"VARCHAR value is too long for '{column.name}'"
                )

            variable_data.extend(struct.pack("<H", len(encoded_value)))
            variable_data.extend(encoded_value)

        else:
            raise ValueError(f"Unsupported column type: {column.type}")

    return bytes(null_bitmap + fixed_data + variable_data)


def deserialize(schema: Schema, data: bytes) -> dict:
    """Deserialize bytes into a record dictionary."""

    if not isinstance(schema, Schema):
        raise TypeError("schema must be a Schema object")

    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("data must be bytes or bytearray")

    data = bytes(data)

    columns = schema.columns

    bitmap_size = (len(columns) + 7) // 8

    if len(data) < bitmap_size:
        raise ValueError("Record data is too short")

    null_bitmap = data[:bitmap_size]

    # Size of the fixed section.
    fixed_size = 0

    for column in columns:
        if column.type in (ColumnType.INT, ColumnType.FLOAT):
            fixed_size += 8
        elif column.type == ColumnType.BOOL:
            fixed_size += 1
        elif column.type == ColumnType.VARCHAR:
            pass
        else:
            raise ValueError(f"Unsupported column type: {column.type}")

    if len(data) < bitmap_size + fixed_size:
        raise ValueError("Record data is incomplete")

    fixed_offset = bitmap_size
    variable_offset = bitmap_size + fixed_size

    result = {}

    for index, column in enumerate(columns):

        is_null = bool(null_bitmap[index // 8] & (1 << (index % 8)))

        if column.type == ColumnType.INT:
            value = struct.unpack_from("<q", data, fixed_offset)[0]
            fixed_offset += 8

        elif column.type == ColumnType.FLOAT:
            value = struct.unpack_from("<d", data, fixed_offset)[0]
            fixed_offset += 8

        elif column.type == ColumnType.BOOL:
            raw_value = data[fixed_offset]

            if raw_value not in (0, 1):
                raise ValueError("Invalid BOOL value")

            value = bool(raw_value)
            fixed_offset += 1

        else:  # VARCHAR
            value = None

        if is_null:

            if not column.nullable:
                raise ValueError(f"Column '{column.name}' cannot be NULL")

            result[column.name] = None
            continue

        if column.type == ColumnType.VARCHAR:

            if variable_offset + 2 > len(data):
                raise ValueError("Missing VARCHAR length")

            length = struct.unpack_from("<H", data, variable_offset)[0]
            variable_offset += 2

            end_offset = variable_offset + length

            if end_offset > len(data):
                raise ValueError("Incomplete VARCHAR value")

            try:
                value = data[variable_offset:end_offset].decode("utf-8")
            except UnicodeDecodeError as error:
                raise ValueError("Invalid UTF-8 in VARCHAR value") from error

            variable_offset = end_offset

        result[column.name] = value

    if variable_offset != len(data):
        raise ValueError("Record contains unexpected extra bytes")

    return result

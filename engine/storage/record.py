"""Schema and record serialization.  Owner: P1

Record = null bitmap | fixed-size columns | variable-size columns
INT = 8 B, FLOAT = 8 B, BOOL = 1 B, VARCHAR = 2 B length + bytes
"""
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

    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


def serialize(schema: Schema, values: dict) -> bytes:
    raise NotImplementedError


def deserialize(schema: Schema, data: bytes) -> dict:
    raise NotImplementedError

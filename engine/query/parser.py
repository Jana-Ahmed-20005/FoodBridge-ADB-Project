"""Parser producing statement objects.  Owner: P4

Supported (M2):
  INSERT INTO t VALUES (...)
  SELECT cols FROM t WHERE col = v [AND ...]
  SELECT cols FROM t WHERE col BETWEEN a AND b
  CREATE INDEX name ON t (col) USING BPLUS | LSM | AUTO
"""
from dataclasses import dataclass, field
from .tokenizer import Token


@dataclass
class Condition:
    column: str
    op: str            # '=' or 'BETWEEN'
    values: list


@dataclass
class SelectStmt:
    table: str
    columns: list[str]
    where: list[Condition] = field(default_factory=list)


@dataclass
class InsertStmt:
    table: str
    values: list


@dataclass
class CreateIndexStmt:
    name: str
    table: str
    columns: list[str]
    kind: str          # 'bplus' | 'lsm' | 'auto'


class ParseError(Exception):
    pass


def parse(tokens: list[Token]):
    raise NotImplementedError

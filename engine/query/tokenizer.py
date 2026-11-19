"""Tokenizer for the SQL-like language. No eval, no naive splitting.  Owner: P4"""
from dataclasses import dataclass
from enum import Enum, auto


class TokenType(Enum):
    KEYWORD = auto()
    IDENT = auto()
    STRING = auto()
    NUMBER = auto()
    SYMBOL = auto()
    EOF = auto()


KEYWORDS = {"SELECT", "FROM", "WHERE", "AND", "BETWEEN", "INSERT", "INTO",
            "VALUES", "CREATE", "INDEX", "ON", "USING", "BPLUS", "LSM", "AUTO"}


@dataclass
class Token:
    type: TokenType
    value: str
    pos: int


def tokenize(text: str) -> list[Token]:
    raise NotImplementedError

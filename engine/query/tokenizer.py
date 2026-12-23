"""SQL-like tokenizer for FoodBridge DB (M2/M3).  Owner: P4"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto


class TokenType(Enum):
    KEYWORD = auto()
    IDENT = auto()
    INT = auto()
    FLOAT = auto()
    STRING = auto()
    STAR = auto()
    COMMA = auto()
    LPAREN = auto()
    RPAREN = auto()
    SEMI = auto()
    OP = auto()
    EOF = auto()


KEYWORDS = {
    "SELECT", "FROM", "WHERE", "AND", "BETWEEN",
    "INSERT", "INTO", "VALUES",
    "CREATE", "INDEX", "ON", "USING",
    "BPLUS", "LSM", "AUTO",
    "TRUE", "FALSE", "NULL", "EXPLAIN",
}


@dataclass(frozen=True)
class Token:
    type: TokenType
    value: object
    pos: int


class QuerySyntaxError(SyntaxError):
    """Raised on invalid lexical or grammatical query input."""


def tokenize(sql: str) -> list[Token]:
    if not isinstance(sql, str):
        raise QuerySyntaxError("Query must be a string")

    tokens: list[Token] = []
    n = len(sql)
    i = 0

    while i < n:
        ch = sql[i]

        if ch.isspace():
            i += 1
            continue

        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            continue

        if ch == "*":
            tokens.append(Token(TokenType.STAR, "*", i))
            i += 1
        elif ch == ",":
            tokens.append(Token(TokenType.COMMA, ",", i))
            i += 1
        elif ch == "(":
            tokens.append(Token(TokenType.LPAREN, "(", i))
            i += 1
        elif ch == ")":
            tokens.append(Token(TokenType.RPAREN, ")", i))
            i += 1
        elif ch == ";":
            tokens.append(Token(TokenType.SEMI, ";", i))
            i += 1
        elif ch in ("=", "<", ">", "!"):
            if i + 1 < n and sql[i : i + 2] in ("<=", ">=", "!=", "<>"):
                op = "!=" if sql[i : i + 2] == "<>" else sql[i : i + 2]
                tokens.append(Token(TokenType.OP, op, i))
                i += 2
            elif ch in ("=", "<", ">"):
                tokens.append(Token(TokenType.OP, ch, i))
                i += 1
            else:
                raise QuerySyntaxError(f"Unexpected character {ch!r} at position {i}")
        elif ch in ("'", '"'):
            quote = ch
            start = i
            i += 1
            chars: list[str] = []
            closed = False
            while i < n:
                c = sql[i]
                if c == "\\" and i + 1 < n:
                    chars.append(sql[i + 1])
                    i += 2
                elif c == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        chars.append(quote)
                        i += 2
                    else:
                        closed = True
                        i += 1
                        break
                else:
                    chars.append(c)
                    i += 1
            if not closed:
                raise QuerySyntaxError(f"Unterminated string literal starting at position {start}")
            tokens.append(Token(TokenType.STRING, "".join(chars), start))
        elif ch.isdigit() or (ch == "-" and i + 1 < n and sql[i + 1].isdigit()):
            start = i
            if ch == "-":
                i += 1
            has_dot = False
            while i < n and (sql[i].isdigit() or (sql[i] == "." and not has_dot)):
                if sql[i] == ".":
                    has_dot = True
                i += 1
            if i < n and (sql[i].isalpha() or sql[i] == "_"):
                raise QuerySyntaxError(f"Invalid numeric literal at position {start}")
            raw = sql[start:i]
            if has_dot:
                tokens.append(Token(TokenType.FLOAT, float(raw), start))
            else:
                tokens.append(Token(TokenType.INT, int(raw), start))
        elif ch.isalpha() or ch == "_":
            start = i
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            word = sql[start:i]
            upper = word.upper()
            if upper in KEYWORDS:
                tokens.append(Token(TokenType.KEYWORD, upper, start))
            else:
                tokens.append(Token(TokenType.IDENT, word, start))
        else:
            raise QuerySyntaxError(f"Unexpected character {ch!r} at position {i}")

    tokens.append(Token(TokenType.EOF, None, n))
    return tokens

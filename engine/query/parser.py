"""Recursive-descent SQL parser for FoodBridge DB (M2/M3).  Owner: P4

Supported M2 grammar:
  INSERT INTO <table> [(col1, col2, ...)] VALUES (val1, val2, ...)
  [EXPLAIN] SELECT (* | col1, col2, ...) FROM <table> [WHERE cond1 AND cond2 ...]
  CREATE INDEX <idx_name> ON <table> (col1, ...) [USING BPLUS | LSM | AUTO]
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .tokenizer import QuerySyntaxError, Token, TokenType, tokenize


@dataclass(frozen=True)
class Predicate:
    column: str
    op: str          # "=", "<", "<=", ">", ">=", "!=", "BETWEEN"
    value: object    # scalar for comparison ops, or (lo, hi) tuple for BETWEEN


@dataclass(frozen=True)
class SelectStmt:
    table: str
    columns: list[str] | None          # None means SELECT *
    predicates: list[Predicate] = field(default_factory=list)
    explain: bool = False


@dataclass(frozen=True)
class InsertStmt:
    table: str
    values: list[object]
    columns: list[str] | None = None


@dataclass(frozen=True)
class CreateIndexStmt:
    index_name: str
    table: str
    columns: list[str]
    kind: str = "auto"                 # "bplus", "lsm", or "auto"


Statement = SelectStmt | InsertStmt | CreateIndexStmt


class Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0

    def current(self) -> Token:
        return self.tokens[self.pos]

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        if self.pos < len(self.tokens) - 1:
            self.pos += 1
        return tok

    def match_keyword(self, kw: str) -> bool:
        tok = self.current()
        if tok.type == TokenType.KEYWORD and tok.value == kw:
            self.advance()
            return True
        return False

    def expect_keyword(self, kw: str) -> Token:
        tok = self.current()
        if tok.type == TokenType.KEYWORD and tok.value == kw:
            return self.advance()
        raise QuerySyntaxError(f"Expected keyword {kw}, got {tok.value!r} at pos {tok.pos}")

    def expect_type(self, ttype: TokenType) -> Token:
        tok = self.current()
        if tok.type == ttype:
            return self.advance()
        raise QuerySyntaxError(f"Expected {ttype.name}, got {tok.type.name} ({tok.value!r}) at pos {tok.pos}")

    def expect_ident(self) -> str:
        tok = self.current()
        if tok.type == TokenType.IDENT:
            self.advance()
            return str(tok.value)
        raise QuerySyntaxError(f"Expected identifier, got {tok.value!r} at pos {tok.pos}")

    def parse(self) -> Statement:
        explain = self.match_keyword("EXPLAIN")
        tok = self.current()
        if tok.type != TokenType.KEYWORD:
            raise QuerySyntaxError(f"Unexpected token {tok.value!r} at pos {tok.pos}")

        if tok.value == "SELECT":
            stmt = self._parse_select(explain=explain)
        elif tok.value == "INSERT":
            if explain:
                raise QuerySyntaxError("EXPLAIN is only supported for SELECT statements")
            stmt = self._parse_insert()
        elif tok.value == "CREATE":
            if explain:
                raise QuerySyntaxError("EXPLAIN is only supported for SELECT statements")
            stmt = self._parse_create_index()
        else:
            raise QuerySyntaxError(f"Unsupported statement starting with {tok.value!r}")

        if self.current().type == TokenType.SEMI:
            self.advance()
        if self.current().type != TokenType.EOF:
            extra = self.current()
            raise QuerySyntaxError(f"Unexpected trailing token {extra.value!r} at pos {extra.pos}")
        return stmt

    def _parse_literal(self) -> object:
        tok = self.current()
        if tok.type in (TokenType.INT, TokenType.FLOAT, TokenType.STRING):
            self.advance()
            return tok.value
        if tok.type == TokenType.KEYWORD and tok.value == "TRUE":
            self.advance()
            return True
        if tok.type == TokenType.KEYWORD and tok.value == "FALSE":
            self.advance()
            return False
        if tok.type == TokenType.KEYWORD and tok.value == "NULL":
            self.advance()
            return None
        raise QuerySyntaxError(f"Expected literal value, got {tok.value!r} at pos {tok.pos}")

    def _parse_ident_list(self) -> list[str]:
        cols = [self.expect_ident()]
        while self.current().type == TokenType.COMMA:
            self.advance()
            cols.append(self.expect_ident())
        return cols

    def _parse_select(self, explain: bool = False) -> SelectStmt:
        self.expect_keyword("SELECT")
        if self.current().type == TokenType.STAR:
            self.advance()
            columns = None
        else:
            columns = self._parse_ident_list()

        self.expect_keyword("FROM")
        table = self.expect_ident()

        predicates: list[Predicate] = []
        if self.match_keyword("WHERE"):
            predicates.append(self._parse_predicate())
            while self.match_keyword("AND"):
                predicates.append(self._parse_predicate())

        return SelectStmt(table=table, columns=columns, predicates=predicates, explain=explain)

    def _parse_predicate(self) -> Predicate:
        col = self.expect_ident()
        if self.match_keyword("BETWEEN"):
            lo = self._parse_literal()
            self.expect_keyword("AND")
            hi = self._parse_literal()
            return Predicate(column=col, op="BETWEEN", value=(lo, hi))

        op_tok = self.expect_type(TokenType.OP)
        val = self._parse_literal()
        return Predicate(column=col, op=str(op_tok.value), value=val)

    def _parse_insert(self) -> InsertStmt:
        self.expect_keyword("INSERT")
        self.expect_keyword("INTO")
        table = self.expect_ident()

        columns: list[str] | None = None
        if self.current().type == TokenType.LPAREN:
            self.advance()
            columns = self._parse_ident_list()
            self.expect_type(TokenType.RPAREN)

        self.expect_keyword("VALUES")
        self.expect_type(TokenType.LPAREN)
        values = [self._parse_literal()]
        while self.current().type == TokenType.COMMA:
            self.advance()
            values.append(self._parse_literal())
        self.expect_type(TokenType.RPAREN)

        return InsertStmt(table=table, values=values, columns=columns)

    def _parse_create_index(self) -> CreateIndexStmt:
        self.expect_keyword("CREATE")
        self.expect_keyword("INDEX")
        idx_name = self.expect_ident()
        self.expect_keyword("ON")
        table = self.expect_ident()
        self.expect_type(TokenType.LPAREN)
        columns = self._parse_ident_list()
        self.expect_type(TokenType.RPAREN)

        kind = "auto"
        if self.match_keyword("USING"):
            tok = self.current()
            if tok.type == TokenType.KEYWORD and tok.value in ("BPLUS", "LSM", "AUTO"):
                self.advance()
                kind = str(tok.value).lower()
            else:
                raise QuerySyntaxError(f"Expected BPLUS, LSM, or AUTO after USING, got {tok.value!r}")

        return CreateIndexStmt(index_name=idx_name, table=table, columns=columns, kind=kind)


def parse_sql(sql: str) -> Statement:
    """Tokenize and parse a single SQL-like statement safely."""
    tokens = tokenize(sql)
    return Parser(tokens).parse()

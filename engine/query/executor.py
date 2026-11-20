"""Query executor and database session coordinator (M2).  Owner: P4

Connects Catalog, Table (HeapFile / ColumnStore), BPlusTree, LSMTree, and IndexManager.
"""
from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field
from typing import Any

from data_gen.foodbridge_gen import build_schemas
from engine.catalog import Catalog
from engine.index.bplus_tree import BPlusTree
from engine.index.index_manager import IndexManager
from engine.index.lsm.lsm_tree import LSMTree
from engine.storage.buffer_pool import BufferPool
from engine.storage.codec import AESGCMCodec, NoOpCodec
from engine.storage.disk_manager import DiskManager
from engine.storage.record import ColumnType, Schema
from engine.storage.heap_file import RID
from engine.table import Table
from .parser import CreateIndexStmt, InsertStmt, Predicate, SelectStmt, parse_sql


MAX_SLOT = 0xFFFF
MAX_PAGE = 0xFFFFFFFF


@dataclass
class ExecutionResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    plan: str = ""
    rows_affected: int = 0
    message: str = ""


class DatabaseEngine:
    """Integrated FoodBridge DBMS session for M1/M2."""

    def __init__(
        self,
        data_dir: str = "data/",
        buffer_frames: int = 64,
        policy: str = "lru",
    ):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        # Enable at-rest page encryption when FOODBRIDGE_KEY is configured.
        # Without the variable, retain the default unencrypted mode for tests/dev.
        key_configured = bool(os.environ.get("FOODBRIDGE_KEY", "").strip())
        page_codec = AESGCMCodec() if key_configured else NoOpCodec()
        self.disk = DiskManager(data_dir, codec=page_codec)
        self.bp = BufferPool(self.disk, num_frames=buffer_frames, policy=policy)
        self.catalog = Catalog(data_dir)
        self.index_manager = IndexManager()

        self.tables: dict[str, Table] = {}
        self.indexes: dict[str, dict[str, Any]] = {}
        self._open_existing()

    def _open_existing(self) -> None:
        for tname in list(self.catalog.tables.keys()):
            info = self.catalog.get_table(tname)
            self.tables[tname] = Table(tname, info["schema"], self.bp, layout=info["layout"])

        for iname, meta in list(self.catalog.indexes.items()):
            tname = meta["table"]
            if tname not in self.tables:
                continue
            tbl = self.tables[tname]
            cols = meta["columns"]
            kind = meta["kind"]
            resolved = self.index_manager.recommend(tname) if kind == "auto" else kind
            idx_obj = self._instantiate_index(iname, tbl.schema, cols, resolved)
            self.indexes[iname] = {
                "name": iname,
                "table": tname,
                "columns": cols,
                "kind": resolved,
                "index": idx_obj,
            }

    def _instantiate_index(self, name: str, schema: Schema, columns: list[str], kind: str):
        col_map = {col.name: col.type for col in schema.columns}; col_types = [col_map[c] for c in columns]
        if kind == "bplus":
            kt = col_types[0] if len(col_types) == 1 else col_types
            return BPlusTree(name, self.bp, key_type=kt)
        if kind == "lsm":
            lsm_dir = os.path.join(self.data_dir, "lsm_indexes")
            return LSMTree(name, lsm_dir)
        raise ValueError(f"Unsupported index kind: {kind}")

    def create_table(self, name: str, schema: Schema, layout: str = "row") -> Table:
        if name in self.tables:
            return self.tables[name]
        self.catalog.create_table(name, schema, layout=layout)
        tbl = Table(name, schema, self.bp, layout=layout)
        self.tables[name] = tbl
        return tbl

    def init_foodbridge_schema(self, layout: str = "row") -> None:
        """Create all 13 FoodBridge tables in the catalog if they do not exist yet."""
        for name, schema in build_schemas().items():
            if name not in self.tables:
                self.create_table(name, schema, layout=layout)

    def load_csv_dir(self, csv_dir: str) -> dict[str, int]:
        """Load generated FoodBridge CSV files into engine tables."""
        self.init_foodbridge_schema()
        counts: dict[str, int] = {}
        for name, tbl in self.tables.items():
            path = os.path.join(csv_dir, f"{name}.csv")
            if not os.path.exists(path):
                continue
            loaded = 0
            with open(path, "r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                for raw in reader:
                    record = self._coerce_row(tbl.schema, raw)
                    self.insert_record(name, record)
                    loaded += 1
            counts[name] = loaded
        return counts

    @staticmethod
    def _coerce_row(schema: Schema, raw: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for col in schema.columns:
            val = raw.get(col.name)
            if val is None or val == "":
                out[col.name] = None
            elif col.type == ColumnType.INT:
                out[col.name] = int(val)
            elif col.type == ColumnType.FLOAT:
                out[col.name] = float(val)
            elif col.type == ColumnType.BOOL:
                if isinstance(val, bool):
                    out[col.name] = val
                else:
                    out[col.name] = str(val).strip().lower() in ("true", "1", "yes")
            else:
                out[col.name] = str(val)
        return out

    @staticmethod
    def _extract_key(row: dict[str, Any], columns: list[str]):
        if len(columns) == 1:
            return row[columns[0]]
        return tuple(row[c] for c in columns)

    @staticmethod
    def _normalize_rid(rid) -> tuple[int, int]:
        if isinstance(rid, tuple):
            return (int(rid[0]), int(rid[1]))
        return (0, int(rid))

    def _index_insert(self, meta: dict[str, Any], row: dict[str, Any], rid) -> None:
        key = self._extract_key(row, meta["columns"])
        if key is None or (isinstance(key, tuple) and any(k is None for k in key)):
            return
        if meta["kind"] == "bplus":
            meta["index"].insert(key, rid)
        else:
            p, s = self._normalize_rid(rid)
            meta["index"].put((key, p, s), rid)

    def insert_record(self, table_name: str, record: dict[str, Any]):
        if table_name not in self.tables:
            raise KeyError(f"Unknown table: {table_name}")
        tbl = self.tables[table_name]
        rid = tbl.insert(record)
        self.index_manager.record(table_name, "write")
        for meta in self.indexes.values():
            if meta["table"] == table_name:
                self._index_insert(meta, record, rid)
        return rid

    def create_index(self, index_name: str, table_name: str, columns: list[str], kind: str = "auto") -> dict[str, Any]:
        if table_name not in self.tables:
            raise KeyError(f"Unknown table: {table_name}")
        tbl = self.tables[table_name]
        resolved = self.index_manager.recommend(table_name) if kind == "auto" else kind
        self.catalog.create_index(index_name, table_name, columns, resolved)

        idx_obj = self._instantiate_index(index_name, tbl.schema, columns, resolved)
        meta = {
            "name": index_name,
            "table": table_name,
            "columns": list(columns),
            "kind": resolved,
            "index": idx_obj,
        }
        for rid, row in tbl.scan():
            self._index_insert(meta, row, rid)

        self.indexes[index_name] = meta
        return meta

    def execute(self, sql: str) -> ExecutionResult:
        stmt = parse_sql(sql)
        if isinstance(stmt, InsertStmt):
            return self._exec_insert(stmt)
        if isinstance(stmt, CreateIndexStmt):
            return self._exec_create_index(stmt)
        if isinstance(stmt, SelectStmt):
            return self._exec_select(stmt)
        raise ValueError(f"Unsupported statement: {stmt}")

    def _exec_insert(self, stmt: InsertStmt) -> ExecutionResult:
        if stmt.table not in self.tables:
            raise KeyError(f"Unknown table: {stmt.table}")
        tbl = self.tables[stmt.table]
        schema_cols = tbl.schema.column_names()

        if stmt.columns is None:
            if len(stmt.values) != len(schema_cols):
                raise ValueError(
                    f"Column count mismatch for {stmt.table}: expected {len(schema_cols)}, got {len(stmt.values)}"
                )
            raw = dict(zip(schema_cols, stmt.values))
        else:
            if len(stmt.values) != len(stmt.columns):
                raise ValueError("INSERT column list and VALUES length do not match")
            unknown = [c for c in stmt.columns if c not in schema_cols]
            if unknown:
                raise ValueError(f"Unknown columns in INSERT: {unknown}")
            raw = {c: None for c in schema_cols}
            raw.update(dict(zip(stmt.columns, stmt.values)))

        record = self._coerce_row(tbl.schema, raw)
        rid = self.insert_record(stmt.table, record)
        return ExecutionResult(
            rows=[],
            plan=f"Insert(table={stmt.table}, rid={rid})",
            rows_affected=1,
            message=f"Inserted 1 row into {stmt.table} at {rid}",
        )

    def _exec_create_index(self, stmt: CreateIndexStmt) -> ExecutionResult:
        meta = self.create_index(stmt.index_name, stmt.table, stmt.columns, kind=stmt.kind)
        return ExecutionResult(
            rows=[],
            plan=f"CreateIndex(name={stmt.index_name}, table={stmt.table}, cols={stmt.columns}, kind={meta['kind']})",
            rows_affected=0,
            message=f"Created {meta['kind'].upper()} index {stmt.index_name} on {stmt.table}({', '.join(stmt.columns)})",
        )

    def _exec_select(self, stmt: SelectStmt) -> ExecutionResult:
        if stmt.table not in self.tables:
            raise KeyError(f"Unknown table: {stmt.table}")
        tbl = self.tables[stmt.table]
        schema_cols = set(tbl.schema.column_names())

        if stmt.columns is not None:
            bad = [c for c in stmt.columns if c not in schema_cols]
            if bad:
                raise ValueError(f"Unknown columns in SELECT: {bad}")
        for p in stmt.predicates:
            if p.column not in schema_cols:
                raise ValueError(f"Unknown column in WHERE: {p.column}")

        has_range = any(p.op in ("BETWEEN", "<", "<=", ">", ">=") for p in stmt.predicates)
        self.index_manager.record(stmt.table, "range" if has_range else "read")

        chosen_meta, plan_desc, candidate_rids = self._choose_access_path(tbl, stmt.predicates)
        proj_str = "*" if stmt.columns is None else ", ".join(stmt.columns)

        if stmt.explain:
            return ExecutionResult(rows=[], plan=f"{plan_desc} -> Project({proj_str})")

        matched_rows: list[dict[str, Any]] = []
        if candidate_rids is not None:
            for rid in candidate_rids:
                if isinstance(rid, tuple) and not hasattr(rid, 'page_id'):
                    rid = RID(rid[0], rid[1])
                row = tbl.get(rid)
                if self._matches_all(row, stmt.predicates):
                    matched_rows.append(self._project(row, stmt.columns))
        else:
            for _rid, row in tbl.scan():
                if self._matches_all(row, stmt.predicates):
                    matched_rows.append(self._project(row, stmt.columns))

        full_plan = f"{plan_desc} -> Project({proj_str})"
        return ExecutionResult(rows=matched_rows, plan=full_plan, rows_affected=len(matched_rows))

    def _choose_access_path(self, tbl: Table, predicates: list[Predicate]):
        """Pick an index matching leading equality/range predicates, else SeqScan."""
        if not predicates:
            return None, f"SeqScan(table={tbl.name})", None

        eq_preds = {p.column: p for p in predicates if p.op == "="}
        range_preds = {p.column: p for p in predicates if p.op in ("BETWEEN", "<", "<=", ">", ">=")}

        best_score = 0
        best_choice = None

        for meta in self.indexes.values():
            if meta["table"] != tbl.name:
                continue
            cols = meta["columns"]

            if all(c in eq_preds for c in cols):
                score = 100 + len(cols)
                if score > best_score:
                    best_score = score
                    best_choice = ("full_eq", meta)
                continue

            prefix_eq = []
            for c in cols:
                if c in eq_preds:
                    prefix_eq.append(c)
                else:
                    break

            if prefix_eq:
                next_idx = len(prefix_eq)
                if next_idx < len(cols) and cols[next_idx] in range_preds and meta["kind"] == "bplus":
                    score = 80 + len(prefix_eq)
                    if score > best_score:
                        best_score = score
                        best_choice = ("prefix_eq_range", meta, prefix_eq, cols[next_idx])
                elif meta["kind"] == "bplus":
                    score = 60 + len(prefix_eq)
                    if score > best_score:
                        best_score = score
                        best_choice = ("prefix_eq", meta, prefix_eq)
            elif cols[0] in range_preds:
                score = 50
                if score > best_score:
                    best_score = score
                    best_choice = ("range_0", meta)

        if best_choice is None:
            return None, f"SeqScan(table={tbl.name})", None

        mode = best_choice[0]
        meta = best_choice[1]
        kind = meta["kind"]
        idx = meta["index"]
        cols = meta["columns"]

        if mode == "full_eq":
            key = eq_preds[cols[0]].value if len(cols) == 1 else tuple(eq_preds[c].value for c in cols)
            if kind == "bplus":
                rids = idx.search(key)
            else:
                rids = [rid for _k, rid in idx.range_scan((key, 0, 0), (key, MAX_PAGE, MAX_SLOT))]
            plan = f"IndexScan(index={meta['name']}, kind={kind}, table={tbl.name}, key={key!r})"
            return meta, plan, rids

        if mode == "prefix_eq":
            prefix_cols = best_choice[2]
            prefix = tuple(eq_preds[c].value for c in prefix_cols)
            rids = idx.search(prefix)
            plan = f"IndexPrefixScan(index={meta['name']}, kind={kind}, table={tbl.name}, prefix={prefix!r})"
            return meta, plan, rids

        if mode == "prefix_eq_range":
            prefix_cols = best_choice[2]
            rcol = best_choice[3]
            rp = range_preds[rcol]
            prefix = tuple(eq_preds[c].value for c in prefix_cols)
            lo_val, hi_val = self._range_bounds(rp)
            lo_key = (*prefix, lo_val) if lo_val is not None else prefix
            hi_key = (*prefix, hi_val) if hi_val is not None else prefix
            rids = list(idx.range_search(lo_key, hi_key))
            plan = f"IndexRangeScan(index={meta['name']}, kind={kind}, table={tbl.name}, lo={lo_key!r}, hi={hi_key!r})"
            return meta, plan, rids

        rp = range_preds[cols[0]]
        lo_val, hi_val = self._range_bounds(rp)
        if kind == "bplus":
            rids = list(idx.range_search(lo_val, hi_val))
        else:
            lo_k = (lo_val, 0, 0) if lo_val is not None else None
            hi_k = (hi_val, MAX_PAGE, MAX_SLOT) if hi_val is not None else None
            rids = [rid for _k, rid in idx.range_scan(lo_k, hi_k)]
        plan = f"IndexRangeScan(index={meta['name']}, kind={kind}, table={tbl.name}, bounds=({lo_val!r}, {hi_val!r}))"
        return meta, plan, rids

    @staticmethod
    def _range_bounds(pred: Predicate):
        if pred.op == "BETWEEN":
            return pred.value[0], pred.value[1]
        if pred.op in (">", ">="):
            return pred.value, None
        if pred.op in ("<", "<="):
            return None, pred.value
        return None, None

    @staticmethod
    def _matches_all(row: dict[str, Any], predicates: list[Predicate]) -> bool:
        for p in predicates:
            val = row.get(p.column)
            if val is None:
                return False
            if p.op == "=" and val != p.value:
                return False
            elif p.op == "!=" and val == p.value:
                return False
            elif p.op == "<" and not (val < p.value):
                return False
            elif p.op == "<=" and not (val <= p.value):
                return False
            elif p.op == ">" and not (val > p.value):
                return False
            elif p.op == ">=" and not (val >= p.value):
                return False
            elif p.op == "BETWEEN" and not (p.value[0] <= val <= p.value[1]):
                return False
        return True

    @staticmethod
    def _project(row: dict[str, Any], columns: list[str] | None) -> dict[str, Any]:
        if columns is None:
            return dict(row)
        return {c: row[c] for c in columns}

    def close(self) -> None:
        for meta in self.indexes.values():
            if meta["kind"] == "lsm":
                meta["index"].close()
        self.bp.flush_all()
        self.disk.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


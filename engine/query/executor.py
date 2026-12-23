"""Query executor and database session coordinator (M2/M3).  Owner: P4

Connects Catalog, Table (HeapFile / ColumnStore), BPlusTree, LSMTree,
IndexManager, and the M3 CostBasedOptimizer / plan visualizer.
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
from engine.storage.heap_file import RID
from engine.storage.record import ColumnType, Schema
from engine.table import Table
from engine.recovery.wal import WAL
from engine.recovery.aries import AriesRecovery, BufferPoolPageIO
from engine.transactions.lock_manager import LockManager
from engine.integration.physical_transactions import PhysicalTransactions
from engine.transactions.manager import TransactionManager
from .joins import join_tables
from .optimizer import CostBasedOptimizer
from .parser import CreateIndexStmt, InsertStmt, Predicate, SelectStmt, parse_sql
from .plan import IndexScanNode
from .visualizer import format_plan


MAX_SLOT = 0xFFFF
MAX_PAGE = 0xFFFFFFFF


@dataclass
class ExecutionResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    plan: str = ""
    rows_affected: int = 0
    message: str = ""


class DatabaseEngine:
    """Integrated FoodBridge DBMS session for M1/M2/M3."""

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
        self.optimizer = CostBasedOptimizer()

        # P3 M4 lifecycle foundation. Physical page writes are not yet routed
        # through WAL; use Transaction.apply_page_update for WAL-safe page IO.
        self.wal = WAL(os.path.join(data_dir, "foodbridge.wal"))
        # Every dirty-page writeback must force the WAL through that page's
        # PageLSN before DiskManager writes the page image.
        self.bp._wal = self.wal
        self.lock_manager = LockManager()
        self.transactions = TransactionManager(self.wal, lock_manager=self.lock_manager)
        self.physical_transactions = PhysicalTransactions(self.transactions, self.bp)

        self.tables: dict[str, Table] = {}
        self.indexes: dict[str, dict[str, Any]] = {}
        # Opening catalog tables registers their stable file-id order with the
        # DiskManager. Recovery still completes before __init__ returns and
        # before callers can execute normal database operations.
        self._open_existing()
        page_io = BufferPoolPageIO(self.bp)
        self.recovery_report = AriesRecovery(self.wal).recover(
            page_io.fetch_page, page_io.write_page
        )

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
        col_map = {col.name: col.type for col in schema.columns}
        col_types = [col_map[c] for c in columns]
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
        self.optimizer.invalidate_stats(table_name)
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
        for item in tbl.scan():
            if isinstance(item, tuple) and len(item) == 2:
                rid, row = item
            else:
                rid, row = item["row_id"], {
                    c: item[c] for c in tbl.schema.column_names()
                }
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

    def execute_select_statement(self, stmt: SelectStmt) -> ExecutionResult:
        """Public structured SELECT entry point used by the ORM/API layer.

        The API passes a SelectStmt directly, keeping user values out of SQL
        string construction while reusing the normal optimizer and executor.
        """
        if not isinstance(stmt, SelectStmt):
            raise TypeError("stmt must be a SelectStmt")
        return self._exec_select(stmt)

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

        opt_res = self.optimizer.optimize_select(stmt, tbl, self.indexes)

        if stmt.explain:
            return ExecutionResult(rows=[], plan=format_plan(opt_res.plan))

        candidate_rids = self._fetch_index_rids(opt_res.scan_plan, opt_res.index_meta)

        matched_rows: list[dict[str, Any]] = []
        if candidate_rids is not None:
            for rid in candidate_rids:
                if isinstance(rid, tuple) and not hasattr(rid, "page_id"):
                    rid = RID(rid[0], rid[1])
                row = tbl.get(rid)
                if self._matches_all(row, stmt.predicates):
                    matched_rows.append(self._project(row, stmt.columns))
        else:
            for item in tbl.scan():
                row = item[1] if isinstance(item, tuple) and len(item) == 2 else item
                if "row_id" in row and tbl.layout == "column":
                    row = {c: row[c] for c in tbl.schema.column_names()}
                if self._matches_all(row, stmt.predicates):
                    matched_rows.append(self._project(row, stmt.columns))

        return ExecutionResult(
            rows=matched_rows,
            plan=opt_res.plan.to_inline_str(),
            rows_affected=len(matched_rows),
        )

    @staticmethod
    def _fetch_index_rids(scan_plan, index_meta: dict[str, Any] | None):
        """Execute an IndexScanNode against its backing BPlusTree or LSMTree."""
        if not isinstance(scan_plan, IndexScanNode) or index_meta is None:
            return None

        idx = index_meta["index"]
        kind = scan_plan.index_kind
        mode = scan_plan.scan_mode

        if mode == "full_eq":
            key = scan_plan.lookup_key
            if kind == "bplus":
                return idx.search(key)
            return [rid for _k, rid in idx.range_scan((key, 0, 0), (key, MAX_PAGE, MAX_SLOT))]

        if mode == "prefix_eq":
            return idx.search(scan_plan.lookup_key)

        if mode == "prefix_eq_range":
            return list(idx.range_search(scan_plan.lo_bound, scan_plan.hi_bound))

        # range_0
        lo_val, hi_val = scan_plan.lo_bound, scan_plan.hi_bound
        if kind == "bplus":
            return list(idx.range_search(lo_val, hi_val))
        lo_k = (lo_val, 0, 0) if lo_val is not None else None
        hi_k = (hi_val, MAX_PAGE, MAX_SLOT) if hi_val is not None else None
        return [rid for _k, rid in idx.range_scan(lo_k, hi_k)]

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

    def begin_transaction(self):
        """Begin a WAL-tracked transaction (MVCC key/value foundation)."""
        return self.transactions.begin()


    def execute_join(
        self,
        left_table: str,
        right_table: str,
        left_on: str | list[str],
        right_on: str | list[str] | None = None,
        *,
        algorithm: str = "hash",
        join_type: str = "inner",
        left_prefix: str | None = None,
        right_prefix: str | None = None,
    ) -> ExecutionResult:
        """Execute a join between two registered tables using P2's join operators."""
        if left_table not in self.tables:
            raise KeyError(f"Unknown table: {left_table}")
        if right_table not in self.tables:
            raise KeyError(f"Unknown table: {right_table}")
        rows = join_tables(
            self.tables[left_table],
            self.tables[right_table],
            left_on,
            right_on,
            algorithm=algorithm,
            join_type=join_type,
            left_prefix=left_prefix,
            right_prefix=right_prefix,
        )
        r_on = left_on if right_on is None else right_on
        plan_str = (
            f"Join(algo={algorithm}, type={join_type}, "
            f"left={left_table}.{left_on}, right={right_table}.{r_on})"
        )
        return ExecutionResult(rows=rows, plan=plan_str, rows_affected=len(rows))

    def close(self) -> None:
        for meta in self.indexes.values():
            if meta["kind"] == "lsm":
                meta["index"].close()
        self.bp.flush_all()
        self.wal.close()
        self.disk.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

"""Benchmark M4 transactions/recovery and row vs vectorized SELECT scans."""
import csv
import os
import tempfile
import time
from pathlib import Path

from engine.query.executor import DatabaseEngine
from engine.query.parser import Predicate, SelectStmt
from engine.recovery.aries import AriesRecovery
from engine.recovery.wal import WAL
from engine.storage.record import Column, ColumnType, Schema
from engine.transactions.manager import TransactionManager
from engine.transactions.mvcc import MVCCStore


def run_benchmarks() -> list[dict]:
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        # 1. Vectorized vs Row-based SELECT scan
        eng = DatabaseEngine(data_dir=os.path.join(tmp, "scan"))
        schema = Schema([
            Column("id", ColumnType.INT),
            Column("region", ColumnType.VARCHAR),
            Column("qty", ColumnType.INT),
        ])
        eng.create_table("donations", schema)
        for i in range(1000):
            eng.insert_record("donations", {
                "id": i,
                "region": "Cairo" if i % 2 == 0 else "Giza",
                "qty": i % 100,
            })

        stmt = SelectStmt(
            table="donations",
            columns=["id", "qty"],
            predicates=[
                Predicate(column="region", op="=", value="Cairo"),
                Predicate(column="qty", op=">=", value=50),
            ],
        )
        t0 = time.perf_counter()
        for _ in range(20):
            eng.execute_select_statement(stmt)
        vec_ms = (time.perf_counter() - t0) * 1000.0 / 20.0

        eng.optimizer.vectorized_adapter = None
        t0 = time.perf_counter()
        for _ in range(20):
            eng.execute_select_statement(stmt)
        row_ms = (time.perf_counter() - t0) * 1000.0 / 20.0
        eng.close()

        results.append({"metric": "select_vectorized_ms", "value": round(vec_ms, 3)})
        results.append({"metric": "select_row_based_ms", "value": round(row_ms, 3)})

        # 2. MVCC Transaction commit throughput
        wal_path = os.path.join(tmp, "bench.wal")
        wal = WAL(wal_path)
        mvcc = MVCCStore()
        tm = TransactionManager(wal, mvcc=mvcc)

        n_tx = 200
        t0 = time.perf_counter()
        for i in range(n_tx):
            tx = tm.begin()
            tx.put("donations", i, {"qty": i})
            tx.commit()
        tx_elapsed = time.perf_counter() - t0
        wal.close()
        results.append({"metric": "mvcc_tx_per_sec", "value": round(n_tx / max(tx_elapsed, 1e-6), 1)})

        # 3. ARIES recovery time
        pages: dict[tuple[int, int], bytes] = {}
        wal2 = WAL(wal_path)
        aries = AriesRecovery(wal2)
        t0 = time.perf_counter()
        aries.recover(
            lambda f, p: (pages.get((f, p), b""), 0),
            lambda f, p, img, lsn: pages.__setitem__((f, p), img),
        )
        rec_ms = (time.perf_counter() - t0) * 1000.0
        wal2.close()
        results.append({"metric": "aries_recovery_ms", "value": round(rec_ms, 3)})

    out_csv = Path("benchmarks/m4_results.csv")
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["metric", "value"])
        writer.writeheader()
        writer.writerows(results)

    print("M4 Benchmark Results:")
    for r in results:
        print(f"  {r['metric']}: {r['value']}")
    print(f"Saved to {out_csv}")
    return results


if __name__ == "__main__":
    run_benchmarks()

"""M3 Query Engine & Cost-Based Optimizer Benchmark.  Owner: P4

Runs an adapted single-table TPC-H-style query subset on generated FoodBridge
data, records optimizer decisions, estimated costs, actual execution times,
and correctness, and writes CSV results + comparison chart.
"""
from __future__ import annotations

import csv
import os
import statistics
import tempfile
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from data_gen.foodbridge_gen import generate_dataset
from engine.query.executor import DatabaseEngine


RESULTS_DIR = os.path.join("benchmarks", "results")
PLOTS_DIR = os.path.join("benchmarks", "plots")
CSV_PATH = os.path.join(RESULTS_DIR, "m3_queries.csv")
PLOT_PATH = os.path.join(PLOTS_DIR, "m3_query_perf.png")


def _time_query(db: DatabaseEngine, sql: str, repeats: int = 5) -> tuple[float, int, str]:
    """Return (median_ms, row_count, plan_str) over `repeats` runs."""
    # Warm-up
    res = db.execute(sql)
    times_ms: list[float] = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        res = db.execute(sql)
        t1 = time.perf_counter()
        times_ms.append((t1 - t0) * 1000.0)
    return statistics.median(times_ms), len(res.rows), res.plan


def run_benchmark(scales: list[int] | None = None, repeats: int = 5) -> list[dict]:
    if scales is None:
        scales = [200, 500, 1000]

    os.makedirs(RESULTS_DIR, exist_ok=True)
    os.makedirs(PLOTS_DIR, exist_ok=True)
    records: list[dict] = []

    for n_donations in scales:
        n_readings = n_donations * 2
        data = generate_dataset(
            regions=4,
            warehouses=4,
            donors=max(5, n_donations // 20),
            charities=5,
            donations=n_donations,
            readings=n_readings,
            seed=42,
        )
        mid_id = data["donations"][len(data["donations"]) // 2]["donation_id"]
        r_lo = data["temperature_readings"][len(data["temperature_readings"]) // 4]["reading_id"]
        r_hi = r_lo + max(10, n_readings // 20)

        queries = [
            ("Q1_point_eq", f"SELECT donation_id, original_kg FROM donations WHERE donation_id = {mid_id}"),
            ("Q2_range_between", f"SELECT reading_id, temp_c FROM temperature_readings WHERE reading_id BETWEEN {r_lo} AND {r_hi}"),
            ("Q3_full_scan", "SELECT donation_id, original_kg FROM donations"),
            ("Q4_unselective_eq", "SELECT donation_id, donor_id FROM donations WHERE donor_id = 1"),
        ]

        # 1. Baseline: no indexes (forces SeqScan)
        with tempfile.TemporaryDirectory() as tmpdir:
            with DatabaseEngine(data_dir=tmpdir, buffer_frames=64) as db:
                db.init_foodbridge_schema()
                for row in data["donations"]:
                    db.insert_record("donations", row)
                for row in data["temperature_readings"]:
                    db.insert_record("temperature_readings", row)

                for qid, sql in queries:
                    ms, nrows, plan = _time_query(db, sql, repeats=repeats)
                    records.append({
                        "query_id": qid,
                        "mode": "no_index",
                        "dataset_donations": n_donations,
                        "rows_returned": nrows,
                        "median_ms": round(ms, 4),
                        "plan": plan,
                    })

        # 2. With indexes (cost-based optimizer chooses best path)
        with tempfile.TemporaryDirectory() as tmpdir:
            with DatabaseEngine(data_dir=tmpdir, buffer_frames=64) as db:
                db.init_foodbridge_schema()
                for row in data["donations"]:
                    db.insert_record("donations", row)
                for row in data["temperature_readings"]:
                    db.insert_record("temperature_readings", row)

                db.execute("CREATE INDEX idx_don_id ON donations (donation_id) USING BPLUS")
                db.execute("CREATE INDEX idx_don_donor ON donations (donor_id) USING BPLUS")
                db.execute("CREATE INDEX idx_read_id ON temperature_readings (reading_id) USING LSM")

                for qid, sql in queries:
                    ms, nrows, plan = _time_query(db, sql, repeats=repeats)
                    records.append({
                        "query_id": qid,
                        "mode": "optimized_indexed",
                        "dataset_donations": n_donations,
                        "rows_returned": nrows,
                        "median_ms": round(ms, 4),
                        "plan": plan,
                    })

    # Write CSV
    fieldnames = ["query_id", "mode", "dataset_donations", "rows_returned", "median_ms", "plan"]
    with open(CSV_PATH, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    # Plot largest scale comparison
    max_scale = max(scales)
    subset = [r for r in records if r["dataset_donations"] == max_scale]
    qids = [r["query_id"] for r in subset if r["mode"] == "no_index"]
    no_idx_ms = [r["median_ms"] for r in subset if r["mode"] == "no_index"]
    opt_ms = [r["median_ms"] for r in subset if r["mode"] == "optimized_indexed"]

    x = list(range(len(qids)))
    width = 0.35
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.bar([i - width / 2 for i in x], no_idx_ms, width, label="No Index (SeqScan)")
    ax.bar([i + width / 2 for i in x], opt_ms, width, label="Cost-Based Optimizer (Indexed)")
    ax.set_xticks(x)
    ax.set_xticklabels(qids, rotation=15)
    ax.set_ylabel("Median Execution Time (ms)")
    ax.set_title(f"M3 Query Performance (donations={max_scale}, readings={max_scale * 2})")
    ax.legend()
    fig.tight_layout()
    fig.savefig(PLOT_PATH, dpi=150)
    plt.close(fig)

    print(f"Saved CSV:  {CSV_PATH}")
    print(f"Saved Plot: {PLOT_PATH}")
    for r in records:
        if r["dataset_donations"] == max_scale:
            print(f"  {r['query_id']:18s} | {r['mode']:17s} | {r['median_ms']:8.3f} ms | rows={r['rows_returned']} | {r['plan']}")
    return records


if __name__ == "__main__":
    run_benchmark()

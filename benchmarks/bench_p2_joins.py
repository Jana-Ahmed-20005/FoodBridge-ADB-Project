"""Benchmark Nested-Loop Join vs. Hash Join across dataset sizes (M3). Owner: P2.

Writes CSV results to benchmarks/results/p2_joins.csv and a plot to
benchmarks/plots/p2_joins.png.
"""
from __future__ import annotations

import csv
import os
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from engine.query.joins import hash_join, nested_loop_join


def _gen_tables(n_left: int, n_right: int, seed: int = 42):
    rng = random.Random(seed)
    left = [{"warehouse_id": i, "region_id": f"r{i % 5}", "cap": rng.randint(50, 500)} for i in range(n_left)]
    right = [{"shipment_id": j, "warehouse_id": rng.randint(0, n_left - 1), "qty": rng.randint(1, 50)} for j in range(n_right)]
    return left, right


def _time_fn(fn, repeats: int = 5) -> tuple[float, float, int]:
    fn()  # warmup
    times_ms = []
    out_len = 0
    for _ in range(repeats):
        t0 = time.perf_counter()
        res = fn()
        times_ms.append((time.perf_counter() - t0) * 1000.0)
        out_len = len(res)
    return statistics.mean(times_ms), statistics.stdev(times_ms) if repeats > 1 else 0.0, out_len


def main() -> None:
    sizes = [100, 300, 600, 1200]
    results = []
    for n in sizes:
        left, right = _gen_tables(n, n * 2, seed=42 + n)
        nlj_ms, nlj_std, nlj_rows = _time_fn(lambda: nested_loop_join(left, right, "warehouse_id"))
        hj_ms, hj_std, hj_rows = _time_fn(lambda: hash_join(left, right, "warehouse_id"))
        assert nlj_rows == hj_rows, f"Row count mismatch at n={n}: {nlj_rows} vs {hj_rows}"
        speedup = nlj_ms / hj_ms if hj_ms > 0 else float("inf")
        results.append({
            "left_rows": n,
            "right_rows": n * 2,
            "matched_rows": nlj_rows,
            "nlj_mean_ms": round(nlj_ms, 3),
            "nlj_std_ms": round(nlj_std, 3),
            "hash_mean_ms": round(hj_ms, 3),
            "hash_std_ms": round(hj_std, 3),
            "speedup_x": round(speedup, 2),
        })
        print(f"n={n:4d}x{n*2:4d} | NLJ: {nlj_ms:7.2f} ms | Hash: {hj_ms:6.2f} ms | Speedup: {speedup:5.1f}x")

    out_dir = ROOT / "benchmarks" / "results"
    plot_dir = ROOT / "benchmarks" / "plots"
    out_dir.mkdir(parents=True, exist_ok=True)
    plot_dir.mkdir(parents=True, exist_ok=True)

    csv_path = out_dir / "p2_joins.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)

    plt.figure(figsize=(7, 4.2))
    xs = [r["left_rows"] for r in results]
    plt.plot(xs, [r["nlj_mean_ms"] for r in results], marker="o", label="Nested-Loop Join")
    plt.plot(xs, [r["hash_mean_ms"] for r in results], marker="s", label="Hash Join")
    plt.xlabel("Left Table Size (right = 2x left)")
    plt.ylabel("Mean Execution Time (ms, 5 runs)")
    plt.title("FoodBridge M3: Nested-Loop Join vs. Hash Join")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.tight_layout()
    plot_path = plot_dir / "p2_joins.png"
    plt.savefig(plot_path, dpi=150)
    print(f"Saved {csv_path} and {plot_path}")


if __name__ == "__main__":
    main()

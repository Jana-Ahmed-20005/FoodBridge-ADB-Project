"""M5 Exact Vector Search Benchmark.  Owner: P4

Measures top-k exact vector search latency (ms) and throughput (QPS) across
multiple dataset sizes for cosine similarity and Euclidean distance, with and
without structured metadata filters. Writes CSV results and a scaling chart.
"""
from __future__ import annotations

import csv
import os
import random
import statistics
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from engine.vector.exact_search import VectorRecord, exact_search, reference_full_scan


RESULTS_DIR = os.path.join("benchmarks", "results")
PLOTS_DIR = os.path.join("benchmarks", "plots")
CSV_PATH = os.path.join(RESULTS_DIR, "m5_exact_vector.csv")
PLOT_PATH = os.path.join(PLOTS_DIR, "m5_vector_scaling.png")


def _generate_vectors(n: int, dim: int = 32, seed: int = 42) -> list[VectorRecord]:
    rng = random.Random(seed)
    regions = ["Cairo", "Giza", "Alexandria", "Delta"]
    return [
        VectorRecord(
            record_id=i,
            vector=[rng.uniform(-1.0, 1.0) for _ in range(dim)],
            metadata={"region": regions[i % len(regions)]},
        )
        for i in range(n)
    ]


def run_benchmark(
    sizes: list[int] | None = None,
    dim: int = 32,
    k: int = 10,
    repeats: int = 10,
) -> list[dict]:
    if sizes is None:
        sizes = [500, 1000, 2500, 5000]

    os.makedirs(RESULTS_DIR, exist_ok=True)
    os.makedirs(PLOTS_DIR, exist_ok=True)
    rng = random.Random(99)
    query = [rng.uniform(-1.0, 1.0) for _ in range(dim)]
    records_out: list[dict] = []

    configs = [
        ("cosine", False, None),
        ("cosine", True, lambda m: m.get("region") == "Cairo"),
        ("euclidean", False, None),
        ("euclidean", True, lambda m: m.get("region") == "Cairo"),
    ]

    for n in sizes:
        dataset = _generate_vectors(n, dim=dim, seed=42)
        for metric, filtered, pred in configs:
            # Correctness check against reference full scan
            res = exact_search(dataset, query, k=k, metric=metric, filter_fn=pred)
            ref = reference_full_scan(dataset, query, k=k, metric=metric, filter_fn=pred)
            assert res == ref, f"Mismatch for n={n}, metric={metric}, filtered={filtered}"

            times_ms: list[float] = []
            for _ in range(repeats):
                t0 = time.perf_counter()
                exact_search(dataset, query, k=k, metric=metric, filter_fn=pred)
                t1 = time.perf_counter()
                times_ms.append((t1 - t0) * 1000.0)

            median_ms = statistics.median(times_ms)
            qps = (1000.0 / median_ms) if median_ms > 0 else 0.0
            records_out.append({
                "dataset_size": n,
                "dim": dim,
                "k": k,
                "metric": metric,
                "filtered": filtered,
                "median_ms": round(median_ms, 4),
                "qps": round(qps, 2),
                "matches_reference": True,
            })

    fieldnames = ["dataset_size", "dim", "k", "metric", "filtered", "median_ms", "qps", "matches_reference"]
    with open(CSV_PATH, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records_out)

    # Plot latency scaling
    fig, ax = plt.subplots(figsize=(9, 5))
    for metric, filtered, _ in configs:
        pts = [r for r in records_out if r["metric"] == metric and r["filtered"] == filtered]
        label = f"{metric} ({'filtered' if filtered else 'unfiltered'})"
        ax.plot([p["dataset_size"] for p in pts], [p["median_ms"] for p in pts], marker="o", label=label)

    ax.set_xlabel("Dataset Size (number of vectors)")
    ax.set_ylabel("Median Query Latency (ms)")
    ax.set_title(f"M5 Exact Vector Search Latency Scaling (dim={dim}, k={k})")
    ax.legend()
    ax.grid(True, linestyle="--", alpha=0.4)
    fig.tight_layout()
    fig.savefig(PLOT_PATH, dpi=150)
    plt.close(fig)

    print(f"Saved CSV:  {CSV_PATH}")
    print(f"Saved Plot: {PLOT_PATH}")
    for r in records_out:
        mode = "filtered" if r["filtered"] else "unfilt."
        print(f"  n={r['dataset_size']:5d} | {r['metric']:9s} | {mode:8s} | {r['median_ms']:8.3f} ms | {r['qps']:7.1f} QPS")
    return records_out


if __name__ == "__main__":
    run_benchmark()

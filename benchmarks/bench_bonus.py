"""Benchmark HNSW ANN index vs. exact top-k vector search (Bonus). Owner: P2.

Reports Recall@10, mean query latency (ms), QPS, average distance computations,
index build time (s), and estimated index memory (KB). Writes CSV to
benchmarks/results/bonus_hnsw.csv and plot to benchmarks/plots/bonus_hnsw.png.
"""
from __future__ import annotations

import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from engine.query.hybrid_search import recall_at_k
from engine.vector.exact_search import VectorRecord, exact_search
from engine.vector.hnsw import HNSWIndex


def main() -> None:
    n_vectors = 1500
    dim = 32
    n_queries = 40
    k = 10
    rng = np.random.default_rng(42)
    vecs = rng.normal(size=(n_vectors, dim)).astype(np.float32)
    queries = rng.normal(size=(n_queries, dim)).astype(np.float32)
    records = [VectorRecord(record_id=f"r-{i}", vector=vecs[i].tolist()) for i in range(n_vectors)]

    t0 = time.perf_counter()
    truth = [exact_search(records, q.tolist(), k=k, metric="cosine") for q in queries]
    exact_ms = (time.perf_counter() - t0) * 1000.0 / n_queries
    exact_qps = 1000.0 / exact_ms if exact_ms > 0 else 0.0

    rows = [{
        "method": "exact",
        "ef": 0,
        "recall_at_10": 1.0,
        "avg_ms_per_query": round(exact_ms, 3),
        "qps": round(exact_qps, 1),
        "avg_distances": float(n_vectors),
        "build_time_s": 0.0,
        "memory_kb": round(vecs.nbytes / 1024.0, 1),
    }]
    print(f"Exact scan | recall@10=1.000 | {exact_ms:.3f} ms/q | {exact_qps:.1f} QPS | {n_vectors} dists")

    t0 = time.perf_counter()
    index = HNSWIndex(dim, M=12, ef_construction=80, metric="cosine", seed=0).build_from_records(records)
    build_s = time.perf_counter() - t0
    mem_kb = index.memory_bytes_estimate() / 1024.0

    for ef in (16, 32, 64, 128):
        index.distance_count = 0
        t0 = time.perf_counter()
        approx = [index.search(q.tolist(), k=k, ef=ef) for q in queries]
        ms = (time.perf_counter() - t0) * 1000.0 / n_queries
        qps = 1000.0 / ms if ms > 0 else 0.0
        rec = float(np.mean([recall_at_k(t, a) for t, a in zip(truth, approx)]))
        dists = index.distance_count / n_queries
        rows.append({
            "method": f"hnsw_ef{ef}",
            "ef": ef,
            "recall_at_10": round(rec, 4),
            "avg_ms_per_query": round(ms, 3),
            "qps": round(qps, 1),
            "avg_distances": round(dists, 1),
            "build_time_s": round(build_s, 3),
            "memory_kb": round(mem_kb, 1),
        })
        print(f"HNSW ef={ef:3d} | recall@10={rec:.3f} | {ms:.3f} ms/q | {qps:.1f} QPS | {dists:.0f} dists")

    out_dir = ROOT / "benchmarks" / "results"
    plot_dir = ROOT / "benchmarks" / "plots"
    out_dir.mkdir(parents=True, exist_ok=True)
    plot_dir.mkdir(parents=True, exist_ok=True)

    csv_path = out_dir / "bonus_hnsw.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    hnsw_rows = [r for r in rows if r["method"].startswith("hnsw")]
    fig, ax1 = plt.subplots(figsize=(7, 4.2))
    efs = [r["ef"] for r in hnsw_rows]
    ax1.plot(efs, [r["recall_at_10"] for r in hnsw_rows], marker="o", color="#1f77b4", label="HNSW Recall@10")
    ax1.set_xlabel("ef (search breadth)")
    ax1.set_ylabel("Recall@10", color="#1f77b4")
    ax1.set_ylim(0.5, 1.03)
    ax1.grid(True, alpha=0.3)

    ax2 = ax1.twinx()
    ax2.plot(efs, [r["avg_ms_per_query"] for r in hnsw_rows], marker="s", color="#d62728", label="HNSW Latency (ms/q)")
    ax2.axhline(exact_ms, linestyle="--", color="#555555", label=f"Exact Scan ({exact_ms:.2f} ms/q)")
    ax2.set_ylabel("Latency (ms / query)", color="#d62728")

    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="lower right")
    plt.title(f"FoodBridge Bonus: HNSW vs Exact Search (n={n_vectors}, dim={dim})")
    plt.tight_layout()
    plot_path = plot_dir / "bonus_hnsw.png"
    plt.savefig(plot_path, dpi=150)
    print(f"Saved {csv_path} and {plot_path}")


if __name__ == "__main__":
    main()

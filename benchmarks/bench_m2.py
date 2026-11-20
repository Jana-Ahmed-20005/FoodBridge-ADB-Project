"""Milestone 2 Benchmarks — B+ Tree vs LSM Tree, Selectivity Crossover & Mixed Workloads.  Owner: P4

Usage:
  python -m benchmarks.bench_m2
  python -m benchmarks.bench_m2 --quick
"""
from __future__ import annotations

import argparse
import os
import random
import shutil
import tempfile

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from benchmarks.harness import run_experiment, save_environment, save_results
from data_gen.foodbridge_gen import build_schemas, generate_dataset
from engine.index.bplus_tree import BPlusTree
from engine.index.index_manager import IndexManager
from engine.index.lsm.lsm_tree import LSMTree
from engine.storage.buffer_pool import BufferPool
from engine.storage.disk_manager import DiskManager
from engine.storage.record import ColumnType
from engine.storage.heap_file import RID
from engine.table import Table


def bench_index_operations(donations: list[dict], schemas: dict, seed: int) -> list[dict]:
    results: list[dict] = []
    n = len(donations)
    rng = random.Random(seed)
    lookup_ids = [donations[rng.randrange(n)]["donation_id"] for _ in range(min(1000, n))]
    miss_ids = [n + 100_000 + i for i in range(min(1000, n))]

    # 1. Insert throughput: B+ Tree vs LSM Tree
    st_bp = {}

    def setup_bp_ins():
        d = tempfile.mkdtemp(prefix="fb_m2_bp_ins_")
        dm = DiskManager(d)
        bp = BufferPool(dm, num_frames=128, policy="lru")
        tree = BPlusTree("idx_don_bp", bp, key_type=ColumnType.INT)
        st_bp.update({"d": d, "dm": dm, "bp": bp, "tree": tree})

    def run_bp_ins():
        tree = st_bp["tree"]
        for i, row in enumerate(donations):
            tree.insert(row["donation_id"], (1 + i // 64, i % 64))
        st_bp["bp"].flush_all()
        m = {"workload": "bulk_insert", "structure": "BPlusTree", "disk_writes": st_bp["dm"].disk_writes}
        st_bp["dm"].close()
        shutil.rmtree(st_bp["d"], ignore_errors=True)
        return m

    results.append(run_experiment("insert_bplus", run_bp_ins, ops_per_run=n, setup_fn=setup_bp_ins))

    st_lsm = {}

    def setup_lsm_ins():
        d = tempfile.mkdtemp(prefix="fb_m2_lsm_ins_")
        tree = LSMTree("idx_don_lsm", d, memtable_entries=5000)
        st_lsm.update({"d": d, "tree": tree})

    def run_lsm_ins():
        tree = st_lsm["tree"]
        for i, row in enumerate(donations):
            tree.put(row["donation_id"], (1 + i // 64, i % 64))
        tree.flush()
        stats = tree.stats_dict()
        m = {"workload": "bulk_insert", "structure": "LSMTree", "disk_bytes": stats["disk_bytes"]}
        tree.close()
        shutil.rmtree(st_lsm["d"], ignore_errors=True)
        return m

    results.append(run_experiment("insert_lsm", run_lsm_ins, ops_per_run=n, setup_fn=setup_lsm_ins))

    # Build persistent indexes + HeapFile for lookup & range scan comparisons
    base_dir = tempfile.mkdtemp(prefix="fb_m2_lookup_")
    try:
        dm = DiskManager(base_dir)
        bp = BufferPool(dm, num_frames=128, policy="lru")
        tbl = Table("donations", schemas["donations"], bp, layout="row")
        bp_id = BPlusTree("idx_don_id", bp, key_type=ColumnType.INT)
        bp_exp = BPlusTree("idx_don_exp", bp, key_type=ColumnType.VARCHAR)
        lsm_id = LSMTree("lsm_don_id", os.path.join(base_dir, "lsm_id"), memtable_entries=2500)
        lsm_exp = LSMTree("lsm_don_exp", os.path.join(base_dir, "lsm_exp"), memtable_entries=2500)

        sorted_expiries = sorted(r["expires_at"] for r in donations)
        for row in donations:
            rid = tbl.insert(row)
            bp_id.insert(row["donation_id"], rid)
            bp_exp.insert(row["expires_at"], rid)
            lsm_id.put(row["donation_id"], rid)
            lsm_exp.put((row["expires_at"], rid[0], rid[1]), rid)

        lsm_id.flush()
        lsm_exp.flush()
        bp.flush_all()

        # 2. Point lookup hits (1,000 queries): B+ Tree vs LSM Tree vs Full Scan
        results.append(
            run_experiment(
                "point_hit_bplus",
                lambda: (
                    [tbl.get(bp_id.search(k)[0]) for k in lookup_ids]
                    and {"workload": "point_lookup_hit", "structure": "BPlusTree"}
                ),
                ops_per_run=len(lookup_ids),
            )
        )
        results.append(
            run_experiment(
                "point_hit_lsm",
                lambda: (
                    [tbl.get(RID(*lsm_id.get(k))) for k in lookup_ids]
                    and {"workload": "point_lookup_hit", "structure": "LSMTree"}
                ),
                ops_per_run=len(lookup_ids),
            )
        )

        # Negative point lookup (Bloom filter effectiveness on LSM)
        results.append(
            run_experiment(
                "point_miss_bplus",
                lambda: (
                    [bp_id.search(k) for k in miss_ids]
                    and {"workload": "point_lookup_miss", "structure": "BPlusTree"}
                ),
                ops_per_run=len(miss_ids),
            )
        )
        results.append(
            run_experiment(
                "point_miss_lsm_bloom",
                lambda: (
                    [lsm_id.get(k) for k in miss_ids]
                    and {"workload": "point_lookup_miss", "structure": "LSMTree_Bloom"}
                ),
                ops_per_run=len(miss_ids),
            )
        )

        # 3. Expiry window range scan (narrow 1% window): B+ Tree vs LSM Tree vs Full Scan
        lo_idx = int(0.40 * n)
        hi_idx = min(n - 1, lo_idx + max(1, int(0.01 * n)))
        lo_exp, hi_exp = sorted_expiries[lo_idx], sorted_expiries[hi_idx]

        results.append(
            run_experiment(
                "range_1pct_bplus",
                lambda: {
                    "workload": "expiry_range_1pct",
                    "structure": "BPlusTree",
                    "matched": len([tbl.get(r) for r in bp_exp.range_search(lo_exp, hi_exp)]),
                },
                ops_per_run=1,
            )
        )
        results.append(
            run_experiment(
                "range_1pct_lsm",
                lambda: {
                    "workload": "expiry_range_1pct",
                    "structure": "LSMTree",
                    "matched": len([
                        tbl.get(RID(*rid)) for _k, rid in lsm_exp.range_scan((lo_exp, 0, 0), (hi_exp, 0xFFFFFFFF, 0xFFFF))
                    ]),
                },
                ops_per_run=1,
            )
        )
        results.append(
            run_experiment(
                "range_1pct_fullscan",
                lambda: {
                    "workload": "expiry_range_1pct",
                    "structure": "FullScan",
                    "matched": len([
                        row for _rid, row in tbl.scan() if lo_exp <= row["expires_at"] <= hi_exp
                    ]),
                },
                ops_per_run=1,
            )
        )

        # 4. Mixed read/write workloads (90/10 read-heavy vs 10/90 write-heavy) + IndexManager rule
        for label, write_prob in (("read_heavy_90_10", 0.10), ("write_heavy_10_90", 0.90)):
            im = IndexManager()
            mixed_rng = random.Random(seed + 99)
            ops_total = min(2000, n)
            op_plan = [(mixed_rng.random() < write_prob, i) for i in range(ops_total)]
            for is_w, _ in op_plan:
                im.record("donations", "write" if is_w else "read")
            recommended = im.recommend("donations")

            results.append(
                run_experiment(
                    f"{label}_bplus",
                    lambda: (
                        [
                            bp_id.insert(n + 500_000 + i, (99, i % 100))
                            if is_w
                            else bp_id.search(donations[i % n]["donation_id"])
                            for is_w, i in op_plan
                        ]
                        and {"workload": label, "structure": "BPlusTree", "auto_recommended": recommended}
                    ),
                    ops_per_run=ops_total,
                )
            )
            results.append(
                run_experiment(
                    f"{label}_lsm",
                    lambda: (
                        [
                            lsm_id.put(n + 500_000 + i, (99, i % 100))
                            if is_w
                            else lsm_id.get(donations[i % n]["donation_id"])
                            for is_w, i in op_plan
                        ]
                        and {"workload": label, "structure": "LSMTree", "auto_recommended": recommended}
                    ),
                    ops_per_run=ops_total,
                )
            )

        lsm_id.close()
        lsm_exp.close()
        dm.close()
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)

    for r in results:
        print(f"[M2 Index] {r['workload']:20s} | {r['structure']:14s} | mean={r['mean_ms']:7.2f} ms | thr={r['throughput_ops_sec']:9.1f} ops/s")
    return results


def bench_selectivity_crossover(donations: list[dict], schemas: dict) -> list[dict]:
    """Compare B+ Tree range lookup + heap fetch vs Full Table Scan at 0.1%, 1%, 10%, 50% selectivity."""
    base_dir = tempfile.mkdtemp(prefix="fb_m2_sel_")
    results: list[dict] = []
    try:
        dm = DiskManager(base_dir)
        bp = BufferPool(dm, num_frames=128, policy="lru")
        tbl = Table("donations", schemas["donations"], bp, layout="row")
        bp_exp = BPlusTree("idx_sel_exp", bp, key_type=ColumnType.VARCHAR)

        sorted_expiries = sorted(r["expires_at"] for r in donations)
        n = len(donations)
        for row in donations:
            rid = tbl.insert(row)
            bp_exp.insert(row["expires_at"], rid)
        bp.flush_all()

        for sel_pct in (0.1, 1.0, 10.0, 50.0):
            span = max(1, int((sel_pct / 100.0) * n))
            lo_exp = sorted_expiries[0]
            hi_exp = sorted_expiries[min(n - 1, span - 1)]

            res_idx = run_experiment(
                f"sel_{sel_pct}_bplus",
                lambda: {
                    "selectivity_pct": sel_pct,
                    "access_path": "BPlusIndexScan",
                    "matched": len([tbl.get(r) for r in bp_exp.range_search(lo_exp, hi_exp)]),
                },
                ops_per_run=1,
            )
            res_scan = run_experiment(
                f"sel_{sel_pct}_fullscan",
                lambda: {
                    "selectivity_pct": sel_pct,
                    "access_path": "FullTableScan",
                    "matched": len([row for _rid, row in tbl.scan() if lo_exp <= row["expires_at"] <= hi_exp]),
                },
                ops_per_run=1,
            )
            results.extend([res_idx, res_scan])
            print(
                f"[M2 Selectivity] {sel_pct:4.1f}% | B+ Tree={res_idx['mean_ms']:6.2f} ms | "
                f"Full Scan={res_scan['mean_ms']:6.2f} ms"
            )
        dm.close()
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)
    return results


def plot_m2(idx_rows: list[dict], sel_rows: list[dict]) -> None:
    os.makedirs("benchmarks/plots", exist_ok=True)

    # Plot 1: B+ Tree vs LSM Tree across workloads
    workloads = ["bulk_insert", "point_lookup_hit", "point_lookup_miss", "read_heavy_90_10", "write_heavy_10_90"]
    wlabels = ["Bulk Insert", "Point Hit", "Point Miss\n(Bloom)", "Mixed 90/10\n(Read-Heavy)", "Mixed 10/90\n(Write-Heavy)"]
    bp_vals = [next(r["mean_ms"] for r in idx_rows if r["workload"] == w and r["structure"] == "BPlusTree") for w in workloads]
    lsm_vals = [
        next(r["mean_ms"] for r in idx_rows if r["workload"] == w and r["structure"] in ("LSMTree", "LSMTree_Bloom"))
        for w in workloads
    ]

    x = list(range(len(workloads)))
    width = 0.36
    fig, ax = plt.subplots(figsize=(10, 4.8))
    ax.bar([i - width / 2 for i in x], bp_vals, width, label="B+ Tree")
    ax.bar([i + width / 2 for i in x], lsm_vals, width, label="LSM Tree")
    ax.set_xticks(x)
    ax.set_xticklabels(wlabels)
    ax.set_ylabel("Mean Execution Time (ms) — lower is better")
    ax.set_title("Milestone 2: B+ Tree vs. LSM Tree Workload Comparison", fontweight="bold")
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig("benchmarks/plots/m2_indexes.png", dpi=160)
    plt.close(fig)

    # Plot 2: Index vs Full Scan Selectivity Crossover
    sels = [0.1, 1.0, 10.0, 50.0]
    idx_ms = [next(r["mean_ms"] for r in sel_rows if r["selectivity_pct"] == s and r["access_path"] == "BPlusIndexScan") for s in sels]
    scan_ms = [next(r["mean_ms"] for r in sel_rows if r["selectivity_pct"] == s and r["access_path"] == "FullTableScan") for s in sels]

    fig, ax = plt.subplots(figsize=(8.5, 4.6))
    ax.plot([f"{s}%" for s in sels], idx_ms, marker="o", linewidth=2.2, label="B+ Tree Range Scan + Heap Fetch")
    ax.plot([f"{s}%" for s in sels], scan_ms, marker="s", linewidth=2.2, label="Full Table Scan")
    ax.set_xlabel("Query Selectivity (% of Table Matched)")
    ax.set_ylabel("Mean Execution Time (ms)")
    ax.set_title("Milestone 2: Index vs. Full Table Scan Selectivity Crossover", fontweight="bold")
    ax.grid(True, alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig("benchmarks/plots/m2_selectivity.png", dpi=160)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="Run smaller dataset for rapid verification")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    n_don = 2_000 if args.quick else 5_000
    schemas = build_schemas()
    data = generate_dataset(donations=n_don, readings=1_000, seed=args.seed)

    save_environment(seed=args.seed, extra={"m2_donations": n_don})
    idx_rows = bench_index_operations(data["donations"], schemas, args.seed)
    sel_rows = bench_selectivity_crossover(data["donations"], schemas)

    save_results(idx_rows, "m2_indexes.csv")
    save_results(sel_rows, "m2_selectivity.csv")
    plot_m2(idx_rows, sel_rows)
    print("Saved M2 CSVs to benchmarks/results/ and charts to benchmarks/plots/.")


if __name__ == "__main__":
    main()


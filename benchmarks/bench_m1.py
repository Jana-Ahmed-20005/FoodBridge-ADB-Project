"""Milestone 1 Benchmarks — Buffer Replacement Policies & Row vs Column Layouts.  Owner: P4

Usage:
  python -m benchmarks.bench_m1
  python -m benchmarks.bench_m1 --quick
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
from engine.storage.buffer_pool import BufferPool
from engine.storage.disk_manager import DiskManager
from engine.table import Table


def _build_zipf_workload(rids: list, n_queries: int, seed: int) -> list:
    rng = random.Random(seed)
    hot_count = max(1, int(0.05 * len(rids)))
    hot_rids = rids[:hot_count]
    cold_rids = rids[hot_count:] or rids
    queries = []
    for _ in range(n_queries):
        if rng.random() < 0.80:
            queries.append(hot_rids[rng.randrange(len(hot_rids))])
        else:
            queries.append(cold_rids[rng.randrange(len(cold_rids))])
    return queries


def _build_uniform_workload(rids: list, n_queries: int, seed: int) -> list:
    rng = random.Random(seed)
    return [rids[rng.randrange(len(rids))] for _ in range(n_queries)]


def bench_replacement_policies(donations: list[dict], schema, seed: int, n_queries: int) -> list[dict]:
    base_dir = tempfile.mkdtemp(prefix="fb_m1_repl_")
    try:
        dm_init = DiskManager(base_dir)
        bp_init = BufferPool(dm_init, num_frames=128, policy="lru")
        tbl_init = Table("donations", schema, bp_init, layout="row")
        rids = [tbl_init.insert(row) for row in donations]
        bp_init.flush_all()
        dm_init.close()

        zipf_q = _build_zipf_workload(rids, n_queries, seed)
        unif_q = _build_uniform_workload(rids, n_queries, seed + 1)

        results: list[dict] = []
        for frames in (16, 64, 256):
            for policy in ("lru", "fifo", "clock"):
                for pattern, workload in (
                    ("zipfian_hot_set", zipf_q),
                    ("uniform_random", unif_q),
                    ("sequential_flood", None),
                ):
                    state = {}

                    def setup():
                        dm = DiskManager(base_dir)
                        bp = BufferPool(dm, num_frames=frames, policy=policy)
                        tbl = Table("donations", schema, bp, layout="row")
                        dm.reset_stats()
                        bp.reset_stats()
                        state["dm"] = dm
                        state["bp"] = bp
                        state["tbl"] = tbl

                    def run():
                        tbl = state["tbl"]
                        bp = state["bp"]
                        dm = state["dm"]
                        if pattern == "sequential_flood":
                            for _ in range(3):
                                for _item in tbl.scan():
                                    pass
                        else:
                            for rid in workload:
                                tbl.get(rid)
                        metrics = {
                            "policy": policy.upper(),
                            "frames": frames,
                            "pattern": pattern,
                            "hit_ratio": round(bp.stats.hit_ratio, 4),
                            "hits": bp.stats.hits,
                            "misses": bp.stats.misses,
                            "evictions": bp.stats.evictions,
                            "disk_reads": dm.disk_reads,
                        }
                        dm.close()
                        return metrics

                    ops_count = (len(rids) * 3) if pattern == "sequential_flood" else len(workload)
                    res = run_experiment(
                        f"{pattern}_{policy}_f{frames}",
                        run,
                        ops_per_run=ops_count,
                        setup_fn=setup,
                    )
                    results.append(res)
                    print(
                        f"[M1 Policy] {pattern:17s} | {policy.upper():5s} | frames={frames:3d} | "
                        f"hit_ratio={res['hit_ratio']:.3f} | reads={res['disk_reads']:5d} | {res['mean_ms']:7.2f} ms"
                    )
        return results
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


def bench_layouts(donations: list[dict], readings: list[dict], schemas: dict, seed: int) -> list[dict]:
    base_dir = tempfile.mkdtemp(prefix="fb_m1_layout_")
    try:
        row_dir = os.path.join(base_dir, "row")
        col_dir = os.path.join(base_dir, "col")

        dm_r = DiskManager(row_dir)
        bp_r = BufferPool(dm_r, num_frames=128, policy="lru")
        don_row = Table("donations", schemas["donations"], bp_r, layout="row")
        don_rids = [don_row.insert(r) for r in donations]
        read_row = Table("temperature_readings", schemas["temperature_readings"], bp_r, layout="row")
        for r in readings:
            read_row.insert(r)
        bp_r.flush_all()
        dm_r.close()

        dm_c = DiskManager(col_dir)
        bp_c = BufferPool(dm_c, num_frames=128, policy="lru")
        don_col = Table("donations", schemas["donations"], bp_c, layout="column")
        for r in donations:
            don_col.insert(r)
        read_col = Table("temperature_readings", schemas["temperature_readings"], bp_c, layout="column")
        for r in readings:
            read_col.insert(r)
        bp_c.flush_all()
        dm_c.close()

        rng = random.Random(seed)
        sample_indices = [rng.randrange(len(donations)) for _ in range(min(1000, len(donations)))]

        results: list[dict] = []

        # 1. Analytical aggregation: SUM(original_kg) on donations
        for layout, ddir in (("row", row_dir), ("column", col_dir)):
            st = {}

            def setup_sum():
                dm = DiskManager(ddir)
                bp = BufferPool(dm, num_frames=64, policy="lru")
                tbl = Table("donations", schemas["donations"], bp, layout=layout)
                dm.reset_stats()
                bp.reset_stats()
                st["dm"], st["bp"], st["tbl"] = dm, bp, tbl

            def run_sum():
                total = 0.0
                for item in st["tbl"].scan(columns=["original_kg"]):
                    r = item[1] if isinstance(item, tuple) else item
                    total += r["original_kg"]
                m = {"query": "sum_original_kg", "layout": layout, "disk_reads": st["dm"].disk_reads, "checksum": round(total, 2)}
                st["dm"].close()
                return m

            results.append(run_experiment(f"sum_original_kg_{layout}", run_sum, ops_per_run=len(donations), setup_fn=setup_sum))

        # 2. Analytical aggregation: AVG(temp_c) on temperature_readings
        for layout, ddir in (("row", row_dir), ("column", col_dir)):
            st = {}

            def setup_avg():
                dm = DiskManager(ddir)
                bp = BufferPool(dm, num_frames=64, policy="lru")
                tbl = Table("temperature_readings", schemas["temperature_readings"], bp, layout=layout)
                dm.reset_stats()
                bp.reset_stats()
                st["dm"], st["bp"], st["tbl"] = dm, bp, tbl

            def run_avg():
                total = 0.0
                cnt = 0
                for item in st["tbl"].scan(columns=["temp_c"]):
                    r = item[1] if isinstance(item, tuple) else item
                    total += r["temp_c"]
                    cnt += 1
                avg = total / cnt if cnt else 0.0
                m = {"query": "avg_temp_c", "layout": layout, "disk_reads": st["dm"].disk_reads, "checksum": round(avg, 3)}
                st["dm"].close()
                return m

            results.append(run_experiment(f"avg_temp_c_{layout}", run_avg, ops_per_run=len(readings), setup_fn=setup_avg))

        # 3. Point lookup of full record (1,000 lookups)
        for layout, ddir in (("row", row_dir), ("column", col_dir)):
            st = {}

            def setup_pt():
                dm = DiskManager(ddir)
                bp = BufferPool(dm, num_frames=64, policy="lru")
                tbl = Table("donations", schemas["donations"], bp, layout=layout)
                dm.reset_stats()
                bp.reset_stats()
                st["dm"], st["bp"], st["tbl"] = dm, bp, tbl

            def run_pt():
                tbl = st["tbl"]
                if layout == "row":
                    for idx in sample_indices:
                        tbl.get(don_rids[idx])
                else:
                    for idx in sample_indices:
                        tbl.get(idx)
                m = {"query": "point_lookup_1k", "layout": layout, "disk_reads": st["dm"].disk_reads}
                st["dm"].close()
                return m

            results.append(run_experiment(f"point_lookup_{layout}", run_pt, ops_per_run=len(sample_indices), setup_fn=setup_pt))

        # 4. Bulk insert of donations
        for layout in ("row", "column"):
            st = {}

            def setup_ins():
                tdir = tempfile.mkdtemp(prefix=f"fb_ins_{layout}_")
                dm = DiskManager(tdir)
                bp = BufferPool(dm, num_frames=64, policy="lru")
                tbl = Table("donations", schemas["donations"], bp, layout=layout)
                st["tdir"], st["dm"], st["bp"], st["tbl"] = tdir, dm, bp, tbl

            def run_ins():
                tbl = st["tbl"]
                for r in donations:
                    tbl.insert(r)
                st["bp"].flush_all()
                m = {"query": "bulk_insert", "layout": layout, "disk_writes": st["dm"].disk_writes}
                st["dm"].close()
                shutil.rmtree(st["tdir"], ignore_errors=True)
                return m

            results.append(run_experiment(f"bulk_insert_{layout}", run_ins, ops_per_run=len(donations), setup_fn=setup_ins))

        for r in results:
            print(f"[M1 Layout] {r['query']:18s} | {r['layout']:6s} | mean={r['mean_ms']:7.2f} ms | reads={r.get('disk_reads', 0)}")
        return results
    finally:
        shutil.rmtree(base_dir, ignore_errors=True)


def plot_m1(repl_rows: list[dict], layout_rows: list[dict]) -> None:
    os.makedirs("benchmarks/plots", exist_ok=True)

    patterns = ["zipfian_hot_set", "uniform_random", "sequential_flood"]
    titles = ["Zipfian Hot Set (80/5 Skew)", "Uniform Random", "Sequential Scan Flood"]
    frames_list = [16, 64, 256]
    policies = ["LRU", "FIFO", "CLOCK"]

    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5), sharey=True)
    for ax, pat, title in zip(axes, patterns, titles):
        for pol in policies:
            ys = [
                next(r["hit_ratio"] for r in repl_rows if r["pattern"] == pat and r["policy"] == pol and r["frames"] == f)
                for f in frames_list
            ]
            ax.plot([str(f) for f in frames_list], ys, marker="o", linewidth=2, label=pol)
        ax.set_title(title)
        ax.set_xlabel("Buffer Pool Frames")
        ax.grid(True, alpha=0.3)
    axes[0].set_ylabel("Cache Hit Ratio")
    axes[0].set_ylim(0, 1.05)
    axes[-1].legend(title="Policy")
    fig.suptitle("Milestone 1: Buffer Pool Replacement Policy Comparison", fontweight="bold")
    fig.tight_layout()
    fig.savefig("benchmarks/plots/m1_replacement.png", dpi=160)
    plt.close(fig)

    queries = ["sum_original_kg", "avg_temp_c", "point_lookup_1k", "bulk_insert"]
    labels = ["SUM(original_kg)\n[Analytics]", "AVG(temp_c)\n[Analytics]", "1,000 Point Lookups\n[OLTP Read]", "Bulk Insert\n[OLTP Write]"]
    row_means = [next(r["mean_ms"] for r in layout_rows if r["query"] == q and r["layout"] == "row") for q in queries]
    col_means = [next(r["mean_ms"] for r in layout_rows if r["query"] == q and r["layout"] == "column") for q in queries]

    x = list(range(len(queries)))
    width = 0.36
    fig, ax = plt.subplots(figsize=(9, 4.8))
    ax.bar([i - width / 2 for i in x], row_means, width, label="Row Layout (HeapFile)")
    ax.bar([i + width / 2 for i in x], col_means, width, label="Column Layout (ColumnStore)")
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_yscale("log")
    ax.set_ylabel("Mean Execution Time (ms, log scale) — lower is better")
    ax.set_title("Milestone 1: Row vs. Column Storage Layout Performance", fontweight="bold")
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig("benchmarks/plots/m1_layouts.png", dpi=160)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="Run smaller dataset for rapid verification")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    n_don = 4_000 if args.quick else 25_000
    n_lay = 600 if args.quick else 1_200
    n_queries = 2_000 if args.quick else 8_000

    schemas = build_schemas()
    data = generate_dataset(donations=n_don, readings=n_lay, seed=args.seed)

    save_environment(seed=args.seed, extra={"m1_donations": n_don, "m1_layout_rows": n_lay, "m1_queries": n_queries})
    repl_rows = bench_replacement_policies(data["donations"], schemas["donations"], args.seed, n_queries)
    layout_rows = bench_layouts(data["donations"][:n_lay], data["temperature_readings"][:n_lay], schemas, args.seed)

    save_results(repl_rows, "m1_replacement.csv")
    save_results(layout_rows, "m1_layouts.csv")
    plot_m1(repl_rows, layout_rows)
    print("Saved M1 CSVs to benchmarks/results/ and charts to benchmarks/plots/.")


if __name__ == "__main__":
    main()


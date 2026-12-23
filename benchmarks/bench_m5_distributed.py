"""Benchmark M5 distributed components: ShardManager/ShardRouter and Raft Cluster."""
import csv
import time
from pathlib import Path

from engine.distributed.raft import Cluster
from engine.distributed.router import ShardRouter
from engine.distributed.sharding import ShardManager


def run_benchmarks() -> list[dict]:
    results = []

    # 1. Shard routing latency
    sm = ShardManager()
    regions = ["Cairo", "Giza", "Alexandria", "Luxor"]
    for idx, r in enumerate(regions):
        sid = f"shard_{idx}"
        sm.add_shard(sid, f"node_{idx}")
        sm.assign_region(r, sid)

    clients = {f"shard_{idx}": {} for idx in range(len(regions))}
    router = ShardRouter(sm, clients)

    n_ops = 10000
    t0 = time.perf_counter()
    for i in range(n_ops):
        router.route_region(regions[i % len(regions)])
    route_us = ((time.perf_counter() - t0) * 1e6) / n_ops
    results.append({"metric": "shard_route_avg_us", "value": round(route_us, 3)})

    # 2. Raft leader election + replicated writes
    cluster = Cluster(node_ids=("A", "B", "C", "D", "E"), seed=9)
    t0 = time.perf_counter()
    cluster.run_until(lambda: len(cluster.leaders()) == 1, limit=500)
    election_ms = (time.perf_counter() - t0) * 1000.0
    leaders = cluster.leaders()
    results.append({"metric": "raft_election_ms", "value": round(election_ms, 3)})
    results.append({"metric": "raft_leader_count", "value": len(leaders)})

    if leaders:
        leader_id = leaders[0]
        t0 = time.perf_counter()
        for i in range(20):
            cluster.write(leader_id, f"k{i}", f"v{i}")
            cluster.run(25)
        write_ms = (time.perf_counter() - t0) * 1000.0 / 20.0
        results.append({"metric": "raft_avg_write_ms", "value": round(write_ms, 3)})

    out_csv = Path("benchmarks/m5_results.csv")
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["metric", "value"])
        writer.writeheader()
        writer.writerows(results)

    print("M5 Distributed Benchmark Results:")
    for r in results:
        print(f"  {r['metric']}: {r['value']}")
    print(f"Saved to {out_csv}")
    return results


if __name__ == "__main__":
    run_benchmarks()

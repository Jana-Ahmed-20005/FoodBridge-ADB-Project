"""Shared benchmark harness.  Owner: P4

Protocol: 1 warm-up + 5 measured runs; mean, std, p50, p95; writes CSV to benchmarks/results/.
"""
import csv
import os
import platform
import statistics
import time


def environment_info() -> dict:
    return {"python": platform.python_version(), "os": platform.platform(),
            "machine": platform.machine(), "processor": platform.processor()}


def run_experiment(name: str, fn, warmup: int = 1, runs: int = 5) -> dict:
    for _ in range(warmup):
        fn()
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000)
    times_sorted = sorted(times)
    return {
        "experiment": name,
        "mean_ms": statistics.mean(times),
        "std_ms": statistics.stdev(times) if len(times) > 1 else 0.0,
        "p50_ms": statistics.median(times),
        "p95_ms": times_sorted[min(len(times) - 1, int(0.95 * len(times)))],
        "runs": runs,
    }


def save_results(rows: list[dict], file_name: str) -> None:
    os.makedirs("benchmarks/results", exist_ok=True)
    path = os.path.join("benchmarks/results", file_name)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

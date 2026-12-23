"""Shared benchmark harness.  Owner: P4

Protocol: 1 warm-up + 5 measured runs; mean, std, p50, p95, throughput;
writes CSV + environment.json to benchmarks/results/.
"""
from __future__ import annotations

import csv
import json
import os
import platform
import statistics
import time
from typing import Callable


def environment_info(seed: int = 42, extra: dict | None = None) -> dict:
    info = {
        "python": platform.python_version(),
        "os": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "seed": seed,
    }
    if extra:
        info.update(extra)
    return info


def save_environment(seed: int = 42, extra: dict | None = None, file_name: str = "environment.json") -> None:
    os.makedirs("benchmarks/results", exist_ok=True)
    path = os.path.join("benchmarks/results", file_name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(environment_info(seed=seed, extra=extra), f, indent=2)


def run_experiment(
    name: str,
    fn: Callable[[], dict | None],
    ops_per_run: int = 1,
    warmup: int = 1,
    runs: int = 5,
    setup_fn: Callable[[], None] | None = None,
) -> dict:
    for _ in range(warmup):
        if setup_fn is not None:
            setup_fn()
        fn()

    times: list[float] = []
    last_metrics: dict = {}
    for _ in range(runs):
        if setup_fn is not None:
            setup_fn()
        t0 = time.perf_counter()
        res = fn()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        times.append(elapsed_ms)
        if isinstance(res, dict):
            last_metrics = res

    times_sorted = sorted(times)
    mean_ms = statistics.mean(times)
    std_ms = statistics.stdev(times) if len(times) > 1 else 0.0
    p50_ms = statistics.median(times)
    p95_idx = min(len(times_sorted) - 1, max(0, int(0.95 * len(times_sorted)) - 1))
    p95_ms = times_sorted[p95_idx]
    throughput = (ops_per_run / (mean_ms / 1000.0)) if mean_ms > 0 else 0.0

    row = {
        "experiment": name,
        "ops": ops_per_run,
        "mean_ms": round(mean_ms, 3),
        "std_ms": round(std_ms, 3),
        "p50_ms": round(p50_ms, 3),
        "p95_ms": round(p95_ms, 3),
        "throughput_ops_sec": round(throughput, 1),
        "runs": runs,
    }
    row.update(last_metrics)
    return row


def save_results(rows: list[dict], file_name: str) -> str:
    os.makedirs("benchmarks/results", exist_ok=True)
    path = os.path.join("benchmarks/results", file_name)
    if not rows:
        return path
    fieldnames: list[str] = []
    for r in rows:
        for k in r.keys():
            if k not in fieldnames:
                fieldnames.append(k)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)
    return path

"""Command-line client for FoodBridge DB.
Usage: python cli.py --data-dir data/ --buffer-frames 64 --policy lru
"""
from __future__ import annotations

import argparse

from engine.query.executor import DatabaseEngine
from engine.query.tokenizer import QuerySyntaxError


def main():
    ap = argparse.ArgumentParser(description="FoodBridge DB CLI (M2)")
    ap.add_argument("--data-dir", default="data/")
    ap.add_argument("--buffer-frames", type=int, default=64)
    ap.add_argument("--policy", choices=["lru", "fifo", "clock"], default="lru")
    ap.add_argument("--load-csv", default=None, help="Optional directory of generated CSVs to import")
    ap.add_argument("--sql", default=None, help="Run a single SQL statement and exit")
    args = ap.parse_args()

    with DatabaseEngine(data_dir=args.data_dir, buffer_frames=args.buffer_frames, policy=args.policy) as db:
        if args.load_csv:
            counts = db.load_csv_dir(args.load_csv)
            print(f"Loaded CSV tables: {counts}")

        if args.sql:
            res = db.execute(args.sql)
            print(f"Plan: {res.plan}")
            if res.message:
                print(res.message)
            for row in res.rows[:20]:
                print(row)
            if len(res.rows) > 20:
                print(f"... ({len(res.rows)} total rows)")
            return

        print("FoodBridge DB — type SQL-like commands, 'tables', 'stats', or 'exit'.")
        while True:
            try:
                line = input("fbdb> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            cmd = line.rstrip(";").strip().lower()
            if cmd in ("exit", "quit", ".exit", ".quit"):
                break
            if cmd in ("stats", ".stats"):
                print(f"BufferPool: {db.bp.stats} | Disk reads={db.disk.disk_reads}, writes={db.disk.disk_writes}")
                continue
            if cmd in ("tables", ".tables", "show tables"):
                print(f"Tables: {sorted(db.tables.keys())}")
                continue
            try:
                res = db.execute(line)
                print(f"Plan: {res.plan}")
                if res.message:
                    print(res.message)
                for row in res.rows[:20]:
                    print(row)
                if len(res.rows) > 20:
                    print(f"... ({len(res.rows)} total rows)")
            except (QuerySyntaxError, KeyError, ValueError) as exc:
                print(f"Error: {exc}")


if __name__ == "__main__":
    main()

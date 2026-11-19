"""Command-line client for FoodBridge DB.
Usage: python cli.py --data-dir data/ --buffer-frames 64 --policy lru
"""
import argparse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/")
    ap.add_argument("--buffer-frames", type=int, default=64)
    ap.add_argument("--policy", choices=["lru", "fifo", "clock"], default="lru")
    args = ap.parse_args()
    print("FoodBridge DB — type SQL-like commands, or 'exit'.")
    raise NotImplementedError


if __name__ == "__main__":
    main()

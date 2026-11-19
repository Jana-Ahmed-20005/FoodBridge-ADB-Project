"""Immutable sorted file.  Owner: P2

| Data blocks | Sparse index (first key per block) | Bloom filter | Footer |
"""
from typing import Iterator


class SSTable:
    def __init__(self, path: str):
        self.path = path

    @classmethod
    def write(cls, path: str, sorted_items) -> "SSTable": raise NotImplementedError
    def get(self, key): raise NotImplementedError
    def scan(self, lo=None, hi=None) -> Iterator: raise NotImplementedError

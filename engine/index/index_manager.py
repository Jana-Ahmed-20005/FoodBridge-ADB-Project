"""Workload-based index selection.  Owner: P3

Documented rule:
  write_ratio > 0.6                -> "lsm"
  otherwise, or range_ratio > 0.3  -> "bplus"
"""
from dataclasses import dataclass

WRITE_THRESHOLD = 0.6
RANGE_THRESHOLD = 0.3


@dataclass
class WorkloadStats:
    reads: int = 0
    writes: int = 0
    range_queries: int = 0


class IndexManager:
    def __init__(self):
        self.stats: dict[str, WorkloadStats] = {}

    def record(self, table: str, op: str) -> None:
        """op in {'read', 'write', 'range'}"""
        raise NotImplementedError

    def recommend(self, table: str) -> str:
        raise NotImplementedError

"""P3 API bridge for P1's transport-independent ShardRouter."""
from __future__ import annotations


class RoutedOperations:
    """Region-scoped operations delegated to injected ShardRouter clients.

    Shard clients must implement insert(table_name, record), get(table_name,
    key), and scan(table_name, **kwargs). The meaning of `key` is defined by
    the shard client (for example, a primary-key value or storage RID).
    """
    def __init__(self, router):
        self.router = router

    def insert(self, table_name: str, record: dict):
        if "region_id" not in record:
            raise ValueError("region-based insert requires region_id")
        return self.router.insert(table_name, record)

    def get(self, region_id, table_name: str, key):
        return self.router.get(region_id, table_name, key)

    def scan_region(self, region_id, table_name: str, **filters):
        return self.router.scan_region(region_id, table_name, **filters)

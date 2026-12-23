"""Storage-side request routing using region_id as the shard key."""
from __future__ import annotations
from .sharding import ShardManager, ShardError

class ShardRouter:
    def __init__(self, shard_manager: ShardManager, shard_clients: dict):
        self.manager = shard_manager
        self.clients = dict(shard_clients)

    def route_region(self, region_id):
        shard = self.manager.owner_of(region_id)
        try: return self.clients[shard.shard_id]
        except KeyError: raise ShardError(f"no client registered for shard {shard.shard_id!r}") from None

    def route_record(self, record: dict):
        if not isinstance(record, dict) or "region_id" not in record:
            raise ValueError("record must contain region_id")
        return self.route_region(record["region_id"])

    def insert(self, table_name: str, record: dict):
        client = self.route_record(record)
        if hasattr(client, "insert"):
            try: return client.insert(table_name, record)
            except TypeError: return client.insert(record)
        if callable(client): return client("insert", table_name, record)
        raise TypeError("shard client must provide insert() or be callable")

    def get(self, region_id, table_name: str, key, *, key_name: str | None = None):
        client = self.route_region(region_id)
        if hasattr(client, "get"):
            try: return client.get(table_name, key)
            except TypeError: return client.get(key)
        if callable(client): return client("get", table_name, key, key_name=key_name)
        raise TypeError("shard client must provide get() or be callable")

    def scan_region(self, region_id, table_name: str, **kwargs):
        client = self.route_region(region_id)
        if not hasattr(client, "scan"): raise TypeError("shard client must provide scan()")
        try: return client.scan(table_name, **kwargs)
        except TypeError: return client.scan(**kwargs)

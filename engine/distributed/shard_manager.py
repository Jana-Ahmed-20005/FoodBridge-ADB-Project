"""Compatibility import for the shard metadata manager."""
from .sharding import Shard, ShardManager, ShardError, UnknownRegionError, DuplicateShardError
__all__ = ["Shard", "ShardManager", "ShardError", "UnknownRegionError", "DuplicateShardError"]

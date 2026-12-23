"""Region-based shard metadata and ownership (P1, M5)."""
from __future__ import annotations
import json, os, tempfile, threading
from dataclasses import dataclass, asdict

class ShardError(Exception): pass
class UnknownRegionError(ShardError): pass
class DuplicateShardError(ShardError): pass

@dataclass(frozen=True)
class Shard:
    shard_id: str
    node_id: str
    data_dir: str | None = None

class ShardManager:
    """Persistent mapping of region_id -> shard_id plus shard ownership."""
    def __init__(self, metadata_path: str | None = None):
        self.metadata_path = os.fspath(metadata_path) if metadata_path else None
        self.shards: dict[str, Shard] = {}
        self.region_owners: dict[str, str] = {}
        self._lock = threading.RLock()
        if self.metadata_path and os.path.exists(self.metadata_path): self.load()

    def add_shard(self, shard_id: str, node_id: str, data_dir: str | None = None) -> Shard:
        if not shard_id or not node_id: raise ValueError("shard_id and node_id are required")
        with self._lock:
            if shard_id in self.shards: raise DuplicateShardError(f"shard already exists: {shard_id}")
            shard = Shard(str(shard_id), str(node_id), data_dir)
            self.shards[shard.shard_id] = shard
            self.save()
            return shard

    def assign_region(self, region_id, shard_id: str) -> None:
        region = str(region_id)
        with self._lock:
            if shard_id not in self.shards: raise ShardError(f"unknown shard: {shard_id}")
            self.region_owners[region] = shard_id
            self.save()

    def move_region(self, region_id, shard_id: str) -> None:
        self.assign_region(region_id, shard_id)

    def owner_of(self, region_id) -> Shard:
        region = str(region_id)
        try: shard_id = self.region_owners[region]
        except KeyError: raise UnknownRegionError(f"no shard owns region_id={region!r}") from None
        return self.shards[shard_id]

    def shard_id_for(self, region_id) -> str:
        return self.owner_of(region_id).shard_id

    def save(self) -> None:
        if not self.metadata_path: return
        parent = os.path.dirname(os.path.abspath(self.metadata_path)); os.makedirs(parent, exist_ok=True)
        payload = {"version": 1, "shards": [asdict(s) for s in self.shards.values()], "region_owners": self.region_owners}
        fd, tmp = tempfile.mkstemp(prefix=".shards-", dir=parent, text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, sort_keys=True, indent=2); f.flush(); os.fsync(f.fileno())
            os.replace(tmp, self.metadata_path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)

    def load(self) -> None:
        with open(self.metadata_path, encoding="utf-8") as f: payload = json.load(f)
        if payload.get("version") != 1: raise ShardError("unsupported shard metadata version")
        shards = {item["shard_id"]: Shard(**item) for item in payload.get("shards", [])}
        owners = {str(k): str(v) for k, v in payload.get("region_owners", {}).items()}
        if any(owner not in shards for owner in owners.values()): raise ShardError("metadata references an unknown shard")
        self.shards, self.region_owners = shards, owners

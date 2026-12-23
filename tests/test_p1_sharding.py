import pytest
from engine.distributed.sharding import ShardManager, UnknownRegionError, DuplicateShardError
from engine.distributed.router import ShardRouter

def test_shard_ownership_and_persistence(tmp_path):
    path = tmp_path / "shards.json"
    m = ShardManager(path); m.add_shard("s1", "node-a"); m.add_shard("s2", "node-b")
    m.assign_region(10, "s1"); m.assign_region(20, "s2")
    assert m.shard_id_for(10) == "s1"
    with pytest.raises(UnknownRegionError): m.owner_of(99)
    with pytest.raises(DuplicateShardError): m.add_shard("s1", "node-x")
    loaded = ShardManager(path)
    assert loaded.owner_of(20).node_id == "node-b"

def test_router_sends_records_to_correct_region_shard(tmp_path):
    m = ShardManager(tmp_path / "meta.json")
    m.add_shard("north", "n1"); m.add_shard("south", "n2")
    m.assign_region("N", "north"); m.assign_region("S", "south")
    class Client:
        def __init__(self): self.rows = []
        def insert(self, table, row): self.rows.append((table, row)); return len(self.rows)
    north, south = Client(), Client()
    router = ShardRouter(m, {"north": north, "south": south})
    router.insert("donations", {"region_id": "N", "id": 1})
    router.insert("donations", {"region_id": "S", "id": 2})
    assert len(north.rows) == len(south.rows) == 1
    with pytest.raises(ValueError): router.route_record({"id": 1})

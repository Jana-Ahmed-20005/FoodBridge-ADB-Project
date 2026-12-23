"""Raft-backed shard replication compatible with P1 ShardRouter (M5/M6 - P2)."""
import copy

from .raft import Cluster
from .router import ShardRouter


class ReplicationError(RuntimeError):
    pass


class ReplicatedShard:
    def __init__(self, shard_id, node_ids=("n1", "n2", "n3"), *, seed=42):
        self.shard_id = shard_id
        self.cluster = Cluster(node_ids=node_ids, seed=seed)
        self._seq = 0

    def ensure_leader(self, limit=5000):
        self.cluster.run_until(lambda: len(self.cluster.leaders()) == 1, limit=limit)
        leaders = self.cluster.leaders()
        if not leaders:
            raise ReplicationError(f"Shard {self.shard_id!r} has no leader")
        return leaders[0]

    def _record_key(self, table_name, record):
        for col in ("id", f"{table_name}_id", f"{table_name.rstrip('s')}_id"):
            if record.get(col) is not None:
                return record[col]
        self._seq += 1
        return f"row-{self._seq}"

    def _commit(self, command, limit=5000):
        leader = self.ensure_leader(limit=limit)
        term = self.cluster.nodes[leader].current_term
        idx = self.cluster.append_command(leader, command)
        if idx is None:
            raise ReplicationError(f"Leader {leader!r} rejected command")
        ok = self.cluster.run_until(lambda: self.cluster.is_committed(leader, idx, term), limit=limit)
        if not ok:
            raise ReplicationError(f"Command {idx} failed to commit on {self.shard_id!r}")
        return idx

    def insert(self, table_name, record, *, key=None):
        rec_key = self._record_key(table_name, record) if key is None else key
        self._commit(("insert", table_name, rec_key, copy.deepcopy(record)))
        return rec_key

    def delete(self, table_name, key):
        self._commit(("delete", table_name, key))
        return True

    def get(self, table_name, key, *, linearizable=True):
        leader = self.ensure_leader()
        node = self.cluster.nodes[leader]
        if linearizable and not node.has_lease(self.cluster.now):
            self.cluster.run(self.cluster.heartbeat_interval + 2 * self.cluster.network.delay[1])
            leader = self.ensure_leader()
            node = self.cluster.nodes[leader]
        row = node.tables.get(table_name, {}).get(key)
        return copy.deepcopy(row) if row is not None else None

    def scan(self, table_name, **filters):
        leader = self.ensure_leader()
        rows = self.cluster.nodes[leader].tables.get(table_name, {}).values()
        return [copy.deepcopy(r) for r in rows if all(r.get(k) == v for k, v in filters.items())]

    def fail_leader(self):
        leader = self.ensure_leader()
        self.cluster.stop(leader)
        return leader

    def recover_node(self, node_id, sync_ticks=300):
        self.cluster.start(node_id)
        self.cluster.run(sync_ticks)

    def sync_all(self, ticks=200):
        self.cluster.run(ticks)

    def check_consistency(self, table_name=None):
        live = [n for nid, n in self.cluster.nodes.items() if nid not in self.cluster.stopped]
        if len(live) <= 1:
            return True
        ref = live[0]
        for node in live[1:]:
            if table_name is not None:
                if node.tables.get(table_name, {}) != ref.tables.get(table_name, {}):
                    return False
            elif node.tables != ref.tables or node.kv != ref.kv:
                return False
        return True


def build_replicated_router(shard_manager, *, replicas_per_shard=3, seed=42):
    """Wrap every shard in shard_manager with a ReplicatedShard and return a ShardRouter."""
    clients = {}
    for i, shard_id in enumerate(sorted(shard_manager.shards)):
        nodes = tuple(f"{shard_id}-n{j + 1}" for j in range(replicas_per_shard))
        clients[shard_id] = ReplicatedShard(shard_id, node_ids=nodes, seed=seed + i)
    return ShardRouter(shard_manager, clients)

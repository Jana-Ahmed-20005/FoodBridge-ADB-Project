"""Raft-backed shard replication and durable 2PC participant (M5/M6 - P2)."""
import copy
import json
import os

from .raft import Cluster
from .router import ShardRouter


class ReplicationError(RuntimeError):
    pass


class ReplicatedShard:
    """Replicated shard over Raft that also acts as a durable 2PC participant."""

    def __init__(
        self,
        shard_id: str,
        node_ids=("n1", "n2", "n3"),
        *,
        seed: int = 42,
        participant_id: str | None = None,
        journal_path: str | None = None,
    ):
        self.shard_id = shard_id
        self.participant_id = participant_id or shard_id
        self.journal_path = os.fspath(journal_path) if journal_path else None
        self.cluster = Cluster(node_ids=node_ids, seed=seed)
        self._seq = 0
        if self.journal_path:
            os.makedirs(os.path.dirname(os.path.abspath(self.journal_path)), exist_ok=True)
            if os.path.exists(self.journal_path):
                self._replay_journal()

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

    def _lock_key(self, cmd):
        op = cmd[0]
        if op == "set":
            return ("__kv__", str(cmd[1]))
        if op in ("insert", "delete"):
            return (str(cmd[1]), str(cmd[2]))
        raise ValueError(f"Unsupported command for staging: {cmd!r}")

    def _normalize_cmd(self, command):
        cmd = tuple(command)
        op = cmd[0]
        if op == "set" and len(cmd) == 3:
            return ("set", cmd[1], copy.deepcopy(cmd[2]))
        if op == "insert" and len(cmd) == 3 and isinstance(cmd[2], dict):
            key = self._record_key(cmd[1], cmd[2])
            return ("insert", cmd[1], key, copy.deepcopy(cmd[2]))
        if op == "insert" and len(cmd) == 4:
            return ("insert", cmd[1], cmd[2], copy.deepcopy(cmd[3]))
        if op == "delete" and len(cmd) == 3:
            return ("delete", cmd[1], cmd[2])
        raise ValueError(f"Unsupported staged command: {command!r}")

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

    def _write_journal(self, command):
        if not self.journal_path:
            return
        line = json.dumps({"cmd": command}, separators=(",", ":")) + "\n"
        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def _to_tuple(self, obj):
        if isinstance(obj, list):
            return tuple(self._to_tuple(x) for x in obj)
        return obj

    def _replay_journal(self):
        with open(self.journal_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                raw = json.loads(line)["cmd"]
                cmd = self._to_tuple(raw)
                if cmd[0] == "tx_prepare":
                    cmd = ("tx_prepare", cmd[1], tuple(tuple(k) for k in cmd[2]))
                self._commit(cmd)
        self.sync_all()

    def _check_not_locked(self, lock_key, txid=None):
        leader = self.ensure_leader()
        owner = self.cluster.nodes[leader].tx_locks.get(lock_key)
        if owner is not None and owner != txid:
            raise ReplicationError(f"Key {lock_key!r} is locked by prepared tx {owner!r}")

    # Direct shard operations (compatible with P1 ShardRouter & P3 RoutedOperations)

    def insert(self, table_name, record, *, key=None):
        rec_key = self._record_key(table_name, record) if key is None else key
        cmd = ("insert", table_name, rec_key, copy.deepcopy(record))
        self._check_not_locked(self._lock_key(cmd))
        self._write_journal(cmd)
        self._commit(cmd)
        return rec_key

    def delete(self, table_name, key):
        cmd = ("delete", table_name, key)
        self._check_not_locked(self._lock_key(cmd))
        self._write_journal(cmd)
        self._commit(cmd)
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

    # Durable 2PC participant interface (used by P3's coordinator)

    def get_transaction_status(self, txid: str) -> str:
        leader = self.ensure_leader()
        return self.cluster.nodes[leader].tx_states.get(txid, "UNKNOWN")

    def begin(self, txid: str) -> None:
        if not txid:
            raise ValueError("txid cannot be empty")
        status = self.get_transaction_status(txid)
        if status != "UNKNOWN":
            raise ReplicationError(f"Transaction {txid!r} already exists (status={status})")
        cmd = ("tx_begin", txid)
        self._write_journal(cmd)
        self._commit(cmd)

    def stage(self, txid: str, command: tuple) -> None:
        status = self.get_transaction_status(txid)
        if status != "ACTIVE":
            raise ReplicationError(f"Cannot stage into tx {txid!r} in status {status}")
        norm = self._normalize_cmd(command)
        self._check_not_locked(self._lock_key(norm), txid=txid)
        cmd = ("tx_stage", txid, norm)
        self._write_journal(cmd)
        self._commit(cmd)

    def prepare(self, txid: str) -> bool:
        status = self.get_transaction_status(txid)
        if status == "PREPARED":
            return True
        if status != "ACTIVE":
            return False

        leader = self.ensure_leader()
        node = self.cluster.nodes[leader]
        staged = node.tx_staged.get(txid, [])
        lock_keys = tuple(sorted({self._lock_key(c) for c in staged}))

        # Reject prepare if another prepared transaction already holds any of these keys.
        for lk in lock_keys:
            owner = node.tx_locks.get(lk)
            if owner is not None and owner != txid:
                return False

        # Persist and replicate PREPARED before voting YES.
        cmd = ("tx_prepare", txid, lock_keys)
        try:
            self._write_journal(cmd)
            self._commit(cmd)
            return True
        except Exception:
            return False

    def commit(self, txid: str) -> None:
        status = self.get_transaction_status(txid)
        if status == "COMMITTED":
            return  # idempotent
        if status != "PREPARED":
            raise ReplicationError(f"Cannot commit tx {txid!r} from status {status}")
        cmd = ("tx_commit", txid)
        self._write_journal(cmd)
        self._commit(cmd)

    def abort(self, txid: str) -> None:
        status = self.get_transaction_status(txid)
        if status == "ABORTED":
            return  # idempotent
        if status == "COMMITTED":
            raise ReplicationError(f"Cannot abort already committed tx {txid!r}")
        cmd = ("tx_abort", txid)
        self._write_journal(cmd)
        self._commit(cmd)

    # Failure & consistency helpers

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
            elif (
                node.tables != ref.tables
                or node.kv != ref.kv
                or node.tx_states != ref.tx_states
                or node.tx_locks != ref.tx_locks
            ):
                return False
        return True


def build_replicated_router(shard_manager, *, replicas_per_shard=3, seed=42, state_dir=None):
    """Wrap every shard in shard_manager with a ReplicatedShard and return a ShardRouter."""
    clients = {}
    for i, shard_id in enumerate(sorted(shard_manager.shards)):
        nodes = tuple(f"{shard_id}-n{j + 1}" for j in range(replicas_per_shard))
        jpath = os.path.join(state_dir, f"{shard_id}_2pc.jsonl") if state_dir else None
        clients[shard_id] = ReplicatedShard(shard_id, node_ids=nodes, seed=seed + i, journal_path=jpath)
    return ShardRouter(shard_manager, clients)

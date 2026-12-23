"""Raft consensus simulation for FoodBridge (M5 - P2).

Adapted from CSAI 302 Lab 9 (raft.py) with support for FoodBridge table
commands and durable 2PC participant transaction commands.
"""
import copy
import random
from dataclasses import dataclass

FOLLOWER, CANDIDATE, LEADER = "follower", "candidate", "leader"


@dataclass(frozen=True)
class Entry:
    term: int
    command: tuple | None


@dataclass
class Message:
    kind: str
    src: str
    dst: str
    term: int
    last_log_index: int = 0
    last_log_term: int = 0
    granted: bool = False
    prev_index: int = 0
    prev_term: int = 0
    entries: tuple = ()
    leader_commit: int = 0
    success: bool = False
    match_index: int = 0


class Network:
    def __init__(self, rng, delay=(5, 15)):
        self.rng = rng
        self.delay = delay
        self.groups = None
        self.in_flight = []
        self.sent = 0
        self.dropped = 0
        self._seq = 0

    def connected(self, a, b):
        if self.groups is None:
            return True
        return any(a in g and b in g for g in self.groups)

    def send(self, msg, now):
        self.sent += 1
        if not self.connected(msg.src, msg.dst):
            self.dropped += 1
            return
        self._seq += 1
        self.in_flight.append((now + self.rng.randint(*self.delay), self._seq, msg))

    def due(self, now):
        ready = sorted(m for m in self.in_flight if m[0] <= now)
        self.in_flight = [m for m in self.in_flight if m[0] > now]
        delivered = []
        for _, _, msg in ready:
            if self.connected(msg.src, msg.dst):
                delivered.append(msg)
            else:
                self.dropped += 1
        return delivered


class RaftNode:
    def __init__(self, node_id, peers, cluster):
        self.id = node_id
        self.peers = [p for p in peers if p != node_id]
        self.cluster = cluster

        # Persistent state (kept on restart)
        self.current_term = 0
        self.voted_for = None
        self.log = []

        # Volatile state
        self.state = FOLLOWER
        self.leader_id = None
        self.commit_index = 0
        self.last_applied = 0
        self.kv = {}
        self.tables = {}

        # 2PC participant state replicated across nodes
        self.tx_states = {}   # txid -> ACTIVE | PREPARED | COMMITTED | ABORTED
        self.tx_staged = {}   # txid -> list of staged commands
        self.tx_locks = {}    # (table, key) -> txid holding prepared lock

        self.votes = set()
        self.next_index = {}
        self.match_index = {}
        self.last_ack = {}
        self.election_deadline = 0
        self.next_heartbeat = 0
        self.reset_election_timer(0)

    @property
    def majority(self):
        return (len(self.peers) + 1) // 2 + 1

    @property
    def last_log_index(self):
        return len(self.log)

    @property
    def last_log_term(self):
        return self.log[-1].term if self.log else 0

    def term_at(self, index):
        return self.log[index - 1].term if index > 0 else 0

    def reset_election_timer(self, now):
        self.election_deadline = now + self.cluster.rng.randint(*self.cluster.election_timeout)

    def send(self, now, **fields):
        self.cluster.network.send(Message(src=self.id, term=self.current_term, **fields), now)

    def become_follower(self, term, now):
        if self.state == LEADER:
            self.cluster.event(now, f"{self.id} steps down (saw term {term})")
            self.reset_election_timer(now)
        if term > self.current_term:
            self.current_term = term
            self.voted_for = None
        self.state = FOLLOWER

    def _apply_data_cmd(self, cmd):
        op = cmd[0]
        if op == "set":
            self.kv[cmd[1]] = copy.deepcopy(cmd[2])
        elif op == "insert":
            self.tables.setdefault(cmd[1], {})[cmd[2]] = copy.deepcopy(cmd[3])
        elif op == "delete":
            self.tables.get(cmd[1], {}).pop(cmd[2], None)

    def _unlock_tx(self, txid):
        for lock_key in [k for k, owner in self.tx_locks.items() if owner == txid]:
            del self.tx_locks[lock_key]

    def apply_committed(self, now):
        while self.last_applied < self.commit_index:
            self.last_applied += 1
            cmd = self.log[self.last_applied - 1].command
            if not cmd:
                continue
            op = cmd[0]
            if op in ("set", "insert", "delete"):
                self._apply_data_cmd(cmd)
            elif op == "tx_begin":
                txid = cmd[1]
                self.tx_states.setdefault(txid, "ACTIVE")
                self.tx_staged.setdefault(txid, [])
            elif op == "tx_stage":
                txid, inner = cmd[1], cmd[2]
                if self.tx_states.get(txid) == "ACTIVE":
                    self.tx_staged.setdefault(txid, []).append(copy.deepcopy(inner))
            elif op == "tx_prepare":
                txid, keys = cmd[1], cmd[2]
                if self.tx_states.get(txid) in ("ACTIVE", "PREPARED"):
                    self.tx_states[txid] = "PREPARED"
                    for lock_key in keys:
                        self.tx_locks[tuple(lock_key)] = txid
            elif op == "tx_commit":
                txid = cmd[1]
                if self.tx_states.get(txid) == "COMMITTED":
                    continue
                for inner in self.tx_staged.get(txid, ()):
                    self._apply_data_cmd(inner)
                self.tx_staged.pop(txid, None)
                self._unlock_tx(txid)
                self.tx_states[txid] = "COMMITTED"
            elif op == "tx_abort":
                txid = cmd[1]
                if self.tx_states.get(txid) == "ABORTED":
                    continue
                self.tx_staged.pop(txid, None)
                self._unlock_tx(txid)
                self.tx_states[txid] = "ABORTED"

    def tick(self, now):
        if self.state == LEADER:
            if now >= self.next_heartbeat:
                self.broadcast_append(now)
        elif now >= self.election_deadline:
            self.start_election(now)

    def start_election(self, now):
        self.current_term += 1
        self.state = CANDIDATE
        self.voted_for = self.id
        self.votes = {self.id}
        self.leader_id = None
        self.reset_election_timer(now)
        self.cluster.elections += 1
        self.cluster.event(now, f"{self.id} starts election (term {self.current_term})")
        for peer in self.peers:
            self.send(
                now, kind="RequestVote", dst=peer,
                last_log_index=self.last_log_index, last_log_term=self.last_log_term,
            )
        self.maybe_win(now)

    def maybe_win(self, now):
        if self.state == CANDIDATE and len(self.votes) >= self.majority:
            self.state = LEADER
            self.leader_id = self.id
            self.cluster.record_leader(self.current_term, self.id, now)
            self.log.append(Entry(self.current_term, None))  # no-op entry
            self.next_index = {p: self.last_log_index for p in self.peers}
            self.match_index = {p: 0 for p in self.peers}
            self.last_ack = {p: now for p in self.peers}
            self.broadcast_append(now)

    def broadcast_append(self, now):
        self.next_heartbeat = now + self.cluster.heartbeat_interval
        for peer in self.peers:
            prev = self.next_index[peer] - 1
            self.send(
                now, kind="Append", dst=peer, prev_index=prev, prev_term=self.term_at(prev),
                entries=tuple(self.log[prev:]), leader_commit=self.commit_index,
            )
        self.advance_commit(now)

    def advance_commit(self, now):
        for n in range(self.last_log_index, self.commit_index, -1):
            if self.log[n - 1].term != self.current_term:
                break
            replicas = 1 + sum(1 for p in self.peers if self.match_index[p] >= n)
            if replicas >= self.majority:
                self.commit_index = n
                self.apply_committed(now)
                break

    def has_lease(self, now):
        if self.state != LEADER:
            return False
        window = self.cluster.election_timeout[0]
        fresh = 1 + sum(1 for p in self.peers if now - self.last_ack[p] <= window)
        return fresh >= self.majority

    def receive(self, msg, now):
        if msg.term > self.current_term:
            self.become_follower(msg.term, now)
        getattr(self, f"on_{msg.kind}")(msg, now)

    def on_RequestVote(self, msg, now):
        up_to_date = (msg.last_log_term, msg.last_log_index) >= (self.last_log_term, self.last_log_index)
        grant = msg.term == self.current_term and self.voted_for in (None, msg.src) and up_to_date
        if grant:
            self.voted_for = msg.src
            self.reset_election_timer(now)
        self.send(now, kind="Vote", dst=msg.src, granted=grant)

    def on_Vote(self, msg, now):
        if self.state == CANDIDATE and msg.term == self.current_term and msg.granted:
            self.votes.add(msg.src)
            self.maybe_win(now)

    def on_Append(self, msg, now):
        if msg.term < self.current_term:
            self.send(now, kind="AppendReply", dst=msg.src, success=False)
            return
        if self.state != FOLLOWER:
            self.become_follower(msg.term, now)
        self.leader_id = msg.src
        self.reset_election_timer(now)
        if msg.prev_index > self.last_log_index or self.term_at(msg.prev_index) != msg.prev_term:
            self.send(now, kind="AppendReply", dst=msg.src, success=False)
            return
        for offset, entry in enumerate(msg.entries):
            idx = msg.prev_index + 1 + offset
            if idx <= self.last_log_index and self.log[idx - 1].term != entry.term:
                del self.log[idx - 1:]
            if idx > self.last_log_index:
                self.log.append(entry)
        match = msg.prev_index + len(msg.entries)
        if msg.leader_commit > self.commit_index:
            self.commit_index = min(msg.leader_commit, match)
            self.apply_committed(now)
        self.send(now, kind="AppendReply", dst=msg.src, success=True, match_index=match)

    def on_AppendReply(self, msg, now):
        if self.state != LEADER or msg.term != self.current_term:
            return
        self.last_ack[msg.src] = now
        if msg.success:
            self.match_index[msg.src] = max(self.match_index[msg.src], msg.match_index)
            self.next_index[msg.src] = self.match_index[msg.src] + 1
            self.advance_commit(now)
        else:
            self.next_index[msg.src] = max(1, self.next_index[msg.src] - 1)


class Cluster:
    def __init__(self, node_ids=("A", "B", "C", "D", "E"), *, seed=9,
                 election_timeout=(150, 300), heartbeat_interval=50, delay=(5, 15)):
        self.rng = random.Random(seed)
        self.election_timeout = election_timeout
        self.heartbeat_interval = heartbeat_interval
        self.network = Network(self.rng, delay)
        self.now = 0
        self.events = []
        self.leaders_by_term = {}
        self.elections = 0
        self.stopped = set()
        self.nodes = {nid: RaftNode(nid, list(node_ids), self) for nid in node_ids}

    def event(self, now, text):
        self.events.append((now, text))

    def record_leader(self, term, node_id, now):
        self.leaders_by_term.setdefault(term, set()).add(node_id)
        self.event(now, f"{node_id} becomes LEADER (term {term})")

    def election_safety(self):
        return all(len(ids) == 1 for ids in self.leaders_by_term.values())

    def step(self):
        self.now += 1
        for msg in self.network.due(self.now):
            if msg.dst not in self.stopped:
                self.nodes[msg.dst].receive(msg, self.now)
        for nid in sorted(self.nodes):
            if nid not in self.stopped:
                self.nodes[nid].tick(self.now)

    def run(self, ticks):
        for _ in range(ticks):
            self.step()

    def run_until(self, condition, limit=5000):
        for _ in range(limit):
            if condition():
                return True
            self.step()
        return condition()

    def partition(self, *groups):
        self.network.groups = [set(g) for g in groups]

    def heal(self):
        self.network.groups = None

    def stop(self, node_id):
        self.stopped.add(node_id)

    def start(self, node_id):
        old = self.nodes[node_id]
        node = RaftNode(node_id, list(self.nodes), self)
        node.current_term, node.voted_for, node.log = old.current_term, old.voted_for, list(old.log)
        node.reset_election_timer(self.now)
        self.nodes[node_id] = node
        self.stopped.discard(node_id)

    def leaders(self):
        return sorted(nid for nid, n in self.nodes.items() if n.state == LEADER and nid not in self.stopped)

    def append_command(self, node_id, command):
        node = self.nodes[node_id]
        if node_id in self.stopped or node.state != LEADER:
            return None
        node.log.append(Entry(node.current_term, command))
        return node.last_log_index

    def write(self, node_id, key, value):
        return self.append_command(node_id, ("set", key, copy.deepcopy(value)))

    def is_committed(self, node_id, index, term):
        node = self.nodes[node_id]
        return node.commit_index >= index and node.term_at(index) == term

    def read(self, node_id, key, *, linearizable=True):
        node = self.nodes[node_id]
        if linearizable and not node.has_lease(self.now):
            raise RuntimeError(f"{node_id} has no leader lease")
        return node.kv.get(key)

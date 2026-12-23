"""Lock manager with S/X locks, FIFO queues, and deadlock detection (M4 - P2)."""
import threading
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum

from .deadlock import DeadlockError, find_cycle, select_victim


class LockTimeoutError(TimeoutError):
    pass


class LockMode(Enum):
    SHARED = "S"
    EXCLUSIVE = "X"


@dataclass
class LockRequest:
    tx_id: object
    mode: LockMode
    granted: bool = False
    aborted: bool = False
    is_upgrade: bool = False
    cycle: list | None = None


class LockManager:
    def __init__(self, *, victim_policy="youngest", default_timeout=5.0):
        self.victim_policy = victim_policy
        self.default_timeout = default_timeout
        self._mu = threading.Lock()
        self._cond = threading.Condition(self._mu)
        self._queues = {}        # resource -> deque of waiting LockRequest
        self._holders = {}       # resource -> {tx_id: LockMode}
        self._tx_resources = {}  # tx_id -> set of held resources
        self.deadlocks_detected = 0
        self.aborted_victims = []

    def acquire(self, tx_id, resource_id, mode=LockMode.SHARED, *, timeout=None):
        mode = mode if isinstance(mode, LockMode) else LockMode(mode)
        limit = self.default_timeout if timeout is None else timeout
        deadline = None if limit is None else time.monotonic() + limit

        with self._cond:
            holders = self._holders.setdefault(resource_id, {})
            queue = self._queues.setdefault(resource_id, deque())

            # Re-entrant lock or S -> X upgrade
            if tx_id in holders:
                if holders[tx_id] == LockMode.EXCLUSIVE or mode == LockMode.SHARED:
                    return True
                if self._can_upgrade(tx_id, resource_id):
                    holders[tx_id] = LockMode.EXCLUSIVE
                    return True
                req = LockRequest(tx_id=tx_id, mode=LockMode.EXCLUSIVE, is_upgrade=True)
                queue.appendleft(req)
            elif not queue and self._compatible(tx_id, resource_id, mode):
                self._grant(tx_id, resource_id, mode)
                return True
            else:
                req = LockRequest(tx_id=tx_id, mode=mode)
                queue.append(req)

            self._resolve_deadlock()

            while not req.granted and not req.aborted:
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        self._drop_request(resource_id, req)
                        self._wake_queue(resource_id)
                        self._cond.notify_all()
                        raise LockTimeoutError(f"tx {tx_id!r} timed out on {resource_id!r}")
                    self._cond.wait(timeout=left)
                else:
                    self._cond.wait()

            if req.aborted:
                self._drop_request(resource_id, req)
                self._wake_queue(resource_id)
                self._cond.notify_all()
                raise DeadlockError(tx_id, req.cycle)

            return True

    def release(self, tx_id, resource_id):
        with self._cond:
            holders = self._holders.get(resource_id)
            if not holders or tx_id not in holders:
                return False
            del holders[tx_id]
            res_set = self._tx_resources.get(tx_id)
            if res_set is not None:
                res_set.discard(resource_id)
                if not res_set:
                    del self._tx_resources[tx_id]
            self._wake_queue(resource_id)
            self._cleanup_empty(resource_id)
            self._cond.notify_all()
            return True

    def release_all(self, tx_id):
        with self._cond:
            for res_id, queue in list(self._queues.items()):
                changed = False
                for req in list(queue):
                    if req.tx_id == tx_id and not req.granted:
                        queue.remove(req)
                        changed = True
                if changed:
                    self._wake_queue(res_id)

            held = list(self._tx_resources.pop(tx_id, ()))
            for res_id in held:
                holders = self._holders.get(res_id)
                if holders:
                    holders.pop(tx_id, None)
                self._wake_queue(res_id)
                self._cleanup_empty(res_id)

            if held:
                self._cond.notify_all()
            return len(held)

    def held_locks(self, tx_id):
        with self._mu:
            res_ids = self._tx_resources.get(tx_id, set())
            return {r: self._holders[r][tx_id] for r in res_ids if tx_id in self._holders.get(r, {})}

    def is_locked(self, resource_id):
        with self._mu:
            return bool(self._holders.get(resource_id))

    def wait_for_graph(self):
        with self._mu:
            return self._build_wfg()

    def _compatible(self, tx_id, resource_id, mode):
        holders = self._holders.get(resource_id, {})
        if not holders:
            return True
        if mode == LockMode.SHARED:
            return all(m == LockMode.SHARED for h, m in holders.items() if h != tx_id)
        return all(h == tx_id for h in holders)

    def _can_upgrade(self, tx_id, resource_id):
        holders = self._holders.get(resource_id, {})
        return len(holders) == 1 and tx_id in holders

    def _grant(self, tx_id, resource_id, mode):
        self._holders.setdefault(resource_id, {})[tx_id] = mode
        self._tx_resources.setdefault(tx_id, set()).add(resource_id)

    def _drop_request(self, resource_id, req):
        queue = self._queues.get(resource_id)
        if queue and req in queue:
            queue.remove(req)

    def _cleanup_empty(self, resource_id):
        if not self._holders.get(resource_id) and not self._queues.get(resource_id):
            self._holders.pop(resource_id, None)
            self._queues.pop(resource_id, None)

    def _wake_queue(self, resource_id):
        queue = self._queues.get(resource_id)
        while queue:
            head = queue[0]
            if head.aborted:
                queue.popleft()
                continue
            can_grant = (
                self._can_upgrade(head.tx_id, resource_id)
                if head.is_upgrade
                else self._compatible(head.tx_id, resource_id, head.mode)
            )
            if not can_grant:
                break
            self._grant(head.tx_id, resource_id, head.mode)
            head.granted = True
            queue.popleft()

    def _build_wfg(self):
        wfg = {}
        for res_id, queue in self._queues.items():
            holders = self._holders.get(res_id, {})
            for req in queue:
                if req.aborted or req.granted:
                    continue
                for h_tx, h_mode in holders.items():
                    if h_tx != req.tx_id and (req.mode == LockMode.EXCLUSIVE or h_mode == LockMode.EXCLUSIVE):
                        wfg.setdefault(req.tx_id, set()).add(h_tx)
        return wfg

    def _resolve_deadlock(self):
        cycle = find_cycle(self._build_wfg())
        if cycle is None:
            return
        self.deadlocks_detected += 1
        counts = {tx: len(self._tx_resources.get(tx, ())) for tx in cycle}
        victim = select_victim(cycle, policy=self.victim_policy, lock_counts=counts)
        self.aborted_victims.append(victim)
        for queue in self._queues.values():
            for req in queue:
                if req.tx_id == victim and not req.granted and not req.aborted:
                    req.aborted = True
                    req.cycle = list(cycle)
        self._cond.notify_all()

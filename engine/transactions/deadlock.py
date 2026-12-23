"""Deadlock cycle detection and victim selection (M4 - P2).

Adapted from the 3-color DFS in CSAI 302 Lab 7 (deadlock_demo.py).
"""


class DeadlockError(RuntimeError):
    def __init__(self, tx_id, cycle=None):
        self.tx_id = tx_id
        self.cycle = cycle or []
        super().__init__(f"Deadlock detected; aborted tx {tx_id!r} (cycle={self.cycle})")


def find_cycle(wait_for):
    """Return a cycle of transaction IDs from a wait-for graph, or None."""
    state = {}  # 0 = unvisited, 1 = on current path, 2 = done
    path = []
    pos = {}

    nodes = set(wait_for)
    for blockers in wait_for.values():
        nodes.update(blockers)

    def dfs(node):
        state[node] = 1
        pos[node] = len(path)
        path.append(node)

        for blocker in sorted(wait_for.get(node, ()), key=str):
            b_state = state.get(blocker, 0)
            if b_state == 1:
                return path[pos[blocker]:]
            if b_state == 0:
                found = dfs(blocker)
                if found is not None:
                    return found

        path.pop()
        pos.pop(node, None)
        state[node] = 2
        return None

    for node in sorted(nodes, key=str):
        if state.get(node, 0) == 0:
            cycle = dfs(node)
            if cycle is not None:
                return cycle
    return None


def has_cycle(wait_for):
    return find_cycle(wait_for) is not None


def _tx_order(tx_id):
    return (0, tx_id) if isinstance(tx_id, int) else (1, str(tx_id))


def select_victim(cycle, *, policy="youngest", lock_counts=None):
    """Pick which transaction in the cycle to abort."""
    if not cycle:
        raise ValueError("Cannot pick a victim from an empty cycle")

    if policy == "fewest_locks" and lock_counts is not None:
        least = min(lock_counts.get(tx, 0) for tx in cycle)
        candidates = [tx for tx in cycle if lock_counts.get(tx, 0) == least]
        return max(candidates, key=_tx_order)

    # Default: abort the youngest transaction (largest ID)
    return max(cycle, key=_tx_order)

"""Tests for P2 M4 LockManager and deadlock detection/resolution."""
from __future__ import annotations

import threading
import time
import unittest

from engine.transactions import (
    DeadlockError,
    LockManager,
    LockMode,
    LockTimeoutError,
    find_cycle,
    has_cycle,
    select_victim,
)


class TestDeadlockGraph(unittest.TestCase):
    def test_cycle_detection_cases(self) -> None:
        self.assertFalse(has_cycle({1: {2}, 2: {3}, 3: set()}))
        self.assertTrue(has_cycle({1: {2}, 2: {1}}))
        self.assertEqual(set(find_cycle({1: {2}, 2: {3}, 3: {1}})), {1, 2, 3})
        self.assertEqual(find_cycle({7: {7}}), [7])
        self.assertFalse(has_cycle({1: {8}, 4: {5}, 5: set()}))

    def test_victim_selection_policies(self) -> None:
        self.assertEqual(select_victim([1, 5, 3], policy="youngest"), 5)
        self.assertEqual(
            select_victim([1, 2, 3], policy="fewest_locks", lock_counts={1: 4, 2: 1, 3: 3}),
            2,
        )


class TestLockManager(unittest.TestCase):
    def test_shared_locks_are_compatible(self) -> None:
        lm = LockManager()
        self.assertTrue(lm.acquire(1, "item:1", LockMode.SHARED))
        self.assertTrue(lm.acquire(2, "item:1", LockMode.SHARED))
        self.assertTrue(lm.acquire(1, "item:1", LockMode.SHARED))  # re-entrant
        self.assertEqual(lm.held_locks(1)["item:1"], LockMode.SHARED)
        self.assertEqual(lm.held_locks(2)["item:1"], LockMode.SHARED)
        lm.release_all(1)
        lm.release_all(2)
        self.assertFalse(lm.is_locked("item:1"))

    def test_exclusive_blocks_until_released(self) -> None:
        lm = LockManager()
        lm.acquire(1, "row:1", LockMode.EXCLUSIVE)
        acquired_at: list[float] = []
        t0 = time.monotonic()

        def worker() -> None:
            lm.acquire(2, "row:1", LockMode.EXCLUSIVE, timeout=2.0)
            acquired_at.append(time.monotonic() - t0)
            lm.release(2, "row:1")

        t = threading.Thread(target=worker)
        t.start()
        time.sleep(0.12)
        self.assertEqual(acquired_at, [])
        lm.release(1, "row:1")
        t.join(timeout=2.0)
        self.assertEqual(len(acquired_at), 1)
        self.assertGreaterEqual(acquired_at[0], 0.1)

    def test_upgrade_sole_holder(self) -> None:
        lm = LockManager()
        lm.acquire(1, "row:5", LockMode.SHARED)
        lm.acquire(1, "row:5", LockMode.EXCLUSIVE)
        self.assertEqual(lm.held_locks(1)["row:5"], LockMode.EXCLUSIVE)
        lm.release_all(1)

    def test_timeout_on_conflict(self) -> None:
        lm = LockManager(default_timeout=0.1)
        lm.acquire(1, "row:9", LockMode.EXCLUSIVE)
        with self.assertRaises(LockTimeoutError):
            lm.acquire(2, "row:9", LockMode.SHARED, timeout=0.08)
        lm.release_all(1)

    def test_two_transaction_deadlock_resolved_by_abort(self) -> None:
        lm = LockManager(victim_policy="youngest", default_timeout=2.0)
        barrier = threading.Barrier(2)
        outcomes: dict[int, str] = {}

        def tx(tx_id: int, first: str, second: str) -> None:
            try:
                lm.acquire(tx_id, first, LockMode.EXCLUSIVE)
                barrier.wait(timeout=2.0)
                lm.acquire(tx_id, second, LockMode.EXCLUSIVE)
                outcomes[tx_id] = "committed"
            except DeadlockError:
                outcomes[tx_id] = "deadlock_aborted"
            finally:
                lm.release_all(tx_id)

        t1 = threading.Thread(target=tx, args=(1, "A", "B"))
        t2 = threading.Thread(target=tx, args=(2, "B", "A"))
        t1.start()
        t2.start()
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)

        self.assertEqual(sorted(outcomes.values()), ["committed", "deadlock_aborted"])
        self.assertGreaterEqual(lm.deadlocks_detected, 1)
        self.assertEqual(outcomes[2], "deadlock_aborted")
        self.assertFalse(lm.is_locked("A"))
        self.assertFalse(lm.is_locked("B"))

    def test_three_transaction_deadlock_cycle(self) -> None:
        lm = LockManager(victim_policy="youngest", default_timeout=3.0)
        barrier = threading.Barrier(3)
        outcomes: dict[int, str] = {}

        def tx(tx_id: int, first: str, second: str) -> None:
            try:
                lm.acquire(tx_id, first, LockMode.EXCLUSIVE)
                barrier.wait(timeout=2.0)
                lm.acquire(tx_id, second, LockMode.EXCLUSIVE)
                outcomes[tx_id] = "committed"
            except DeadlockError:
                outcomes[tx_id] = "deadlock_aborted"
            finally:
                lm.release_all(tx_id)

        threads = [
            threading.Thread(target=tx, args=(1, "R1", "R2")),
            threading.Thread(target=tx, args=(2, "R2", "R3")),
            threading.Thread(target=tx, args=(3, "R3", "R1")),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=4.0)

        self.assertEqual(list(outcomes.values()).count("deadlock_aborted"), 1)
        self.assertEqual(list(outcomes.values()).count("committed"), 2)
        self.assertGreaterEqual(lm.deadlocks_detected, 1)


if __name__ == "__main__":
    unittest.main()

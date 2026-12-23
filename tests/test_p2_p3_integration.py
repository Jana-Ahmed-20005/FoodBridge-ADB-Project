"""Tests for P2 <-> P3 integration: BufferPool.apply_page_update and ReplicatedShard 2PC."""
import os
import tempfile
import unittest

from engine.distributed.replication import ReplicatedShard, ReplicationError
from engine.recovery.wal import WAL
from engine.storage.buffer_pool import BufferPool
from engine.storage.disk_manager import DiskManager
from engine.storage.page import PageType
from engine.transactions.two_phase_commit import DurableDistributedTransactionCoordinator


class TestBufferPoolApplyPageUpdate(unittest.TestCase):
    def test_apply_page_update_logs_wal_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            dm = DiskManager(tmp)
            wal = WAL(os.path.join(tmp, "test.wal"))
            bp = BufferPool(dm, num_frames=4, policy="lru")
            fid = dm.open_file("items")
            page = bp.new_page(fid, PageType.HEAP)
            pid = page.page_id
            bp.unpin_page(fid, pid, is_dirty=True)

            events = []
            orig_flush = wal.flush
            orig_write = dm.write_page

            def tracked_flush():
                events.append("wal_flush")
                return orig_flush()

            def tracked_write(f, p, data):
                events.append("disk_write")
                return orig_write(f, p, data)

            wal.flush = tracked_flush
            dm.write_page = tracked_write

            lsn = bp.apply_page_update(
                txid=1,
                file_id=fid,
                page_id=pid,
                mutate_page=lambda p: p.insert_record(b"rice-50kg"),
                wal=wal,
            )

            self.assertIsInstance(lsn, int)
            self.assertGreater(lsn, 0)
            self.assertEqual(bp.pin_count(fid, pid), 0)

            p = bp.fetch_page(fid, pid)
            self.assertEqual(p.page_lsn, lsn)
            self.assertEqual(p.get_record(0), b"rice-50kg")
            bp.unpin_page(fid, pid, is_dirty=False)

            bp.flush_page(fid, pid)
            # WAL must be flushed before the dirty page hits DiskManager
            self.assertLess(events.index("wal_flush"), events.index("disk_write"))
            wal.close()
            dm.close()

    def test_apply_page_update_preserves_state_on_mutation_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            dm = DiskManager(tmp)
            wal = WAL(os.path.join(tmp, "test.wal"))
            bp = BufferPool(dm, num_frames=4, policy="lru")
            fid = dm.open_file("items")
            page = bp.new_page(fid, PageType.HEAP)
            pid = page.page_id
            page.insert_record(b"original")
            orig_bytes = bytes(page.data)
            orig_lsn = page.page_lsn
            bp.unpin_page(fid, pid, is_dirty=False)

            def broken_mutation(p):
                p.insert_record(b"should-not-stick")
                raise RuntimeError("boom")

            with self.assertRaises(RuntimeError):
                bp.apply_page_update(txid=2, file_id=fid, page_id=pid, mutate_page=broken_mutation, wal=wal)

            self.assertEqual(bp.pin_count(fid, pid), 0)
            p = bp.fetch_page(fid, pid)
            self.assertEqual(bytes(p.data), orig_bytes)
            self.assertEqual(p.page_lsn, orig_lsn)
            bp.unpin_page(fid, pid, is_dirty=False)
            wal.close()
            dm.close()

    def test_apply_page_update_preserves_state_on_wal_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            dm = DiskManager(tmp)
            wal = WAL(os.path.join(tmp, "test.wal"))
            bp = BufferPool(dm, num_frames=4, policy="lru")
            fid = dm.open_file("items")
            page = bp.new_page(fid, PageType.HEAP)
            pid = page.page_id
            page.insert_record(b"keep-me")
            orig_bytes = bytes(page.data)
            bp.unpin_page(fid, pid, is_dirty=False)

            class FailingWAL:
                def log_update(self, *args, **kwargs):
                    raise OSError("disk full")

                def flush(self):
                    pass

            with self.assertRaises(OSError):
                bp.apply_page_update(
                    txid=3,
                    file_id=fid,
                    page_id=pid,
                    mutate_page=lambda p: p.insert_record(b"bad"),
                    wal=FailingWAL(),
                )

            self.assertEqual(bp.pin_count(fid, pid), 0)
            p = bp.fetch_page(fid, pid)
            self.assertEqual(bytes(p.data), orig_bytes)
            bp.unpin_page(fid, pid, is_dirty=False)
            wal.close()
            dm.close()


class TestReplicatedShard2PC(unittest.TestCase):
    def test_prepare_commit_and_idempotency(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = os.path.join(tmp, "cairo.jsonl")
            shard = ReplicatedShard("cairo", seed=1, journal_path=jpath)
            shard.begin("tx-1")
            shard.stage("tx-1", ("insert", "stock", {"id": "S1", "qty": 50}))
            self.assertEqual(shard.get_transaction_status("tx-1"), "ACTIVE")
            # Staged changes must not be visible before commit
            self.assertIsNone(shard.get("stock", "S1"))

            self.assertTrue(shard.prepare("tx-1"))
            self.assertEqual(shard.get_transaction_status("tx-1"), "PREPARED")
            self.assertIsNone(shard.get("stock", "S1"))

            # Conflicting write is blocked while prepared
            with self.assertRaises(ReplicationError):
                shard.insert("stock", {"id": "S1", "qty": 99})

            shard.commit("tx-1")
            shard.commit("tx-1")  # idempotent
            self.assertEqual(shard.get_transaction_status("tx-1"), "COMMITTED")
            self.assertEqual(shard.get("stock", "S1")["qty"], 50)
            shard.sync_all()
            self.assertTrue(shard.check_consistency())

    def test_prepare_abort_and_idempotency(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = os.path.join(tmp, "alex.jsonl")
            shard = ReplicatedShard("alex", seed=2, journal_path=jpath)
            shard.begin("tx-2")
            shard.stage("tx-2", ("insert", "stock", {"id": "S2", "qty": 10}))
            self.assertTrue(shard.prepare("tx-2"))

            shard.abort("tx-2")
            shard.abort("tx-2")  # idempotent
            self.assertEqual(shard.get_transaction_status("tx-2"), "ABORTED")
            self.assertIsNone(shard.get("stock", "S2"))

            # Lock was released on abort, so a new insert succeeds
            shard.insert("stock", {"id": "S2", "qty": 77})
            self.assertEqual(shard.get("stock", "S2")["qty"], 77)

    def test_restart_recovery_preserves_prepared_and_committed(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = os.path.join(tmp, "giza.jsonl")
            s1 = ReplicatedShard("giza", seed=3, journal_path=jpath)
            s1.begin("tx-done")
            s1.stage("tx-done", ("insert", "stock", {"id": "A", "qty": 100}))
            self.assertTrue(s1.prepare("tx-done"))
            s1.commit("tx-done")

            s1.begin("tx-indoubt")
            s1.stage("tx-indoubt", ("insert", "stock", {"id": "B", "qty": 25}))
            self.assertTrue(s1.prepare("tx-indoubt"))

            # Simulate full restart: brand-new ReplicatedShard instance reading the same journal
            s2 = ReplicatedShard("giza", seed=3, journal_path=jpath)
            self.assertEqual(s2.get_transaction_status("tx-done"), "COMMITTED")
            self.assertEqual(s2.get("stock", "A")["qty"], 100)
            self.assertEqual(s2.get_transaction_status("tx-indoubt"), "PREPARED")
            self.assertIsNone(s2.get("stock", "B"))

            # Can finish committing the recovered prepared tx
            s2.commit("tx-indoubt")
            self.assertEqual(s2.get("stock", "B")["qty"], 25)
            s2.sync_all()
            self.assertTrue(s2.check_consistency())

    def test_with_p3_durable_2pc_coordinator(self):
        with tempfile.TemporaryDirectory() as tmp:
            s_cairo = ReplicatedShard("cairo", seed=4, journal_path=os.path.join(tmp, "cairo.jsonl"))
            s_alex = ReplicatedShard("alex", seed=5, journal_path=os.path.join(tmp, "alex.jsonl"))

            s_cairo.begin("xfer-1")
            s_cairo.stage("xfer-1", ("insert", "transfers", {"id": "T1", "delta": -10}))
            s_alex.begin("xfer-1")
            s_alex.stage("xfer-1", ("insert", "transfers", {"id": "T1", "delta": 10}))

            coord = DurableDistributedTransactionCoordinator(
                [s_cairo, s_alex],
                journal_path=os.path.join(tmp, "coord.jsonl"),
            )
            res = coord.execute("xfer-1")
            self.assertTrue(res.committed)
            self.assertEqual(s_cairo.get("transfers", "T1")["delta"], -10)
            self.assertEqual(s_alex.get("transfers", "T1")["delta"], 10)


if __name__ == "__main__":
    unittest.main()

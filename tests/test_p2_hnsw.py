"""Tests for P2 Bonus HNSW ANN index and integration with P1 VectorStore / P4 exact_search."""
from __future__ import annotations

import os
import tempfile
import unittest

import numpy as np

from engine.query.hybrid_search import recall_at_k
from engine.storage.buffer_pool import BufferPool
from engine.storage.disk_manager import DiskManager
from engine.vector.exact_search import VectorRecord, exact_search
from engine.vector.hnsw import HNSWIndex
from engine.vector.vector_store import VectorStore


class TestHNSWIndex(unittest.TestCase):
    def _make_records(self, n: int = 200, dim: int = 16, seed: int = 42) -> list[VectorRecord]:
        rng = np.random.default_rng(seed)
        vecs = rng.normal(size=(n, dim))
        regions = ["cairo", "alex", "giza"]
        return [
            VectorRecord(
                record_id=f"item-{i}",
                vector=vecs[i].tolist(),
                metadata={"region": regions[i % 3], "idx": i},
            )
            for i in range(n)
        ]

    def test_cosine_recall_against_exact(self) -> None:
        records = self._make_records(n=200, dim=16, seed=1)
        idx = HNSWIndex(16, M=12, ef_construction=80, metric="cosine", seed=0).build_from_records(records)
        rng = np.random.default_rng(2)
        queries = rng.normal(size=(15, 16))
        recalls = []
        for q in queries:
            ql = q.tolist()
            exact = exact_search(records, ql, k=5, metric="cosine")
            approx = idx.search(ql, k=5, ef=64)
            recalls.append(recall_at_k(exact, approx))
        self.assertGreaterEqual(float(np.mean(recalls)), 0.90)
        self.assertEqual(len(idx), 200)
        self.assertGreaterEqual(len(idx.layer_sizes()), 1)

    def test_euclidean_recall_against_exact(self) -> None:
        records = self._make_records(n=150, dim=8, seed=3)
        idx = HNSWIndex(8, M=12, ef_construction=80, metric="euclidean", seed=0).build_from_records(records)
        rng = np.random.default_rng(4)
        recalls = []
        for q in rng.normal(size=(10, 8)):
            ql = q.tolist()
            exact = exact_search(records, ql, k=5, metric="euclidean")
            approx = idx.search(ql, k=5, ef=64)
            recalls.append(recall_at_k(exact, approx))
        self.assertGreaterEqual(float(np.mean(recalls)), 0.90)

    def test_update_delete_and_rebuild(self) -> None:
        idx = HNSWIndex(4, M=8, ef_construction=40, metric="cosine", seed=0, rebuild_threshold=0.5)
        idx.add("a", [1.0, 0.0, 0.0, 0.0], {"region": "cairo"})
        idx.add("b", [0.0, 1.0, 0.0, 0.0], {"region": "alex"})
        idx.add("c", [0.0, 0.0, 1.0, 0.0], {"region": "giza"})

        # Update 'b' to point along x-axis
        idx.update("b", [0.99, 0.01, 0.0, 0.0], {"region": "cairo"})
        hits = idx.search([1.0, 0.0, 0.0, 0.0], k=2, ef=16)
        self.assertEqual({h.record_id for h in hits}, {"a", "b"})

        # Delete 'a'
        self.assertTrue(idx.delete("a"))
        self.assertFalse(idx.delete("does-not-exist"))
        hits_after = idx.search([1.0, 0.0, 0.0, 0.0], k=2, ef=16)
        self.assertNotIn("a", {h.record_id for h in hits_after})
        self.assertEqual(idx.active_count, 2)

        idx.rebuild()
        self.assertEqual(idx.tombstone_count, 0)
        self.assertEqual(idx.active_count, 2)

    def test_filtered_search(self) -> None:
        records = self._make_records(n=90, dim=8, seed=5)
        idx = HNSWIndex(8, M=10, ef_construction=60, metric="cosine", seed=0).build_from_records(records)
        q = records[0].vector
        hits = idx.search(q, k=5, ef=40, filter_fn=lambda m: m.get("region") == "alex")
        self.assertTrue(len(hits) > 0)
        self.assertTrue(all(h.metadata["region"] == "alex" for h in hits))

    def test_integration_with_p1_vector_store_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dm = DiskManager(tmp)
            bp = BufferPool(dm, num_frames=16)
            store = VectorStore("items_vec", bp)
            expected = {
                "food-1": [1.0, 0.0, 0.0, 0.0],
                "food-2": [0.0, 1.0, 0.0, 0.0],
                "food-3": [0.9, 0.1, 0.0, 0.0],
            }
            for sid, vec in expected.items():
                store.add(sid, vec)
            store.close()
            dm.close()

            # Simulate restart and rebuild HNSW directly from VectorStore
            dm2 = DiskManager(tmp)
            bp2 = BufferPool(dm2, num_frames=16)
            store2 = VectorStore("items_vec", bp2)
            idx = HNSWIndex(4, M=8, ef_construction=40, metric="cosine", seed=0).build_from_store(store2)
            hits = idx.search([1.0, 0.0, 0.0, 0.0], k=2, ef=16)
            self.assertEqual([h.record_id for h in hits], ["food-1", "food-3"])
            dm2.close()


if __name__ == "__main__":
    unittest.main()

"""Tests for P2 M5 Raft consensus, replication, failover, and ShardRouter integration."""
from __future__ import annotations

import unittest

from engine.distributed.raft import Cluster
from engine.distributed.replication import ReplicatedShard, build_replicated_router
from engine.distributed.sharding import ShardManager


class TestRaftConsensus(unittest.TestCase):
    def test_leader_election_and_safety(self) -> None:
        cluster = Cluster(seed=9)
        self.assertTrue(cluster.run_until(lambda: len(cluster.leaders()) == 1))
        self.assertTrue(cluster.election_safety())
        leader = cluster.leaders()[0]
        idx = cluster.write(leader, "x", 42)
        term = cluster.nodes[leader].current_term
        self.assertTrue(cluster.run_until(lambda: cluster.is_committed(leader, idx, term)))
        self.assertEqual(cluster.read(leader, "x", linearizable=True), 42)

    def test_leader_failure_and_recovery(self) -> None:
        cluster = Cluster(seed=11)
        cluster.run_until(lambda: len(cluster.leaders()) == 1)
        old_leader = cluster.leaders()[0]
        idx = cluster.write(old_leader, "stock", 100)
        term = cluster.nodes[old_leader].current_term
        cluster.run_until(lambda: cluster.is_committed(old_leader, idx, term))
        cluster.run(120)

        cluster.stop(old_leader)
        self.assertTrue(cluster.run_until(lambda: any(l != old_leader for l in cluster.leaders())))
        new_leader = cluster.leaders()[0]
        self.assertNotEqual(new_leader, old_leader)

        idx2 = cluster.write(new_leader, "stock", 85)
        term2 = cluster.nodes[new_leader].current_term
        self.assertTrue(cluster.run_until(lambda: cluster.is_committed(new_leader, idx2, term2)))

        cluster.start(old_leader)
        cluster.run(350)
        self.assertTrue(cluster.election_safety())
        for nid, node in cluster.nodes.items():
            self.assertEqual(node.kv.get("stock"), 85, f"Node {nid} out of sync")

    def test_network_partition_and_heal(self) -> None:
        cluster = Cluster(("A", "B", "C", "D", "E"), seed=7)
        cluster.run_until(lambda: len(cluster.leaders()) == 1)
        leader = cluster.leaders()[0]
        others = [n for n in cluster.nodes if n != leader]
        minority = {leader, others[0]}
        majority = set(others[1:])

        cluster.partition(minority, majority)
        cluster.run_until(lambda: any(l in majority for l in cluster.leaders()), limit=2000)
        maj_leaders = [l for l in cluster.leaders() if l in majority]
        self.assertEqual(len(maj_leaders), 1)

        maj_leader = maj_leaders[0]
        idx = cluster.write(maj_leader, "region", "cairo")
        term = cluster.nodes[maj_leader].current_term
        self.assertTrue(cluster.run_until(lambda: cluster.is_committed(maj_leader, idx, term)))

        cluster.heal()
        cluster.run(400)
        self.assertTrue(cluster.election_safety())
        for nid, node in cluster.nodes.items():
            self.assertEqual(node.kv.get("region"), "cairo", f"Node {nid} did not converge after heal")


class TestReplicatedShardAndRouter(unittest.TestCase):
    def test_replicated_shard_consistency_and_failover(self) -> None:
        shard = ReplicatedShard("shard-cairo", ("c1", "c2", "c3"), seed=10)
        shard.insert("donations", {"id": 1, "region_id": "cairo", "qty": 50})
        shard.insert("donations", {"id": 2, "region_id": "cairo", "qty": 30})
        shard.sync_all()
        self.assertTrue(shard.check_consistency("donations"))
        self.assertEqual(shard.get("donations", 1)["qty"], 50)

        dead = shard.fail_leader()
        shard.insert("donations", {"id": 3, "region_id": "cairo", "qty": 20})
        shard.recover_node(dead, sync_ticks=350)
        self.assertTrue(shard.check_consistency("donations"))
        self.assertEqual(shard.get("donations", 3)["qty"], 20)
        self.assertEqual(len(shard.scan("donations")), 3)

    def test_integration_with_p1_shard_router(self) -> None:
        mgr = ShardManager()
        mgr.add_shard("s_cairo", "node-cairo")
        mgr.add_shard("s_alex", "node-alex")
        mgr.assign_region("cairo", "s_cairo")
        mgr.assign_region("alex", "s_alex")

        router = build_replicated_router(mgr, replicas_per_shard=3, seed=21)
        router.insert("warehouses", {"id": "W1", "region_id": "cairo", "capacity": 500})
        router.insert("warehouses", {"id": "W2", "region_id": "alex", "capacity": 350})

        cairo_rec = router.get("cairo", "warehouses", "W1")
        alex_rec = router.get("alex", "warehouses", "W2")
        self.assertEqual(cairo_rec["capacity"], 500)
        self.assertEqual(alex_rec["capacity"], 350)
        self.assertIsNone(router.get("cairo", "warehouses", "W2"))
        self.assertEqual(len(router.scan_region("alex", "warehouses")), 1)


if __name__ == "__main__":
    unittest.main()

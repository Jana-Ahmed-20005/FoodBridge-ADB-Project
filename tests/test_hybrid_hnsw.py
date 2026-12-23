"""Tests for HNSW integration inside hybrid_search."""
import random
from engine.query.hybrid_search import hybrid_search, recall_at_k
from engine.vector.exact_search import VectorRecord
from engine.vector.hnsw import HNSWIndex


def test_hybrid_search_with_hnsw_matches_exact_recall():
    rng = random.Random(42)
    records = [
        VectorRecord(
            record_id=i,
            vector=[rng.uniform(-1, 1) for _ in range(8)],
            metadata={"region": "Cairo" if i % 2 == 0 else "Giza"},
        )
        for i in range(60)
    ]
    index = HNSWIndex(dim=8, M=12, ef_construction=80, metric="cosine", seed=0)
    index.build_from_records(records)

    query = [rng.uniform(-1, 1) for _ in range(8)]
    exact_hits = hybrid_search(records, query, k=5, filters={"region": "Cairo"})
    hnsw_hits = hybrid_search(records, query, k=5, filters={"region": "Cairo"}, hnsw_index=index, ef=64)

    assert len(hnsw_hits) == 5
    assert all(h.metadata["region"] == "Cairo" for h in hnsw_hits)
    assert recall_at_k(exact_hits, hnsw_hits) >= 0.8

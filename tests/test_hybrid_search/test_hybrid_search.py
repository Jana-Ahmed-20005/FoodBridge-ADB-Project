"""Unit tests for Bonus hybrid search foundation.  Owner: P4"""
from __future__ import annotations

from engine.query.hybrid_search import hybrid_search, recall_at_k
from engine.vector.exact_search import SearchHit, VectorRecord


def test_hybrid_search_dict_and_callable_filters():
    records = [
        VectorRecord(1, [1.0, 0.0], {"region": "Cairo", "category": "dairy"}),
        VectorRecord(2, [0.99, 0.1], {"region": "Giza", "category": "dairy"}),
        VectorRecord(3, [0.8, 0.2], {"region": "Cairo", "category": "produce"}),
        VectorRecord(4, [0.95, 0.05], {"region": "Cairo", "category": "dairy"}),
    ]
    hits = hybrid_search(
        records,
        [1.0, 0.0],
        k=5,
        metric="cosine",
        filters={"region": "Cairo", "category": "dairy"},
    )
    assert [h.record_id for h in hits] == [1, 4]


def test_recall_at_k():
    exact = [SearchHit(1, 0.9), SearchHit(2, 0.8), SearchHit(3, 0.7), SearchHit(4, 0.6)]
    approx = [SearchHit(1, 0.9), SearchHit(3, 0.7), SearchHit(9, 0.5), SearchHit(10, 0.4)]
    assert recall_at_k(exact, approx) == 0.5
    assert recall_at_k([], []) == 1.0

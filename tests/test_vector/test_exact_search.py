"""Unit tests for M5 exact vector search.  Owner: P4"""
from __future__ import annotations

import math
import pytest

from engine.vector.exact_search import (
    VectorRecord,
    cosine_similarity,
    euclidean_distance,
    exact_search,
    reference_full_scan,
)


def test_empty_dataset_returns_empty():
    assert exact_search([], [1.0, 0.0], k=3, metric="cosine") == []
    assert exact_search([], [1.0, 0.0], k=3, metric="euclidean") == []


def test_invalid_inputs_raise():
    rec = VectorRecord(1, [1.0, 0.0])
    with pytest.raises(ValueError):
        exact_search([rec], [1.0, 0.0], k=0)
    with pytest.raises(ValueError):
        exact_search([rec], [1.0, 0.0, 0.0], k=1)  # dimension mismatch
    with pytest.raises(ValueError):
        exact_search([rec], [], k=1)
    with pytest.raises(ValueError):
        exact_search([rec], [1.0, 0.0], k=1, metric="manhattan")


def test_zero_vector_handling():
    assert cosine_similarity([0.0, 0.0], [1.0, 2.0]) == 0.0
    assert cosine_similarity([0.0, 0.0], [0.0, 0.0]) == 0.0
    assert math.isclose(euclidean_distance([0.0, 0.0], [3.0, 4.0]), 5.0)


def test_cosine_and_euclidean_ranking_and_ties():
    records = [
        VectorRecord(3, [1.0, 0.0], {"cat": "dairy"}),
        VectorRecord(1, [1.0, 0.0], {"cat": "dairy"}),   # tie with id=3
        VectorRecord(2, [0.0, 1.0], {"cat": "produce"}),
        VectorRecord(4, [-1.0, 0.0], {"cat": "grains"}),
    ]
    hits_cos = exact_search(records, [1.0, 0.0], k=3, metric="cosine")
    assert [h.record_id for h in hits_cos] == [1, 3, 2]
    assert math.isclose(hits_cos[0].score, 1.0)
    assert math.isclose(hits_cos[1].score, 1.0)

    hits_euc = exact_search(records, [1.0, 0.0], k=3, metric="euclidean")
    assert [h.record_id for h in hits_euc] == [1, 3, 2]
    assert math.isclose(hits_euc[0].score, 0.0)


def test_structured_filter_and_reference_match():
    records = [
        VectorRecord(i, [float(i), float(10 - i)], {"region": "cairo" if i % 2 == 0 else "giza"})
        for i in range(1, 11)
    ]
    pred = lambda m: m.get("region") == "cairo"
    res = exact_search(records, [8.0, 2.0], k=3, metric="cosine", filter_fn=pred)
    ref = reference_full_scan(records, [8.0, 2.0], k=3, metric="cosine", filter_fn=pred)
    assert res == ref
    assert all(h.metadata["region"] == "cairo" for h in res)
    assert len(res) == 3

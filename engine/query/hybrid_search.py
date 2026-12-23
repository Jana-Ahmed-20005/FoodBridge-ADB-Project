"""Hybrid search foundation combining structured filters and vector search (Bonus).  Owner: P4

HNSW/ANN integration is pending Person 2's `engine/vector/hnsw.py` implementation.
This module provides:
  1. Exact hybrid search (structured predicate filter + top-k vector similarity).
  2. A clean Recall@k metric helper for future exact vs. HNSW comparison.
"""
from __future__ import annotations

from typing import Any, Callable

from engine.vector.exact_search import SearchHit, VectorRecord, exact_search


def hybrid_search(
    records: list[VectorRecord],
    query_vector: list[float],
    k: int = 5,
    metric: str = "cosine",
    filters: dict[str, Any] | None = None,
    filter_fn: Callable[[dict[str, Any]], bool] | None = None,
) -> list[SearchHit]:
    """Execute hybrid search: apply structured filters, then rank by vector similarity.

    Parameters
    ----------
    records:
        Candidate VectorRecord items.
    query_vector:
        Query embedding vector.
    k:
        Maximum number of top results to return.
    metric:
        "cosine" (higher is better) or "euclidean" (lower is better).
    filters:
        Optional dict of exact equality metadata constraints, e.g. {"region": "Cairo"}.
    filter_fn:
        Optional custom predicate over record.metadata.
    """
    def _combined_filter(meta: dict[str, Any]) -> bool:
        if filters:
            for col, expected in filters.items():
                if meta.get(col) != expected:
                    return False
        if filter_fn is not None and not filter_fn(meta):
            return False
        return True

    use_filter = _combined_filter if (filters or filter_fn is not None) else None
    return exact_search(records, query_vector, k=k, metric=metric, filter_fn=use_filter)


def recall_at_k(exact_hits: list[SearchHit], approx_hits: list[SearchHit]) -> float:
    """Compute Recall@k = |exact_ids ∩ approx_ids| / |exact_ids|."""
    if not exact_hits:
        return 1.0 if not approx_hits else 0.0
    exact_ids = {h.record_id for h in exact_hits}
    approx_ids = {h.record_id for h in approx_hits}
    return len(exact_ids & approx_ids) / len(exact_ids)

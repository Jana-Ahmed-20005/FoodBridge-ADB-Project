"""Hybrid search combining structured filters with exact or HNSW vector search."""
from __future__ import annotations

from typing import Any, Callable

from engine.vector.exact_search import SearchHit, VectorRecord, exact_search
from engine.vector.hnsw import HNSWIndex


def _build_filter_fn(
    filters: dict[str, Any] | None = None,
    filter_fn: Callable[[dict[str, Any]], bool] | None = None,
) -> Callable[[dict[str, Any]], bool] | None:
    if not filters and filter_fn is None:
        return None

    def _combined_filter(meta: dict[str, Any]) -> bool:
        if filters:
            for col, expected in filters.items():
                if meta.get(col) != expected:
                    return False
        if filter_fn is not None and not filter_fn(meta):
            return False
        return True

    return _combined_filter


def hybrid_search(
    records: list[VectorRecord],
    query_vector: list[float],
    k: int = 5,
    metric: str = "cosine",
    filters: dict[str, Any] | None = None,
    filter_fn: Callable[[dict[str, Any]], bool] | None = None,
    hnsw_index: HNSWIndex | None = None,
    ef: int = 50,
) -> list[SearchHit]:
    """Execute hybrid search: apply structured filters, then rank by vector similarity.

    If ``hnsw_index`` is provided, uses approximate HNSW search; otherwise
    falls back to exact linear search over ``records``.
    """
    use_filter = _build_filter_fn(filters=filters, filter_fn=filter_fn)
    if hnsw_index is not None:
        return hnsw_index.search(query_vector, k=k, ef=ef, filter_fn=use_filter)
    return exact_search(records, query_vector, k=k, metric=metric, filter_fn=use_filter)


def recall_at_k(exact_hits: list[SearchHit], approx_hits: list[SearchHit]) -> float:
    """Compute Recall@k = |exact_ids ? approx_ids| / |exact_ids|."""
    if not exact_hits:
        return 1.0 if not approx_hits else 0.0
    exact_ids = {h.record_id for h in exact_hits}
    approx_ids = {h.record_id for h in approx_hits}
    return len(exact_ids & approx_ids) / len(exact_ids)

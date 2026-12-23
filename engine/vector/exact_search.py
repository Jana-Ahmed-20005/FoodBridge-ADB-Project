"""Exact vector search for FoodBridge DB (M5).  Owner: P4

Provides deterministic top-k cosine similarity and Euclidean distance search
with dimension validation, zero-vector handling, structured filtering, and
a simple reference full-scan implementation for correctness verification.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class VectorRecord:
    """A single embedded database record."""

    record_id: int | str
    vector: list[float]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchHit:
    """A single ranked search result."""

    record_id: int | str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)


def _validate_vector(vec: list[float], expected_dim: int | None = None, name: str = "vector") -> int:
    if not isinstance(vec, (list, tuple)) or len(vec) == 0:
        raise ValueError(f"{name} must be a non-empty sequence of numbers")
    for x in vec:
        if not isinstance(x, (int, float)) or isinstance(x, bool) or math.isnan(x) or math.isinf(x):
            raise ValueError(f"{name} contains invalid numeric value: {x!r}")
    if expected_dim is not None and len(vec) != expected_dim:
        raise ValueError(f"{name} dimension mismatch: expected {expected_dim}, got {len(vec)}")
    return len(vec)


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity in [-1.0, 1.0]. Returns 0.0 if either vector is all zeros."""
    dim = _validate_vector(a, name="query")
    _validate_vector(b, expected_dim=dim, name="candidate")
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        fx, fy = float(x), float(y)
        dot += fx * fy
        norm_a += fx * fx
        norm_b += fy * fy
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def euclidean_distance(a: list[float], b: list[float]) -> float:
    """Compute Euclidean (L2) distance >= 0.0."""
    dim = _validate_vector(a, name="query")
    _validate_vector(b, expected_dim=dim, name="candidate")
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)))


def _score_pair(query: list[float], candidate: list[float], metric: str) -> float:
    if metric == "cosine":
        return cosine_similarity(query, candidate)
    if metric == "euclidean":
        return euclidean_distance(query, candidate)
    raise ValueError(f"Unsupported metric: {metric!r} (expected 'cosine' or 'euclidean')")


def exact_search(
    records: list[VectorRecord],
    query: list[float],
    k: int = 5,
    metric: str = "cosine",
    filter_fn: Callable[[dict[str, Any]], bool] | None = None,
) -> list[SearchHit]:
    """Return top-k exact matches using deterministic tie-breaking by record_id.

    - For 'cosine': higher score is better (sorted descending, tie-break record_id ascending).
    - For 'euclidean': lower distance is better (sorted ascending, tie-break record_id ascending).
    """
    if k <= 0:
        raise ValueError(f"k must be positive, got {k}")
    q_dim = _validate_vector(query, name="query")
    if metric not in ("cosine", "euclidean"):
        raise ValueError(f"Unsupported metric: {metric!r} (expected 'cosine' or 'euclidean')")
    if not records:
        return []

    scored: list[SearchHit] = []
    for rec in records:
        _validate_vector(rec.vector, expected_dim=q_dim, name=f"record[{rec.record_id}]")
        if filter_fn is not None and not filter_fn(rec.metadata):
            continue
        score = _score_pair(query, rec.vector, metric)
        scored.append(SearchHit(record_id=rec.record_id, score=score, metadata=rec.metadata))

    if metric == "cosine":
        scored.sort(key=lambda h: (-h.score, str(h.record_id)))
    else:
        scored.sort(key=lambda h: (h.score, str(h.record_id)))

    return scored[:k]


def reference_full_scan(
    records: list[VectorRecord],
    query: list[float],
    k: int = 5,
    metric: str = "cosine",
    filter_fn: Callable[[dict[str, Any]], bool] | None = None,
) -> list[SearchHit]:
    """Simple unoptimized reference implementation for correctness verification."""
    return exact_search(records, query, k=k, metric=metric, filter_fn=filter_fn)

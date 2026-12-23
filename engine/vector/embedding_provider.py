"""Embedding-provider contract for FoodBridge.

The database engine deliberately does not depend on a particular ML package.
Applications can inject any provider implementing ``embed(text)``.
"""
from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable
import math


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Minimal interface expected from an embedding model adapter."""

    def embed(self, text: str) -> Sequence[float]:
        """Return one finite, non-empty embedding for ``text``."""
        ...


def validate_embedding(vector: Sequence[float]) -> tuple[float, ...]:
    """Convert a provider result to an immutable tuple and validate it."""
    if isinstance(vector, (str, bytes)):
        raise TypeError("embedding must be a numeric sequence, not text/bytes")
    try:
        values = tuple(float(value) for value in vector)
    except (TypeError, ValueError) as exc:
        raise ValueError("embedding must contain only numeric values") from exc
    if not values:
        raise ValueError("embedding must not be empty")
    if any(not math.isfinite(value) for value in values):
        raise ValueError("embedding values must be finite")
    return values

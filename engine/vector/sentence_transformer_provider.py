"""Production embedding adapter backed by sentence-transformers.

The dependency is optional: importing FoodBridge does not import PyTorch or
sentence-transformers. The model is loaded only when this provider is created.
"""
from __future__ import annotations

from typing import Sequence

from .embedding_provider import validate_embedding


class SentenceTransformerProvider:
    """Generate semantic text embeddings with a Sentence Transformers model.

    Default model: sentence-transformers/all-MiniLM-L6-v2 (384 dimensions).
    Pass ``device='cuda'`` to force GPU, ``device='cpu'`` for CPU, or
    ``device=None`` to let Sentence Transformers choose automatically.

    ``local_files_only=True`` prevents model downloads and requires the model
    to already exist in the local Hugging Face cache or at ``model_name``.
    """

    def __init__(
        self,
        model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
        *,
        device: str | None = None,
        normalize_embeddings: bool = True,
        local_files_only: bool = False,
        batch_size: int = 32,
    ) -> None:
        if not isinstance(model_name, str) or not model_name.strip():
            raise ValueError("model_name must be a non-empty string")
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise ImportError(
                "SentenceTransformerProvider requires the optional dependency. "
                "Install it with: pip install -r requirements-embeddings.txt"
            ) from exc

        model_kwargs = {"device": device}
        # Newer sentence-transformers versions support local_files_only through
        # model_kwargs; keeping it explicit avoids silently downloading a model.
        if local_files_only:
            model_kwargs["model_kwargs"] = {"local_files_only": True}
        self.model_name = model_name
        self.normalize_embeddings = bool(normalize_embeddings)
        self.batch_size = int(batch_size)
        self._model = SentenceTransformer(model_name, **model_kwargs)
        self.dimension = int(self._model.get_sentence_embedding_dimension())
        if self.dimension <= 0:
            raise ValueError("loaded model returned an invalid embedding dimension")

    def embed(self, text: str) -> Sequence[float]:
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        if not text.strip():
            raise ValueError("text must not be empty")
        result = self._model.encode(
            text,
            convert_to_numpy=True,
            normalize_embeddings=self.normalize_embeddings,
            show_progress_bar=False,
            batch_size=self.batch_size,
        )
        vector = validate_embedding(result)
        if len(vector) != self.dimension:
            raise ValueError(
                f"model returned {len(vector)} values; expected {self.dimension}"
            )
        return vector

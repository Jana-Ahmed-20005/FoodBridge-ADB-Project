import builtins
import sys
import types

import pytest

from engine.vector.sentence_transformer_provider import SentenceTransformerProvider


def test_provider_wraps_sentence_transformer(monkeypatch):
    class FakeModel:
        def __init__(self, name, **kwargs):
            assert name == "test-model"
            assert kwargs["device"] == "cpu"
        def get_sentence_embedding_dimension(self):
            return 3
        def encode(self, text, **kwargs):
            assert text == "fresh bread"
            assert kwargs["normalize_embeddings"] is True
            return [0.1, 0.2, 0.3]

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        types.SimpleNamespace(SentenceTransformer=FakeModel),
    )
    provider = SentenceTransformerProvider("test-model", device="cpu")
    assert provider.dimension == 3
    assert provider.embed("fresh bread") == (0.1, 0.2, 0.3)


def test_provider_rejects_empty_text_before_model_call(monkeypatch):
    class FakeModel:
        def __init__(self, *args, **kwargs):
            pass
        def get_sentence_embedding_dimension(self):
            return 3

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        types.SimpleNamespace(SentenceTransformer=FakeModel),
    )
    provider = SentenceTransformerProvider("test-model")
    with pytest.raises(ValueError, match="must not be empty"):
        provider.embed("  ")


def test_provider_gives_install_instruction_if_dependency_missing(monkeypatch):
    real_import = builtins.__import__
    def guarded_import(name, *args, **kwargs):
        if name == "sentence_transformers":
            raise ImportError("simulated missing optional dependency")
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded_import)
    with pytest.raises(ImportError, match="requirements-embeddings.txt"):
        SentenceTransformerProvider("test-model")

import pytest

sentence_transformers = pytest.importorskip("sentence_transformers")
SentenceTransformer = sentence_transformers.SentenceTransformer

def test_real_embedding_model():
    model = SentenceTransformer(
        "sentence-transformers/all-MiniLM-L6-v2"
    )

    texts = [
        "Fresh bread and vegetables available for collection",
        "Surplus dairy products from a supermarket"
    ]

    embeddings = model.encode(
        texts,
        normalize_embeddings=True
    )

    print("Shape:", embeddings.shape)
    print("First vector:", embeddings[0][:5])

    assert embeddings.shape == (2, 384)
    assert embeddings is not None

    print("Real embedding model test passed!")


if __name__ == "__main__":
    test_real_embedding_model()
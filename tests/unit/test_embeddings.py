import pytest

from app.infra.embeddings import (
    SentenceTransformerEmbedder,
    chunk_text,
    pack_vector,
    unpack_vector,
)


class FakeTokenizer:
    def encode(self, text, *, add_special_tokens):
        assert add_special_tokens is False
        return text.split()

    def decode(self, tokens, *, skip_special_tokens):
        assert skip_special_tokens is True
        return " ".join(tokens)


def test_chunking_respects_token_window_overlap_and_cap():
    tokens = [f"w{i}" for i in range(210)]
    chunks = chunk_text(" ".join(tokens), FakeTokenizer(), max_tokens=96, overlap=16)
    assert [len(chunk.split()) for chunk in chunks] == [96, 96, 50]
    assert chunks[0].split()[-16:] == chunks[1].split()[:16]
    assert chunks[1].split()[-16:] == chunks[2].split()[:16]
    assert len(chunk_text(" ".join(tokens * 50), max_chunks=2)) == 2


def test_chunking_handles_empty_text_and_rejects_bad_limits():
    assert chunk_text("  ", FakeTokenizer()) == []
    with pytest.raises(ValueError):
        chunk_text("words", max_tokens=16, overlap=16)


def test_vector_storage_is_little_endian_float32_with_shape_checks():
    blob = pack_vector((1, 0.5, -0.25), dimension=3)
    assert len(blob) == 12
    assert unpack_vector(blob, dimension=3) == (1.0, 0.5, -0.25)
    with pytest.raises(ValueError):
        pack_vector((1, 2), dimension=3)
    with pytest.raises(ValueError):
        unpack_vector(blob, dimension=2)


class FakeModel:
    tokenizer = FakeTokenizer()

    def get_sentence_embedding_dimension(self):
        return 3

    def encode(self, texts, **kwargs):
        assert kwargs["normalize_embeddings"] is True
        return [[1, 0, 0] for _ in texts]


def test_sentence_transformer_adapter_normalizes_and_checks_model_shape():
    embedder = SentenceTransformerEmbedder("unused-local-path", dimension=3, model=FakeModel())
    assert embedder.encode(["one", "two"]) == [(1.0, 0.0, 0.0)] * 2
    assert embedder.encode([]) == []
    with pytest.raises(ValueError):
        SentenceTransformerEmbedder("unused-local-path", dimension=2, model=FakeModel())

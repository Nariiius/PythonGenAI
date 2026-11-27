"""Local multilingual embeddings, bounded chunking and SQLite vector encoding."""

from __future__ import annotations

import hashlib
import math
import re
import struct
from collections.abc import Sequence
from typing import Any, Protocol


class Embedder(Protocol):
    dimension: int
    version: str

    def encode(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...


def _decode_tokens(tokens: Sequence[Any], tokenizer: Any) -> str:
    if tokenizer is None:
        return " ".join(tokens)
    return tokenizer.decode(tokens, skip_special_tokens=True).strip()


def chunk_text(
    text: str,
    tokenizer: Any = None,
    *,
    max_tokens: int = 96,
    overlap: int = 16,
    max_chunks: int = 96,
) -> list[str]:
    if max_tokens < 1 or overlap < 0 or overlap >= max_tokens or max_chunks < 1:
        raise ValueError("chunk limits are invalid")
    tokens = text.split() if tokenizer is None else tokenizer.encode(text, add_special_tokens=False)
    chunks = []
    step = max_tokens - overlap
    for start in range(0, len(tokens), step):
        chunk = _decode_tokens(tokens[start : start + max_tokens], tokenizer)
        if chunk:
            chunks.append(chunk)
        if start + max_tokens >= len(tokens) or len(chunks) >= max_chunks:
            break
    return chunks


def pack_vector(vector: Sequence[float], *, dimension: int) -> bytes:
    if len(vector) != dimension or dimension < 1:
        raise ValueError("embedding dimension mismatch")
    values = tuple(float(value) for value in vector)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("embedding values must be finite")
    return struct.pack(f"<{dimension}f", *values)


def unpack_vector(blob: bytes, *, dimension: int) -> tuple[float, ...]:
    if dimension < 1 or len(blob) != dimension * 4:
        raise ValueError("stored embedding has an invalid size")
    values = struct.unpack(f"<{dimension}f", blob)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("stored embedding has non-finite values")
    return values


class SentenceTransformerEmbedder:
    """CPU-only embedder that refuses network model downloads at runtime."""

    def __init__(
        self,
        model_path: str,
        *,
        dimension: int = 384,
        version: str = "e8f8c21",
        model: Any = None,
    ) -> None:
        if dimension < 1:
            raise ValueError("embedding dimension must be positive")
        self.dimension = dimension
        self.version = version
        if model is None:
            from sentence_transformers import SentenceTransformer

            model = SentenceTransformer(
                model_path,
                device="cpu",
                local_files_only=True,
                trust_remote_code=False,
                model_kwargs={"use_safetensors": True},
            )
        actual_dimension = model.get_sentence_embedding_dimension()
        if actual_dimension != dimension:
            raise ValueError("configured embedding dimension does not match the local model")
        self.model = model
        self.tokenizer = model.tokenizer

    def encode(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        if not texts:
            return []
        result = self.model.encode(
            list(texts),
            batch_size=32,
            show_progress_bar=False,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        rows = result.tolist() if hasattr(result, "tolist") else result
        vectors = [tuple(float(value) for value in row) for row in rows]
        if len(vectors) != len(texts):
            raise ValueError("embedding model returned an unexpected number of vectors")
        for vector in vectors:
            pack_vector(vector, dimension=self.dimension)
        return vectors


class HashingEmbedder:
    """Deterministic offline fallback; production semantic search uses the bundled model."""

    def __init__(self, dimension: int = 384) -> None:
        if dimension < 1:
            raise ValueError("embedding dimension must be positive")
        self.dimension = dimension
        self.version = f"hash-{dimension}-v1"

    def encode(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        vectors = []
        for text in texts:
            values = [0.0] * self.dimension
            words = re.findall(r"\w+", text.casefold(), flags=re.UNICODE)
            features = list(words)
            for word in words:
                padded = f"^{word}$"
                features.extend(padded[index : index + 3] for index in range(max(0, len(padded) - 2)))
            for feature in features:
                digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
                bucket = int.from_bytes(digest[:4], "little") % self.dimension
                sign = 1.0 if digest[4] & 1 else -1.0
                values[bucket] += sign
            norm = math.sqrt(sum(value * value for value in values))
            vectors.append(
                tuple(value / norm for value in values) if norm else tuple(values)
            )
        return vectors

"""Load and index the small, versioned public fact corpus."""

from __future__ import annotations

import json
from pathlib import Path

from .db import write_tx
from .embeddings import chunk_text, pack_vector

SOURCES_PATH = Path(__file__).resolve().parents[1] / "data" / "sources" / "v1.json"


def seed_public_sources(services, path: Path = SOURCES_PATH) -> int:
    sources = json.loads(path.read_text(encoding="utf-8"))
    prepared = []
    texts = []
    for source in sources:
        chunks = chunk_text(
            source["excerpt"], getattr(services.embedder, "tokenizer", None), max_chunks=8
        )
        prepared.append((source, chunks))
        texts.extend(chunks)
    vectors = services.embedder.encode(texts)
    if len(vectors) != len(texts):
        raise RuntimeError("public source embedding count mismatch")
    encoded = [pack_vector(vector, dimension=services.embedder.dimension) for vector in vectors]
    vector_index = 0
    with write_tx(services.connect) as conn:
        for source, chunks in prepared:
            conn.execute(
                """INSERT INTO public_sources(source_id,version,title,url,checked_date,topic,excerpt)
                   VALUES (?,?,?,?,?,?,?) ON CONFLICT(source_id,version) DO UPDATE SET
                   title=excluded.title,url=excluded.url,checked_date=excluded.checked_date,
                   topic=excluded.topic,excerpt=excluded.excerpt""",
                tuple(source[key] for key in ("source_id", "version", "title", "url", "checked_date", "topic", "excerpt")),
            )
            conn.execute("DELETE FROM chunks WHERE source_id=?", (source["source_id"],))
            conn.executemany(
                """INSERT INTO chunks(
                       source_id,document_id,ordinal,title,body,vector,embedding_version
                   ) VALUES (?,NULL,?,?,?,?,?)""",
                [
                    (
                        source["source_id"],
                        ordinal,
                        source["title"],
                        chunk,
                        encoded[vector_index + ordinal],
                        services.embedder.version,
                    )
                    for ordinal, chunk in enumerate(chunks)
                ],
            )
            vector_index += len(chunks)
    return len(sources)

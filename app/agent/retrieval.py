"""Tenant-filtered lexical and semantic retrieval primitives."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from math import sqrt

from ..domain.clock import utc_now_iso
from ..domain.types import Citation
from ..infra.embeddings import unpack_vector


@dataclass(frozen=True)
class ChunkHit:
    chunk_id: int
    source_id: str
    document_id: str | None
    title: str
    body: str
    url: str
    checked_date: str
    embedding_version: str
    lexical_rank: int | None = None
    semantic_rank: int | None = None
    semantic_score: float | None = None
    fused_score: float = 0.0

    def citation(self) -> Citation:
        return Citation(
            source_id=self.source_id,
            title=self.title,
            url=self.url,
            checked_date=date.fromisoformat(self.checked_date),
            excerpt=self.body,
        )


# Question filler and words that only point at the uploads themselves. Requiring all of them
# in a passage made "check my notes for the Diwali plan" match nothing.
_STOPWORDS = frozenset(
    """a an the is are was were be do does did what whats which who how when where why can could
    would should will tell show give find check look say says said write wrote written about of
    on in at to for from with and or my me i you your it its this that these those please also
    any some there their then so as by if not no yes document documents doc docs note notes file
    files upload uploads uploaded saved summarise summarize summary read open list everything anything""".split()
)


def _query_terms(query: str) -> list[str]:
    words = list(dict.fromkeys(re.findall(r"\w+", query.casefold(), flags=re.UNICODE)))
    return [word for word in words if word not in _STOPWORDS][:12]


def _fts_query(query: str, joiner: str = " AND ") -> str:
    return joiner.join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in _query_terms(query))


def _source_joins() -> str:
    return """LEFT JOIN documents d ON d.document_id=c.document_id
              LEFT JOIN public_sources ps ON ps.source_id=c.source_id
                AND ps.version=(SELECT MAX(p2.version) FROM public_sources p2
                                WHERE p2.source_id=c.source_id)"""


def _access_filter(*, include_private: bool, private_only: bool) -> str:
    public_clause = "(c.source_id IS NOT NULL AND ps.source_id IS NOT NULL)"
    private_clause = (
        "(c.document_id IS NOT NULL AND d.owner_user_id=? AND d.status='active' AND d.expires_at>?)"
    )
    if private_only:
        return private_clause
    if include_private:
        return f"({public_clause} OR {private_clause})"
    return public_clause


def _hit(row, *, lexical_rank: int | None = None) -> ChunkHit:
    return ChunkHit(
        chunk_id=row["chunk_id"],
        source_id=row["source_id"] or row["document_id"],
        document_id=row["document_id"],
        title=row["title"],
        body=row["body"],
        url=row["url"],
        checked_date=row["checked_date"],
        embedding_version=row["embedding_version"],
        lexical_rank=lexical_rank,
    )


def lexical_candidates(
    conn,
    query: str,
    *,
    owner_user_id: str,
    now_iso: str,
    limit: int = 12,
    include_private: bool = True,
    private_only: bool = False,
):
    terms = _query_terms(query)
    if not terms:
        return _recent_private(
            conn,
            owner_user_id=owner_user_id,
            now_iso=now_iso,
            limit=limit,
            private_only=private_only,
        )
    for joiner in (" AND ", " OR ") if len(terms) > 1 else (" AND ",):
        parameters: list = [_fts_query(query, joiner)]
        if include_private or private_only:
            parameters.extend((owner_user_id, now_iso))
        parameters.append(max(1, min(limit, 50)))
        rows = conn.execute(
            f"""SELECT c.chunk_id,c.source_id,c.document_id,c.title,c.body,c.vector,
                       c.embedding_version,COALESCE(ps.url,'/documents/' || d.document_id) AS url,
                       COALESCE(ps.checked_date,substr(d.created_at,1,10)) AS checked_date
                FROM chunks_fts JOIN chunks c ON c.chunk_id=chunks_fts.rowid
                {_source_joins()}
                WHERE chunks_fts MATCH ? AND {_access_filter(include_private=include_private, private_only=private_only)}
                ORDER BY bm25(chunks_fts),c.chunk_id LIMIT ?""",
            parameters,
        ).fetchall()
        if rows:
            break
    return [_hit(row, lexical_rank=index) for index, row in enumerate(rows, start=1)]


def _recent_private(conn, *, owner_user_id: str, now_iso: str, limit: int, private_only: bool):
    """A question with no topic words ("summarise my notes") gets the newest passages."""
    if not private_only:
        return []
    rows = conn.execute(
        f"""SELECT c.chunk_id,c.source_id,c.document_id,c.title,c.body,c.vector,
                   c.embedding_version,COALESCE(ps.url,'/documents/' || d.document_id) AS url,
                   COALESCE(ps.checked_date,substr(d.created_at,1,10)) AS checked_date
            FROM chunks c {_source_joins()}
            WHERE {_access_filter(include_private=False, private_only=True)}
            ORDER BY d.created_at DESC,c.chunk_id LIMIT ?""",
        (owner_user_id, now_iso, max(1, min(limit, 50))),
    ).fetchall()
    return [_hit(row, lexical_rank=index) for index, row in enumerate(rows, start=1)]


def semantic_candidates(
    conn,
    embedding: Sequence[float],
    *,
    owner_user_id: str,
    now_iso: str,
    embedding_version: str,
    dimension: int,
    limit: int = 12,
    include_private: bool = True,
    private_only: bool = False,
) -> list[ChunkHit]:
    query_norm = sqrt(sum(float(value) ** 2 for value in embedding))
    if dimension < 1 or len(embedding) != dimension or not query_norm:
        return []
    parameters: list = []
    if include_private or private_only:
        parameters.extend((owner_user_id, now_iso))
    parameters.append(embedding_version)
    rows = conn.execute(
        f"""SELECT c.chunk_id,c.source_id,c.document_id,c.title,c.body,c.vector,
                   c.embedding_version,COALESCE(ps.url,'/documents/' || d.document_id) AS url,
                   COALESCE(ps.checked_date,substr(d.created_at,1,10)) AS checked_date
            FROM chunks c {_source_joins()}
            WHERE {_access_filter(include_private=include_private, private_only=private_only)}
              AND c.embedding_version=? LIMIT 10000""",
        parameters,
    ).fetchall()
    scored = []
    for row in rows:
        try:
            vector = unpack_vector(row["vector"], dimension=dimension)
        except ValueError:
            continue
        vector_norm = sqrt(sum(value * value for value in vector))
        if not vector_norm:
            continue
        score = sum(float(left) * right for left, right in zip(embedding, vector, strict=True))
        score /= query_norm * vector_norm
        if score >= 0.35:
            scored.append((score, row["chunk_id"], _hit(row)))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        replace(hit, semantic_score=score)
        for score, _chunk_id, hit in scored[: max(1, min(limit, 50))]
    ]


def rank_candidates(
    lexical: Sequence[ChunkHit], semantic: Sequence[ChunkHit], query: str
) -> list[ChunkHit]:
    terms = set(_query_terms(query))
    lexical_rank = {hit.chunk_id: index for index, hit in enumerate(lexical, start=1)}
    semantic_rank = {hit.chunk_id: index for index, hit in enumerate(semantic, start=1)}
    candidates = {hit.chunk_id: hit for hit in (*lexical, *semantic)}
    ranked = []
    for chunk_id, hit in candidates.items():
        title_terms = set(_query_terms(hit.title))
        body_terms = set(_query_terms(hit.body))
        title_overlap = len(terms & title_terms) / len(terms) if terms else 0.0
        body_overlap = len(terms & body_terms) / len(terms) if terms else 0.0
        lexical_position = lexical_rank.get(chunk_id)
        semantic_position = semantic_rank.get(chunk_id)
        fused = (
            (1 / (10 + lexical_position) if lexical_position else 0.0)
            + (1 / (10 + semantic_position) if semantic_position else 0.0)
            + 0.05 * title_overlap
            + 0.05 * body_overlap
        )
        ranked.append(
            replace(
                hit,
                lexical_rank=lexical_position,
                semantic_rank=semantic_position,
                fused_score=fused,
            )
        )
    ranked.sort(key=lambda hit: (-hit.fused_score, hit.chunk_id))
    return ranked


def retrieve(
    services,
    caller,
    query: str,
    *,
    limit: int = 3,
    include_private: bool = True,
    private_only: bool = False,
) -> list[ChunkHit]:
    vectors = services.embedder.encode([query])
    if not vectors:
        return []
    conn = services.connect()
    try:
        now_iso = utc_now_iso(services.clock.now())
        lexical = lexical_candidates(
            conn,
            query,
            owner_user_id=caller.user_id,
            now_iso=now_iso,
            limit=12,
            include_private=include_private,
            private_only=private_only,
        )
        semantic = semantic_candidates(
            conn,
            vectors[0],
            owner_user_id=caller.user_id,
            now_iso=now_iso,
            embedding_version=services.embedder.version,
            dimension=services.embedder.dimension,
            limit=12,
            include_private=include_private,
            private_only=private_only,
        )
    finally:
        conn.close()
    return rank_candidates(lexical, semantic, query)[: max(1, min(limit, 10))]

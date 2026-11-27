"""Tenant-filtered lexical and semantic retrieval primitives."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ..domain.types import Citation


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


def _query_terms(query: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\w+", query.casefold(), flags=re.UNICODE)))[:12]


def _fts_query(query: str) -> str:
    return " AND ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in _query_terms(query))


def _source_joins() -> str:
    return """LEFT JOIN documents d ON d.document_id=c.document_id
              LEFT JOIN public_sources ps ON ps.source_id=c.source_id
                AND ps.version=(SELECT MAX(p2.version) FROM public_sources p2
                                WHERE p2.source_id=c.source_id)"""


def _access_filter() -> str:
    return """((c.source_id IS NOT NULL AND ps.source_id IS NOT NULL)
             OR (c.document_id IS NOT NULL AND d.owner_user_id=?
                 AND d.status='active' AND d.expires_at>?))"""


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


def lexical_candidates(conn, query: str, *, owner_user_id: str, now_iso: str, limit: int = 12):
    terms = _query_terms(query)
    if not terms:
        return []
    rows = conn.execute(
        f"""SELECT c.chunk_id,c.source_id,c.document_id,c.title,c.body,c.vector,
                   c.embedding_version,COALESCE(ps.url,'/documents/' || d.document_id) AS url,
                   COALESCE(ps.checked_date,substr(d.created_at,1,10)) AS checked_date
            FROM chunks_fts JOIN chunks c ON c.chunk_id=chunks_fts.rowid
            {_source_joins()}
            WHERE chunks_fts MATCH ? AND {_access_filter()}
            ORDER BY bm25(chunks_fts),c.chunk_id LIMIT ?""",
        (_fts_query(query), owner_user_id, now_iso, max(1, min(limit, 50))),
    ).fetchall()
    return [_hit(row, lexical_rank=index) for index, row in enumerate(rows, start=1)]

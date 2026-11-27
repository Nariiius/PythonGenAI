from dataclasses import replace

import pytest

from app.agent.retrieval import (
    ChunkHit,
    lexical_candidates,
    rank_candidates,
    retrieve,
    semantic_candidates,
)
from app.domain.clock import utc_now_iso
from app.domain.idempotency import build_intent
from app.domain.types import Caller
from app.infra.db import write_tx
from app.infra.documents import upload_document
from app.infra.embeddings import pack_vector


def _caller(services, role="buyer"):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role=? LIMIT 1", (role,)).fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def _upload(services, caller, key, text):
    intent = build_intent(
        caller,
        "document.upload",
        key,
        {"title": key, "text": text, "synthetic": True},
        f"upload:{key}",
        secret=services.secret,
    )
    return upload_document(
        services, caller, key, text, True, intent, request_id=f"req-{key}"
    )[0]


def test_lexical_search_filters_private_documents_before_ranking(services):
    buyer_a = _caller(services)
    buyer_b_row = services.connect()
    try:
        row = buyer_b_row.execute("SELECT * FROM users WHERE role='buyer' ORDER BY user_id DESC LIMIT 1").fetchone()
    finally:
        buyer_b_row.close()
    buyer_b = Caller(row["user_id"], row["tenant_id"], row["role"])
    owned = _upload(services, buyer_a, "owned", "quasar confidential fees")
    _upload(services, buyer_b, "foreign", "quasar confidential fees")
    conn = services.connect()
    try:
        hits = lexical_candidates(
            conn,
            "quasar confidential",
            owner_user_id=buyer_a.user_id,
            now_iso=utc_now_iso(services.clock.now()),
        )
    finally:
        conn.close()
    assert [hit.document_id for hit in hits] == [owned["document_id"]]
    assert hits[0].url == f"/documents/{owned['document_id']}"


def test_lexical_search_returns_approved_public_citation_and_quotes_terms(services):
    caller = _caller(services)
    text = "A reviewed public source about aurora fees and volatility."
    vector = pack_vector(services.embedder.encode([text])[0], dimension=services.embedder.dimension)
    with write_tx(services.connect) as conn:
        conn.execute(
            "INSERT INTO public_sources(source_id,version,title,url,checked_date,topic,excerpt) VALUES (?,?,?,?,?,?,?)",
            ("public-aurora", "v1", "Aurora guide", "https://example.test/aurora", "2026-11-27", "fees", text),
        )
        conn.execute(
            "INSERT INTO chunks(source_id,document_id,ordinal,title,body,vector,embedding_version) VALUES (?,NULL,0,?,?,?,?)",
            ("public-aurora", "Aurora guide", text, vector, services.embedder.version),
        )
    conn = services.connect()
    try:
        hits = lexical_candidates(
            conn,
            "aurora fees",
            owner_user_id=caller.user_id,
            now_iso=utc_now_iso(services.clock.now()),
        )
        unsafe = lexical_candidates(
            conn,
            'aurora" OR *',
            owner_user_id=caller.user_id,
            now_iso=utc_now_iso(services.clock.now()),
        )
    finally:
        conn.close()
    assert len(hits) == 1
    assert {hit.source_id for hit in unsafe} <= {"public-aurora"}  # quoted terms, never a wildcard
    citation = hits[0].citation()
    assert citation.source_id == "public-aurora"
    assert citation.url == "https://example.test/aurora"
    assert citation.checked_date.isoformat() == "2026-11-27"


def test_semantic_search_filters_owner_and_embedding_version(services):
    buyer_a = _caller(services)
    buyer_b_conn = services.connect()
    try:
        row = buyer_b_conn.execute(
            "SELECT * FROM users WHERE role='buyer' ORDER BY user_id DESC LIMIT 1"
        ).fetchone()
    finally:
        buyer_b_conn.close()
    buyer_b = Caller(row["user_id"], row["tenant_id"], row["role"])
    owned = _upload(services, buyer_a, "semantic-owned", "amber nebula account costs")
    _upload(services, buyer_b, "semantic-foreign", "amber nebula account costs")
    query_vector = services.embedder.encode(["amber nebula account costs"])[0]
    conn = services.connect()
    try:
        hits = semantic_candidates(
            conn,
            query_vector,
            owner_user_id=buyer_a.user_id,
            now_iso=utc_now_iso(services.clock.now()),
            embedding_version=services.embedder.version,
            dimension=services.embedder.dimension,
        )
        outdated = semantic_candidates(
            conn,
            query_vector,
            owner_user_id=buyer_a.user_id,
            now_iso=utc_now_iso(services.clock.now()),
            embedding_version="old-model",
            dimension=services.embedder.dimension,
        )
    finally:
        conn.close()
    assert [hit.document_id for hit in hits] == [owned["document_id"]]
    assert hits[0].semantic_score == pytest.approx(1.0)
    assert outdated == []


def test_public_only_search_does_not_expose_private_document_chunks(services):
    caller = _caller(services)
    _upload(services, caller, "private-only", "violet comet private notes")
    vector = services.embedder.encode(["violet comet private notes"])[0]
    conn = services.connect()
    try:
        lexical = lexical_candidates(
            conn,
            "violet comet",
            owner_user_id=caller.user_id,
            now_iso=utc_now_iso(services.clock.now()),
            include_private=False,
        )
        semantic = semantic_candidates(
            conn,
            vector,
            owner_user_id=caller.user_id,
            now_iso=utc_now_iso(services.clock.now()),
            embedding_version=services.embedder.version,
            dimension=services.embedder.dimension,
            include_private=False,
        )
    finally:
        conn.close()
    assert lexical == semantic == []


def test_private_only_search_excludes_public_sources(services):
    caller = _caller(services)
    _upload(services, caller, "private-aurora", "aurora retention fee is 17 rupees")
    body = "aurora retention fee is 17 rupees"
    vector = pack_vector(services.embedder.encode([body])[0], dimension=services.embedder.dimension)
    with write_tx(services.connect) as conn:
        conn.execute(
            "INSERT INTO public_sources(source_id,version,title,url,checked_date,topic,excerpt) VALUES (?,?,?,?,?,?,?)",
            ("public-aurora-private-test", "v1", "Aurora public guide", "https://example.test/aurora", "2026-11-27", "fees", body),
        )
        conn.execute(
            "INSERT INTO chunks(source_id,document_id,ordinal,title,body,vector,embedding_version) VALUES (?,NULL,0,?,?,?,?)",
            ("public-aurora-private-test", "Aurora public guide", body, vector, services.embedder.version),
        )

    hits = retrieve(services, caller, "aurora retention fee", private_only=True)
    assert hits
    assert all(hit.document_id is not None for hit in hits)


def test_hybrid_rank_rewards_both_matches_and_uses_stable_ties():
    lexical_hit = ChunkHit(1, "public-a", None, "Fees", "annual fees", "/a", "2026-11-27", "v1")
    semantic_hit = ChunkHit(
        2, "public-b", None, "Gold costs", "annual charges", "/b", "2026-11-27", "v1"
    )
    both_hit = ChunkHit(
        3, "public-c", None, "Fees and costs", "annual fees and charges", "/c", "2026-11-27", "v1"
    )
    ranked = rank_candidates(
        [lexical_hit, both_hit],
        [replace(semantic_hit, semantic_score=0.8), both_hit],
        "fees costs",
    )
    assert ranked[0].chunk_id == 3
    assert ranked[0].lexical_rank == 2
    assert ranked[0].semantic_rank == 2
    assert [hit.chunk_id for hit in rank_candidates([], [semantic_hit, lexical_hit], "none")] == [
        2,
        1,
    ]

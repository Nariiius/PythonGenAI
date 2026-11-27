from app.agent.retrieval import lexical_candidates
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
    assert unsafe == []
    citation = hits[0].citation()
    assert citation.source_id == "public-aurora"
    assert citation.url == "https://example.test/aurora"
    assert citation.checked_date.isoformat() == "2026-11-27"

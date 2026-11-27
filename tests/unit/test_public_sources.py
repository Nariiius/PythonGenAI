from app.agent.retrieval import lexical_candidates
from app.domain.clock import utc_now_iso
from app.infra.sources import seed_public_sources


def test_public_sources_are_versioned_reindexable_and_retrievable(services):
    first_count = seed_public_sources(services)
    second_count = seed_public_sources(services)
    conn = services.connect()
    try:
        source_count = conn.execute("SELECT COUNT(*) FROM public_sources").fetchone()[0]
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks WHERE source_id IS NOT NULL").fetchone()[0]
        hits = lexical_candidates(
            conn,
            "digital gold not regulated SEBI",
            owner_user_id="11111111-1111-4111-8111-111111111111",
            now_iso=utc_now_iso(services.clock.now()),
        )
    finally:
        conn.close()
    assert first_count == second_count == 4
    assert source_count == chunk_count == 4
    assert hits[0].source_id == "sebi-digital-gold"

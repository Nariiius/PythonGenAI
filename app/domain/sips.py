"""SIP proposal, lifecycle and exactly-once scheduled instalment services."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from ..infra.db import write_tx
from .clock import Clock, parse_utc, today_ist, utc_now_iso
from .guards import require_proposal_not_revoked, require_writes_allowed
from .idempotency import ReplayIntent, apply_replay, find_replay, save_result
from .money import calculate_purchase, parse_amount
from .pricing import fetch_price
from .serializers import sip_proposal_dict, sip_view_dict
from .sip_schedule import next_occurrence, plan_schedule, resume_date
from .types import (
    AmountError,
    Caller,
    DomainError,
    Frequency,
    Page,
    PriceUnavailable,
    Receipt,
    RunSummary,
    ScheduleTerms,
    SipProposal,
    SipRequest,
    SipView,
    SlotResult,
)


def _replay(
    services, intent: ReplayIntent, request_id: str, operation: str, *, include_expired: bool = False
):
    conn = services.connect()
    try:
        result = find_replay(conn, intent, services.clock.now(), include_expired=include_expired)
    finally:
        conn.close()
    if result is not None:
        services.logger.emit(
            "idempotent_replay",
            request_id=request_id,
            user_id=intent.owner_user_id,
            operation=operation,
            status=result.http_status,
            idempotency_key=intent.key_digest,
        )
    return result


def _terms_json(terms: ScheduleTerms) -> str:
    return json.dumps(
        {
            "total_inr": format(terms.total_inr, ".2f"),
            "frequency": terms.frequency.value,
            "requested_start_date": terms.requested_start_date.isoformat()
            if terms.requested_start_date
            else None,
            "start_date": terms.start_date.isoformat(),
            "anchor_day": terms.anchor_day,
            "adjusted": terms.adjusted,
            "next_dates": [item.isoformat() for item in terms.next_dates],
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _terms_from_json(raw: str) -> ScheduleTerms:
    data = json.loads(raw)
    return ScheduleTerms(
        total_inr=Decimal(data["total_inr"]),
        frequency=Frequency(data["frequency"]),
        requested_start_date=date.fromisoformat(data["requested_start_date"])
        if data["requested_start_date"]
        else None,
        start_date=date.fromisoformat(data["start_date"]),
        anchor_day=data["anchor_day"],
        adjusted=bool(data["adjusted"]),
        next_dates=tuple(date.fromisoformat(item) for item in data["next_dates"]),
    )


def _view(row: sqlite3.Row) -> SipView:
    return SipView(
        sip_id=row["sip_id"],
        owner_user_id=row["owner_user_id"],
        status=row["status"],
        version=int(row["version"]),
        total_inr=Decimal(row["total_inr"]),
        frequency=Frequency(row["frequency"]),
        start_date=date.fromisoformat(row["start_date"]),
        anchor_day=row["anchor_day"],
        next_run_date=date.fromisoformat(row["next_run_date"]) if row["next_run_date"] else None,
        created_at=parse_utc(row["created_at"]),
        updated_at=parse_utc(row["updated_at"]),
    )


def _receipt(row: sqlite3.Row) -> Receipt:
    return Receipt(
        ledger_tx_id=row["ledger_tx_id"],
        kind=row["kind"],
        total_inr=Decimal(row["total_inr"]),
        gold_value_inr=Decimal(row["gold_value_inr"]),
        gst_inr=Decimal(row["gst_inr"]),
        buy_price_per_gram=Decimal(row["buy_price_per_gram"]),
        grams=Decimal(row["grams"]),
        price_source=row["price_source"],
        price_observed_at=parse_utc(row["price_observed_at"]),
        committed_at=parse_utc(row["committed_at"]),
        proposal_id=row["proposal_id"],
        sip_id=row["sip_id"],
        scheduled_date=date.fromisoformat(row["scheduled_date"]),
    )


def prepare_sip(services, request: SipRequest, *, now: datetime) -> ScheduleTerms:
    total = parse_amount(
        format(request.total_inr, "f"),
        minimum=services.settings.min_purchase_inr,
        maximum=services.settings.max_purchase_inr,
    )
    normalized = SipRequest(total, request.frequency, request.start_date, request.anchor_day)
    return plan_schedule(normalized, today_ist(now))


def store_sip_proposal(
    conn, services, caller: Caller, request: SipRequest, *, now: datetime, request_id: str
) -> dict:
    terms = prepare_sip(services, request, now=now)
    expires = now + timedelta(seconds=services.settings.sip_proposal_ttl_seconds)
    terms = replace(terms, created_at=now, expires_at=expires)
    proposal = SipProposal(str(uuid.uuid4()), terms, now, expires)
    conn.execute(
        "INSERT INTO proposals(proposal_id,owner_user_id,kind,terms_json,created_at,expires_at) "
        "VALUES (?,?,'sip',?,?,?)",
        (
            proposal.proposal_id,
            caller.user_id,
            _terms_json(terms),
            utc_now_iso(now),
            utc_now_iso(expires),
        ),
    )
    from ..infra.audit import record

    record(
        conn,
        event_type="proposal_created",
        request_id=request_id,
        user_id=caller.user_id,
        occurred_at=now,
        fields={
            "proposal_id": proposal.proposal_id,
            "kind": "sip",
            "total_inr": format(terms.total_inr, ".2f"),
            "frequency": terms.frequency.value,
            "start_date": terms.start_date.isoformat(),
        },
    )
    return sip_proposal_dict(proposal)


def preview_sip(
    services, caller: Caller, request: SipRequest, intent: ReplayIntent, *, request_id: str
) -> tuple[dict, bool]:
    # The approval deadline and an explicit request's replay lifetime are independent.
    # Include expired records when upgrading from versions that used the same deadline for both.
    stored = _replay(services, intent, request_id, "sip.preview", include_expired=intent.explicit)
    if stored:
        return apply_replay(stored.payload), True
    with write_tx(services.connect) as conn:
        now = services.clock.now()
        stored = find_replay(conn, intent, now, include_expired=intent.explicit)
        if stored:
            return apply_replay(stored.payload), True
        payload = store_sip_proposal(
            conn, services, caller, request, now=now, request_id=request_id
        )
        scoped = replace(intent, scope_kind="proposal", scope_id=payload["proposal_id"])
        expiry = None if intent.explicit else parse_utc(payload["expires_at"])
        save_result(conn, scoped, payload, now, http_status=201, expires_at=expiry)
    return payload, False


def _approval_snapshot(payload: dict) -> dict:
    # SIP creation always starts at version 1. These fields never change on the
    # plan, so they also recover the original response for older replay records.
    return {
        **payload,
        "status": "active",
        "version": 1,
        "next_run_date": payload["start_date"],
        "updated_at": payload["created_at"],
    }


def confirm_sip(
    services, caller: Caller, proposal_id: str, intent: ReplayIntent, *, request_id: str
) -> tuple[dict, bool]:
    stored = _replay(services, intent, request_id, "sip.confirm")
    if stored:
        return apply_replay(_approval_snapshot(stored.payload)), True
    with write_tx(services.connect) as conn:
        now = services.clock.now()
        stored = find_replay(conn, intent, now)
        if stored:
            return apply_replay(_approval_snapshot(stored.payload)), True
        row = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id=? AND owner_user_id=?",
            (proposal_id, caller.user_id),
        ).fetchone()
        if row is None:
            raise DomainError("not_found", "Proposal not found.", status=404)
        if row["kind"] != "sip":
            raise DomainError("proposal_kind_mismatch", "This proposal is not a SIP.", status=409)
        require_proposal_not_revoked(row["revoked_at"])
        services.logger.emit(
            "approval_received",
            request_id=request_id,
            user_id=caller.user_id,
            proposal_id=proposal_id,
            operation="sip.confirm",
            idempotency_key=intent.key_digest,
        )
        if row["confirmed_at"]:
            existing = conn.execute(
                "SELECT * FROM sips WHERE proposal_id=?", (proposal_id,)
            ).fetchone()
            if existing is None:
                raise DomainError("not_found", "SIP not found.", status=404)
            payload = _approval_snapshot(sip_view_dict(_view(existing)))
            save_result(conn, intent, payload, now, http_status=201)
            return apply_replay(payload), True
        if parse_utc(row["expires_at"]) <= now:
            raise DomainError("proposal_expired", "This SIP proposal has expired.", status=409)
        terms = _terms_from_json(row["terms_json"])
        if terms.start_date < today_ist(now):
            raise DomainError(
                "start_date_passed", "The approved start date has passed.", status=409
            )
        require_writes_allowed(conn)
        sip_id = str(uuid.uuid4())
        stamp = utc_now_iso(now)
        conn.execute(
            """INSERT INTO sips(sip_id,owner_user_id,proposal_id,total_inr,frequency,start_date,
               anchor_day,next_run_date,status,version,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,'active',1,?,?)""",
            (
                sip_id,
                caller.user_id,
                proposal_id,
                format(terms.total_inr, ".2f"),
                terms.frequency.value,
                terms.start_date.isoformat(),
                terms.anchor_day,
                terms.start_date.isoformat(),
                stamp,
                stamp,
            ),
        )
        conn.execute(
            "UPDATE proposals SET confirmed_at=? WHERE proposal_id=?", (stamp, proposal_id)
        )
        view = _view(conn.execute("SELECT * FROM sips WHERE sip_id=?", (sip_id,)).fetchone())
        payload = sip_view_dict(view)
        save_result(conn, intent, payload, now, http_status=201)
        from ..infra.audit import record

        record(
            conn,
            event_type="sip_created",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={
                "sip_id": sip_id,
                "proposal_id": proposal_id,
                "total_inr": format(terms.total_inr, ".2f"),
                "frequency": terms.frequency.value,
                "start_date": terms.start_date.isoformat(),
                "status": "active",
            },
        )
    return payload, False


def get_sip(services, caller: Caller, sip_id: str) -> SipView:
    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT * FROM sips WHERE sip_id=? AND owner_user_id=?", (sip_id, caller.user_id)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise DomainError("not_found", "SIP not found.", status=404)
    return _view(row)


def list_sips(services, caller: Caller, *, status: str | None, limit: int, offset: int) -> Page:
    conn = services.connect()
    try:
        if status is not None and status not in {"active", "paused", "cancelled"}:
            raise DomainError("invalid_status", "Unknown SIP status.", status=422)
        where = "owner_user_id=?" + (" AND status=?" if status else "")
        params = (
            (caller.user_id, status, limit + 1, offset)
            if status
            else (caller.user_id, limit + 1, offset)
        )
        rows = conn.execute(
            f"SELECT * FROM sips WHERE {where} ORDER BY created_at DESC,sip_id DESC LIMIT ? OFFSET ?",
            params,
        ).fetchall()
    finally:
        conn.close()
    return Page(tuple(_view(row) for row in rows[:limit]), limit, offset, len(rows) > limit)


def list_instalments(services, caller: Caller, sip_id: str, *, limit: int, offset: int) -> Page:
    conn = services.connect()
    try:
        owned = conn.execute(
            "SELECT 1 FROM sips WHERE sip_id=? AND owner_user_id=?", (sip_id, caller.user_id)
        ).fetchone()
        if owned is None:
            raise DomainError("not_found", "SIP not found.", status=404)
        rows = conn.execute(
            "SELECT * FROM ledger WHERE sip_id=? ORDER BY scheduled_date DESC,ledger_tx_id DESC LIMIT ? OFFSET ?",
            (sip_id, limit + 1, offset),
        ).fetchall()
    finally:
        conn.close()
    return Page(tuple(_receipt(row) for row in rows[:limit]), limit, offset, len(rows) > limit)


def _next_unrecorded_date(conn, sip: sqlite3.Row, candidate: str) -> str:
    latest = conn.execute(
        "SELECT MAX(scheduled_date) FROM ledger WHERE sip_id=?", (sip["sip_id"],)
    ).fetchone()[0]
    if latest is None or latest < candidate:
        return candidate
    return next_occurrence(
        date.fromisoformat(latest), Frequency(sip["frequency"]), sip["anchor_day"]
    ).isoformat()


def transition_sip(
    services,
    caller: Caller,
    sip_id: str,
    action: str,
    expected_version: int,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    operation = f"sip.{action}"
    stored = _replay(services, intent, request_id, operation)
    if stored:
        return apply_replay(stored.payload), True
    with write_tx(services.connect) as conn:
        now = services.clock.now()
        stored = find_replay(conn, intent, now)
        if stored:
            return apply_replay(stored.payload), True
        row = conn.execute(
            "SELECT * FROM sips WHERE sip_id=? AND owner_user_id=?", (sip_id, caller.user_id)
        ).fetchone()
        if row is None:
            raise DomainError("not_found", "SIP not found.", status=404)
        target = {"pause": "paused", "resume": "active", "cancel": "cancelled"}[action]
        if int(row["version"]) != expected_version:
            raise DomainError(
                "sip_version_conflict", "SIP changed. Reload it before retrying.", status=409
            )
        current = row["status"]
        if current == target:
            payload = sip_view_dict(_view(row))
            save_result(conn, intent, payload, now)
            return payload, False
        if current == "cancelled":
            raise DomainError("sip_terminal", "A cancelled SIP cannot be changed.", status=409)
        if action == "pause" and current != "active" or action == "resume" and current != "paused":
            raise DomainError(
                "invalid_transition", "This SIP transition is not allowed.", status=409
            )
        next_date = row["next_run_date"]
        if action == "cancel":
            next_date = None
        elif action == "resume":
            first_after_resume = resume_date(
                date.fromisoformat(row["start_date"]),
                today_ist(now),
                Frequency(row["frequency"]),
                row["anchor_day"],
            ).isoformat()
            next_date = _next_unrecorded_date(conn, row, max(next_date or "", first_after_resume))
        stamp = utc_now_iso(now)
        version = expected_version + 1
        conn.execute(
            "UPDATE sips SET status=?,next_run_date=?,version=?,updated_at=? WHERE sip_id=?",
            (target, next_date, version, stamp, sip_id),
        )
        updated = _view(conn.execute("SELECT * FROM sips WHERE sip_id=?", (sip_id,)).fetchone())
        payload = sip_view_dict(updated)
        save_result(conn, intent, payload, now)
        from ..infra.audit import record

        record(
            conn,
            event_type="sip_transitioned",
            request_id=request_id,
            user_id=caller.user_id,
            occurred_at=now,
            fields={"sip_id": sip_id, "status": target, "version": version},
        )
    return payload, False


def _recover_stale_cursor(conn, sip: sqlite3.Row, clock: Clock) -> bool:
    candidate = sip["next_run_date"]
    next_date = _next_unrecorded_date(conn, sip, candidate)
    if next_date == candidate:
        return False
    updated = conn.execute(
        """UPDATE sips SET next_run_date=?,updated_at=?
           WHERE sip_id=? AND status='active' AND next_run_date=?""",
        (next_date, utc_now_iso(clock.now()), sip["sip_id"], candidate),
    )
    return updated.rowcount == 1


def execute_slot(
    services, sip_id: str, scheduled_date: date, *, request_id: str | None = None
) -> SlotResult:
    stamp_id = request_id or str(uuid.uuid4())
    scheduled = scheduled_date.isoformat()
    conn = services.connect()
    try:
        prior = conn.execute(
            "SELECT * FROM ledger WHERE sip_id=? AND scheduled_date=?",
            (sip_id, scheduled),
        ).fetchone()
        row = conn.execute("SELECT * FROM sips WHERE sip_id=?", (sip_id,)).fetchone()
    finally:
        conn.close()
    if prior:
        if row is not None and row["status"] == "active" and row["next_run_date"] == scheduled:
            with write_tx(services.connect) as conn:
                _recover_stale_cursor(conn, row, services.clock)
        return SlotResult("replayed", _receipt(prior), sip_id, scheduled_date)
    if row is None or row["status"] != "active" or row["next_run_date"] != scheduled:
        return SlotResult(
            "skipped", sip_id=sip_id, scheduled_date=scheduled_date, reason_code="slot_not_due"
        )
    total = parse_amount(
        row["total_inr"],
        minimum=services.settings.min_purchase_inr,
        maximum=services.settings.max_purchase_inr,
    )
    snapshot = fetch_price(
        services, purpose="transaction", request_id=stamp_id, user_id=row["owner_user_id"]
    )
    breakdown = calculate_purchase(
        total, snapshot.price_inr_per_gram, maximum=services.settings.max_purchase_inr
    )
    with write_tx(services.connect) as conn:
        prior = conn.execute(
            "SELECT * FROM ledger WHERE sip_id=? AND scheduled_date=?",
            (sip_id, scheduled),
        ).fetchone()
        if prior:
            return SlotResult("replayed", _receipt(prior), sip_id, scheduled_date)
        current = conn.execute("SELECT * FROM sips WHERE sip_id=?", (sip_id,)).fetchone()
        if (
            current is None
            or current["status"] != "active"
            or current["next_run_date"] != scheduled
        ):
            return SlotResult(
                "skipped", sip_id=sip_id, scheduled_date=scheduled_date, reason_code="slot_changed"
            )
        # An older resume could rewind into a skipped date before the latest receipt.
        if _recover_stale_cursor(conn, current, services.clock):
            return SlotResult(
                "skipped", sip_id=sip_id, scheduled_date=scheduled_date, reason_code="slot_already_passed"
            )
        require_writes_allowed(conn)
        now = services.clock.now()
        if (
            snapshot.observed_at is None
            or now < snapshot.observed_at
            or (now - snapshot.observed_at).total_seconds() >= services.settings.price_ttl_seconds
        ):
            raise PriceUnavailable()
        ledger_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO ledger(ledger_tx_id,owner_user_id,kind,total_inr,gold_value_inr,gst_inr,
               buy_price_per_gram,grams,price_source,price_observed_at,committed_at,proposal_id,sip_id,scheduled_date)
               VALUES (?,?,'sip_instalment',?,?,?,?,?,?,?, ?,NULL,?,?)""",
            (
                ledger_id,
                current["owner_user_id"],
                format(breakdown.total_inr, ".2f"),
                format(breakdown.gold_value_inr, ".2f"),
                format(breakdown.gst_inr, ".2f"),
                format(breakdown.buy_price_per_gram, ".2f"),
                format(breakdown.grams, ".4f"),
                snapshot.price_source,
                utc_now_iso(snapshot.observed_at),
                utc_now_iso(now),
                sip_id,
                scheduled,
            ),
        )
        cursor = next_occurrence(
            scheduled_date, Frequency(current["frequency"]), current["anchor_day"]
        )
        conn.execute(
            "UPDATE sips SET next_run_date=?,updated_at=? WHERE sip_id=?",
            (cursor.isoformat(), utc_now_iso(now), sip_id),
        )
        from ..infra.audit import record

        record(
            conn,
            event_type="sip_instalment_committed",
            request_id=stamp_id,
            user_id=current["owner_user_id"],
            occurred_at=now,
            fields={
                "sip_id": sip_id,
                "ledger_tx_id": ledger_id,
                "scheduled_date": scheduled,
                **breakdown.as_strings(),
                "price_source": snapshot.price_source,
                "price_inr_per_gram": format(breakdown.buy_price_per_gram, ".2f"),
                "price_observed_at": utc_now_iso(snapshot.observed_at),
                "price_stale": snapshot.price_stale,
                "status": "committed",
            },
        )
        receipt = Receipt(
            ledger_tx_id=ledger_id,
            kind="sip_instalment",
            total_inr=breakdown.total_inr,
            gold_value_inr=breakdown.gold_value_inr,
            gst_inr=breakdown.gst_inr,
            buy_price_per_gram=breakdown.buy_price_per_gram,
            grams=breakdown.grams,
            price_source=snapshot.price_source,
            price_observed_at=snapshot.observed_at,
            committed_at=now,
            sip_id=sip_id,
            scheduled_date=scheduled_date,
        )
    return SlotResult("committed", receipt, sip_id, scheduled_date)


def run_due(services, *, through_date: date | None = None, limit: int = 50) -> RunSummary:
    if not 1 <= limit <= 100:
        raise DomainError("invalid_limit", "Run limit must be between 1 and 100.", status=422)
    through = through_date or today_ist(services.clock.now())
    attempted = committed = replayed = skipped = blocked = 0
    receipt_ids: list[str] = []
    blocked_plans: list[str] = []
    reason = None
    while attempted < limit:
        placeholders = ",".join("?" for _ in blocked_plans)
        conn = services.connect()
        try:
            row = conn.execute(
                f"""SELECT sip_id,owner_user_id,next_run_date FROM sips
                    WHERE status='active' AND next_run_date<=?
                      AND sip_id NOT IN ({placeholders})
                    ORDER BY next_run_date,sip_id LIMIT 1""",
                (through.isoformat(), *blocked_plans),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            break
        attempted += 1
        request_id = str(uuid.uuid4())
        try:
            result = execute_slot(
                services,
                row["sip_id"],
                date.fromisoformat(row["next_run_date"]),
                request_id=request_id,
            )
        except DomainError as exc:
            blocked += 1
            reason = exc.code
            services.logger.emit(
                "sip_instalment_blocked",
                request_id=request_id,
                user_id=row["owner_user_id"],
                sip_id=row["sip_id"],
                scheduled_date=row["next_run_date"],
                status="blocked",
                error_code=exc.code,
            )
            if not isinstance(exc, AmountError) or exc.status != 422:
                break
            blocked_plans.append(row["sip_id"])
            continue
        if result.status == "committed":
            committed += 1
            receipt_ids.append(result.receipt.ledger_tx_id)
        elif result.status == "replayed":
            replayed += 1
            receipt_ids.append(result.receipt.ledger_tx_id)
        else:
            skipped += 1
    conn = services.connect()
    try:
        has_more = (
            conn.execute(
                "SELECT 1 FROM sips WHERE status='active' AND next_run_date<=? LIMIT 1",
                (through.isoformat(),),
            ).fetchone()
            is not None
        )
    finally:
        conn.close()
    return RunSummary(
        attempted, committed, replayed, skipped, blocked, has_more, tuple(receipt_ids), reason
    )

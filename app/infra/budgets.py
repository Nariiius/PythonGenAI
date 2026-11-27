"""Atomic fixed-window request budgets shared by application workers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from ..domain.clock import utc_now_iso
from ..domain.types import Caller, DomainError
from .db import write_tx


@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    remaining: int
    retry_after_seconds: int


def take_budget(
    services,
    caller: Caller,
    *,
    bucket: str,
    now: datetime,
    caller_limit: int,
    global_limit: int,
    window_seconds: int,
) -> BudgetDecision:
    if min(caller_limit, global_limit, window_seconds) < 1:
        raise ValueError("budget limits and window must be positive")
    window_start = int(now.timestamp()) // window_seconds * window_seconds
    end = window_start + window_seconds
    expires_at = utc_now_iso(datetime.fromtimestamp(end, tz=now.tzinfo) + timedelta(seconds=1))
    scopes = ((caller.user_id, caller_limit), ("__global__", global_limit))
    try:
        with write_tx(services.connect) as conn:
            current: dict[str, int] = {}
            for scope_key, _limit in scopes:
                row = conn.execute(
                    "SELECT used FROM budgets WHERE bucket_name=? AND scope_key=? AND window_start=?",
                    (bucket, scope_key, window_start),
                ).fetchone()
                current[scope_key] = int(row["used"]) if row else 0
            blocked = [current[key] >= limit for key, limit in scopes]
            if any(blocked):
                return BudgetDecision(False, 0, max(1, end - int(now.timestamp())))
            for scope_key, _limit in scopes:
                conn.execute(
                    """INSERT INTO budgets(bucket_name,scope_key,window_start,used,expires_at)
                       VALUES (?,?,?,1,?) ON CONFLICT(bucket_name,scope_key,window_start)
                       DO UPDATE SET used=used+1,expires_at=excluded.expires_at""",
                    (bucket, scope_key, window_start, expires_at),
                )
    except DomainError:
        raise
    except Exception as exc:
        raise DomainError(
            "budget_unavailable",
            "Request capacity could not be checked; retry shortly.",
            status=503,
        ) from exc
    return BudgetDecision(
        True, caller_limit - current[caller.user_id] - 1, end - int(now.timestamp())
    )

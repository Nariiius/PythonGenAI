"""Reconstruct one user's story from JSONL logs alone.

The trace tool deliberately reads no database.  It filters the exact user ID,
validates timestamps, deduplicates re-exported audit events by stable ID and
orders by timestamp with input position as the tie-breaker.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REQUIRED = ("timestamp", "level", "request_id", "user_id", "event_type")

INTERESTING = (
    "event_id",
    "intent",
    "language",
    "status",
    "error_code",
    "reason_code",
    "proposal_id",
    "ledger_tx_id",
    "sip_id",
    "scheduled_date",
    "price_source",
    "price_inr_per_gram",
    "price_observed_at",
    "price_age_seconds",
    "total_inr",
    "gold_value_inr",
    "gst_inr",
    "buy_price_per_gram",
    "grams",
    "price_stale",
    "idempotency_key",
    "conversation_id",
    "turn_id",
    "document_id",
    "ticket_id",
    "model_mode",
    "source_ids",
    "attempted",
    "committed",
    "replayed",
    "skipped",
    "blocked",
    "security_event",
    "actor_user_id",
    "latency_ms",
)


@dataclass(frozen=True)
class Event:
    position: int
    timestamp: datetime
    data: dict[str, Any]


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must carry an offset")
    return parsed.astimezone(UTC)


def load_events(path: Path, user_id: str, *, warn: Any = None) -> list[Event]:
    events: list[Event] = []
    seen_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for position, line in enumerate(handle):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                if not isinstance(data, dict) or any(key not in data for key in REQUIRED):
                    raise ValueError("missing required keys")
                if data.get("user_id") != user_id:
                    continue
                timestamp = _parse_timestamp(str(data["timestamp"]))
            except (ValueError, TypeError, json.JSONDecodeError):
                if warn:
                    warn(f"skipped malformed log line at position {position + 1}")
                continue
            event_id = data.get("event_id")
            if isinstance(event_id, str) and event_id:
                if event_id in seen_ids:
                    continue
                seen_ids.add(event_id)
            events.append(Event(position=position, timestamp=timestamp, data=data))
    # Older workers also logged a receipt directly, without the outbox event ID.
    def receipt_key(event: Event) -> tuple:
        return event.data["event_type"], event.data.get("ledger_tx_id")

    receipts = {"purchase_committed", "sip_instalment_committed"}
    exported = {
        receipt_key(event)
        for event in events
        if event.data["event_type"] in receipts and event.data.get("event_id")
    }
    events = [
        event
        for event in events
        if event.data.get("event_id") or receipt_key(event) not in exported
    ]
    events.sort(key=lambda event: (event.timestamp, event.position))
    return events


def _human(event: Event) -> str:
    data = event.data
    stamp = event.timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    head = f"{stamp}  {data['event_type']:<28} req={data['request_id']}"
    extras = []
    for key in INTERESTING:
        value = data.get(key)
        if value is not None:
            extras.append(f"{key}={value}")
    return head + ("  " + " ".join(extras) if extras else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("user_id")
    parser.add_argument("--log-file", default="logs/app.jsonl")
    parser.add_argument("--jsonl", action="store_true", dest="jsonl")
    args = parser.parse_args(argv)

    path = Path(args.log_file)
    if not path.exists():
        print(f"log file not found: {path}", file=sys.stderr)
        return 2

    def warn(message: str) -> None:
        print(f"warning: {message}", file=sys.stderr)

    events = load_events(path, args.user_id, warn=warn)
    if not events:
        print(f"no events for user {args.user_id}", file=sys.stderr)
        return 1
    if args.jsonl:
        for event in events:
            print(json.dumps(event.data, ensure_ascii=False, separators=(",", ":")))
    else:
        for event in events:
            print(_human(event))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

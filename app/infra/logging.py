"""One-JSON-object-per-line structured logging.

Both sinks receive the same redacted event.  Only allowlisted fields can be
written, so a caller cannot accidentally log an utterance, token, prompt or
provider exception body.  Audit delivery uses the same sink but preserves the
original timestamp and stable event ID.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REQUIRED_KEYS = ("timestamp", "level", "request_id", "user_id", "event_type")

ALLOWED_FIELDS = frozenset(
    {
        "message_preview",
        "intent",
        "language",
        "tool_calls",
        "price_source",
        "price_inr_per_gram",
        "price_observed_at",
        "price_age_seconds",
        "buy_price_per_gram",
        "total_inr",
        "gold_value_inr",
        "gst_inr",
        "grams",
        "price_stale",
        "idempotency_key",
        "ledger_tx_id",
        "sip_id",
        "status",
        "error_code",
        "proposal_id",
        "conversation_id",
        "turn_id",
        "event_id",
        "latency_ms",
        "model_mode",
        "model_version",
        "prompt_version",
        "source_version",
        "source_ids",
        "token_usage",
        "security_event",
        "access_mode",
        "actor_user_id",
        "operation",
        "scheduled_date",
        "frequency",
        "start_date",
        "kind",
        "paused",
        "category",
        "resolution",
        "attempted",
        "committed",
        "replayed",
        "skipped",
        "blocked",
        "has_more",
        "document_id",
        "ticket_id",
        "rating",
        "version",
        "schema_version",
        "release_version",
        "reason_code",
    }
)


class EventLogger:
    def __init__(self, log_path: Path, *, echo_stdout: bool = True):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.echo_stdout = echo_stdout
        self._lock = threading.Lock()
        self._fh = open(  # noqa: SIM115 - lifetime matches the process logger
            self.log_path, "a", encoding="utf-8", buffering=1
        )

    def emit(
        self,
        event_type: str,
        *,
        request_id: str,
        user_id: str | None,
        level: str = "info",
        timestamp: datetime | str | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        if timestamp is None:
            stamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        elif isinstance(timestamp, datetime):
            stamp = (
                timestamp.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            )
        else:
            stamp = str(timestamp)
        record: dict[str, Any] = {
            "timestamp": stamp,
            "level": level,
            "request_id": request_id,
            "user_id": user_id,
            "event_type": event_type,
        }
        for key, value in fields.items():
            if key in ALLOWED_FIELDS and value is not None:
                record[key] = value
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"), default=str)
        with self._lock:
            if self.echo_stdout:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
            self._fh.write(line + "\n")
            self._fh.flush()
        return record

    def fsync(self) -> None:
        with self._lock:
            self._fh.flush()
            os.fsync(self._fh.fileno())

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()

"""Run the deterministic reviewer walkthrough against a running local API."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_URL = os.environ.get("VERIFY_BASE_URL", "http://127.0.0.1:8000")
DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
LOG_PATH = Path(os.environ.get("LOG_PATH", "logs/app.jsonl"))


def request(method: str, path: str, *, token: str | None = None, body=None, key=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Idempotency-Key"] = key
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE_URL + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"message": "non-JSON response"}
        return exc.code, payload


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    secret_dir = DATA_DIR / "secrets"
    buyer_token = (secret_dir / "buyer_a.token").read_text(encoding="utf-8").strip()
    user_id = "11111111-1111-4111-8111-111111111111"

    status, ready = request("GET", "/readyz")
    require(status == 200 and ready["status"] == "ready", "API readiness failed")

    status, turn = request(
        "POST", "/chat", token=buyer_token, body={"message": "How does digital gold work?"}
    )
    require(status == 200 and turn.get("reply"), "keyless conversational chat failed")

    status, quote = request(
        "POST",
        "/purchases/preview",
        token=buyer_token,
        body={"total_inr": "100.00"},
        key="verify-purchase-preview",
    )
    require(status == 201, "purchase quote failed")
    confirm_body = {"proposal_id": quote["proposal_id"]}
    status, receipt = request(
        "POST", "/purchases", token=buyer_token, body=confirm_body, key="verify-purchase-confirm"
    )
    require(status == 201 and receipt.get("ledger_tx_id"), "purchase confirmation failed")
    replay_status, replay = request(
        "POST", "/purchases", token=buyer_token, body=confirm_body, key="verify-purchase-confirm"
    )
    require(
        replay_status == 200
        and replay.get("idempotent_replay") is True
        and replay.get("ledger_tx_id") == receipt["ledger_tx_id"],
        "purchase replay did not return the original receipt",
    )

    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    status, sip_quote = request(
        "POST",
        "/sips/preview",
        token=buyer_token,
        body={"total_inr": "25.00", "frequency": "daily", "start_date": today.isoformat()},
        key="verify-sip-preview",
    )
    require(status == 201, "SIP preview failed")
    status, sip = request(
        "POST",
        "/sips",
        token=buyer_token,
        body={"proposal_id": sip_quote["proposal_id"]},
        key="verify-sip-confirm",
    )
    require(status == 201, "SIP confirmation failed")
    through = (today + timedelta(days=2)).isoformat()
    run = subprocess.run(
        [sys.executable, "-m", "scripts.demo", "run-due", "--as-of", through, "--limit", "10"],
        check=True,
        capture_output=True,
        text=True,
    )
    summary = json.loads(run.stdout.strip().splitlines()[-1])
    require(summary["committed"] == 3, "scheduler did not commit three SIP instalments")

    database = DATA_DIR / "app.sqlite3"
    conn = sqlite3.connect(database)
    try:
        old = (
            (datetime.now(ZoneInfo("UTC")) - timedelta(seconds=301))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        conn.execute("UPDATE settings SET value='true' WHERE name='simulated_price_outage'")
        conn.execute("UPDATE price_cache SET observed_at=? WHERE slot=1", (old,))
        conn.commit()
    finally:
        conn.close()
    status, outage = request(
        "POST",
        "/purchases/preview",
        token=buyer_token,
        body={"total_inr": "100.00"},
        key="verify-outage-preview",
    )
    require(
        status == 503 and outage.get("error", {}).get("code") == "price_unavailable",
        "purchase did not fail closed on an expired outage cache",
    )

    from scripts.trace_user import load_events

    events = load_events(LOG_PATH, user_id)
    require(bool(events), "user JSONL trace contains no events")
    trace = subprocess.run(
        [sys.executable, "-m", "scripts.trace_user", user_id, "--log-file", str(LOG_PATH)],
        check=True,
        capture_output=True,
        text=True,
    )
    print(trace.stdout, end="")
    print(
        json.dumps(
            {
                "status": "verified",
                "purchase_replay": True,
                "sip_instalments": summary["committed"],
                "outage_status": status,
                "trace_events": len(events),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"verification failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

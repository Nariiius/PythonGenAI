"""Run the deterministic reviewer walkthrough against a running local API."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_URL = os.environ.get("VERIFY_BASE_URL", "http://127.0.0.1:8000")
DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
LOG_PATH = Path(os.environ.get("LOG_PATH", "logs/app.jsonl"))


def request(
    method: str, path: str, *, token: str | None = None, body=None, key=None, demo_user=None
):
    headers = {"Accept": "application/json"}
    if demo_user:
        headers["X-Demo-User"] = demo_user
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
            if not raw:
                payload = None
            elif "application/json" in response.headers.get("Content-Type", ""):
                payload = json.loads(raw)
            else:
                payload = raw.decode("utf-8")
            return response.status, payload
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
    require(
        os.environ.get("APP_PROFILE") == "verify",
        "Run this flow with make verify in its disposable Compose project.",
    )
    secret_dir = DATA_DIR / "secrets"
    buyer_token = (secret_dir / "buyer_a.token").read_text(encoding="utf-8").strip()
    user_id = "11111111-1111-4111-8111-111111111111"
    run_id = uuid.uuid4().hex

    status, ready = request("GET", "/readyz")
    require(status == 200 and ready["status"] == "ready", "API readiness failed")

    status, me = request("GET", "/me", demo_user="buyer_a")
    require(status == 200 and me["user_id"] == user_id, "open demo access as buyer_a failed")
    status, _ = request("GET", "/me", demo_user="operator")
    require(status == 401, "open demo access must not accept the operator")

    status, turn = request(
        "POST", "/chat", token=buyer_token, body={"message": "How does digital gold work?"}
    )
    require(status == 200 and turn.get("reply"), "keyless conversational chat failed")

    document_text = f"Private synthetic verification content {run_id}."
    status, document = request(
        "POST",
        "/documents",
        token=buyer_token,
        body={"title": "Smoke verification", "text": document_text, "synthetic": True},
        key=f"verify-document-{run_id}",
    )
    require(status == 201, "encrypted S3 document upload failed")
    status, downloaded = request("GET", f"/documents/{document['document_id']}", token=buyer_token)
    require(status == 200 and downloaded == document_text, "encrypted S3 document download failed")
    status, _ = request("DELETE", f"/documents/{document['document_id']}", token=buyer_token)
    require(status == 200, "private document deletion failed")

    status, quote = request(
        "POST",
        "/purchases/preview",
        token=buyer_token,
        body={"total_inr": "100.00"},
        key=f"verify-purchase-preview-{run_id}",
    )
    require(status == 201, "purchase quote failed")
    confirm_body = {"proposal_id": quote["proposal_id"]}
    status, receipt = request(
        "POST",
        "/purchases",
        token=buyer_token,
        body=confirm_body,
        key=f"verify-purchase-confirm-{run_id}",
    )
    require(status == 201 and receipt.get("ledger_tx_id"), "purchase confirmation failed")
    replay_status, replay = request(
        "POST",
        "/purchases",
        token=buyer_token,
        body=confirm_body,
        key=f"verify-purchase-confirm-{run_id}",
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
        key=f"verify-sip-preview-{run_id}",
    )
    require(status == 201, "SIP preview failed")
    status, sip = request(
        "POST",
        "/sips",
        token=buyer_token,
        body={"proposal_id": sip_quote["proposal_id"]},
        key=f"verify-sip-confirm-{run_id}",
    )
    require(status == 201, "SIP confirmation failed")
    dates = [(today + timedelta(days=offset)).isoformat() for offset in range(3)]
    through = dates[-1]
    scheduler = [
        sys.executable,
        "-m",
        "scripts.demo",
        "run-due",
        "--as-of",
        through,
        "--limit",
        "10",
    ]
    run = subprocess.run(scheduler, check=True, capture_output=True, text=True)
    summary = json.loads(run.stdout.strip().splitlines()[-1])
    instalment_path = f"/sips/{sip['sip_id']}/instalments"
    status, instalments = request("GET", instalment_path, token=buyer_token)
    own_receipts = instalments["items"]
    require(status == 200, "could not load the test SIP's instalments")
    require(
        sorted(item["scheduled_date"] for item in own_receipts) == dates
        and all(item["sip_id"] == sip["sip_id"] for item in own_receipts),
        "scheduler did not commit the test SIP's three scheduled dates",
    )
    require(
        set(summary["receipt_ids"]) == {item["ledger_tx_id"] for item in own_receipts},
        "scheduler output and owned receipts disagree",
    )
    subprocess.run(scheduler, check=True, capture_output=True, text=True)
    require(
        request("GET", instalment_path, token=buyer_token) == (200, instalments),
        "repeating the scheduler changed the test SIP's receipts",
    )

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
        key=f"verify-outage-preview-{run_id}",
    )
    require(
        status == 503 and outage.get("error", {}).get("code") == "price_unavailable",
        "purchase did not fail closed on an expired outage cache",
    )
    subprocess.run(
        [sys.executable, "-m", "scripts.demo", "drain-audit"],
        check=True,
        capture_output=True,
        text=True,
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
                "encrypted_document_roundtrip": True,
                "sip_instalments": len(own_receipts),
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

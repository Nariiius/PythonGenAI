"""Internal demo commands for scheduled financial work."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from app.config import Settings
from app.domain.sips import run_due
from app.infra.audit import drain_outbox
from app.infra.maintenance import sweep_expired
from app.services import build_services


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.demo")
    commands = parser.add_subparsers(dest="command", required=True)
    due = commands.add_parser("run-due", help="execute due SIP instalments")
    due.add_argument("--as-of", type=date.fromisoformat)
    due.add_argument("--limit", type=int, default=50)
    gc = commands.add_parser("gc", help="sweep expired private state and document objects")
    gc.add_argument("--limit", type=int, default=100)
    gc.add_argument("--stale-upload-seconds", type=int, default=300)
    drain = commands.add_parser("drain-audit", help="export pending audit outbox rows")
    drain.add_argument("--limit", type=int, default=100)
    args = parser.parse_args(argv)

    services = build_services(Settings())
    try:
        if args.command == "run-due":
            summary = run_due(services, through_date=args.as_of, limit=args.limit)
            print(json.dumps(summary.as_dict(), sort_keys=True))
            return 2 if summary.blocked else 0
        if args.command == "gc":
            summary = sweep_expired(
                services, limit=args.limit, stale_upload_seconds=args.stale_upload_seconds
            )
            print(json.dumps(summary, sort_keys=True))
            return 2 if summary["has_more"] else 0
        drained = drain_outbox(services, limit=args.limit)
        print(json.dumps({"drained": drained}, sort_keys=True))
        return 0
    finally:
        services.logger.close()


if __name__ == "__main__":
    sys.exit(main())

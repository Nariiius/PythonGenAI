"""Internal demo commands for scheduled financial work."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from app.config import Settings
from app.domain.sips import run_due
from app.services import build_services


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.demo")
    commands = parser.add_subparsers(dest="command", required=True)
    due = commands.add_parser("run-due", help="execute due SIP instalments")
    due.add_argument("--as-of", type=date.fromisoformat)
    due.add_argument("--limit", type=int, default=50)
    args = parser.parse_args(argv)

    services = build_services(Settings())
    try:
        summary = run_due(services, through_date=args.as_of, limit=args.limit)
        print(json.dumps(summary.as_dict(), sort_keys=True))
        return 2 if summary.blocked else 0
    finally:
        services.logger.close()


if __name__ == "__main__":
    sys.exit(main())

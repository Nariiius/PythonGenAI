"""Internal demo commands for scheduled financial work."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from app.config import Settings
from app.domain.sips import run_due
from app.infra.audit import drain_outbox
from app.infra.backup import create_backup
from app.infra.maintenance import sweep_expired
from app.infra.objects import S3ObjectStore
from app.infra.restore import restore_backup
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
    backup = commands.add_parser("backup", help="create a verified offline archive")
    backup.add_argument("--output", required=True, type=Path)
    restore = commands.add_parser("restore", help="restore an archive into an isolated target")
    restore.add_argument("--input", required=True, type=Path)
    restore.add_argument("--target-data", required=True, type=Path)
    restore.add_argument("--secrets-dir", required=True, type=Path)
    restore.add_argument("--object-store", choices=("local", "s3"), default="local")
    restore.add_argument("--target-bucket")
    args = parser.parse_args(argv)

    if args.command == "restore":
        settings = Settings()
        key_path = args.secrets_dir / "document-key-v1.bin"
        document_key = key_path.read_bytes()
        target_objects = None
        if args.object_store == "s3":
            if not args.target_bucket:
                parser.error("--target-bucket is required with --object-store s3")
            target_objects = S3ObjectStore(
                endpoint_url=settings.s3_endpoint,
                bucket=args.target_bucket,
                access_key=settings.s3_access_key,
                secret_key=settings.s3_secret_key,
                region=settings.s3_region,
            )
        result = restore_backup(
            args.input,
            target_data=args.target_data,
            document_key=document_key,
            target_objects=target_objects,
        )
        print(
            json.dumps(
                {"database": result["database"], "objects_restored": result["objects_restored"]},
                sort_keys=True,
            )
        )
        return 0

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
        if args.command == "backup":
            manifest = create_backup(services, args.output)
            print(
                json.dumps(
                    {
                        "archive": str(args.output),
                        "schema_version": manifest["schema_version"],
                        "documents": manifest["counts"]["documents"],
                        "encrypted_objects": manifest["counts"]["encrypted_objects"],
                    },
                    sort_keys=True,
                )
            )
            return 0
        drained = drain_outbox(services, limit=args.limit)
        print(json.dumps({"drained": drained}, sort_keys=True))
        return 0
    finally:
        services.logger.close()


if __name__ == "__main__":
    sys.exit(main())

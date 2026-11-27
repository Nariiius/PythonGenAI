"""Enforce the staged commit limits from AGENTS.md."""

from __future__ import annotations

import subprocess
import sys

MAX_LINES = 300
MAX_PATHS = 4


def check(numstat: bytes) -> tuple[int, int]:
    files = lines = 0
    for record in numstat.split(b"\0"):
        if not record:
            continue
        added, removed, _path = record.split(b"\t", maxsplit=2)
        if not added.isdigit() or not removed.isdigit():
            raise ValueError("A binary change cannot be counted against the staged line limit.")
        files += 1
        lines += int(added) + int(removed)
    if lines > MAX_LINES or files > MAX_PATHS:
        raise ValueError(
            f"Staged commit changes {lines} lines across {files} paths. "
            f"Split it to stay within {MAX_LINES} lines and {MAX_PATHS} paths."
        )
    return lines, files


def main() -> int:
    result = subprocess.run(
        ["git", "diff", "--cached", "--numstat", "-z", "--no-renames", "--no-ext-diff"],
        check=True,
        capture_output=True,
    )
    try:
        check(result.stdout)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Fake restic binary for the restore drill.

The drill must reject every subcommand except snapshots, ls, and restore
before it starts this file. This fixture only records the argv it was given
and prints a small JSON manifest. It does not read a repository.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time


def content_checksum(revision: str, tables: dict[str, int]) -> str:
    lines = [revision]
    for name in sorted(tables):
        lines.append(f"{name}={int(tables[name])}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def main(argv: list[str]) -> int:
    log_path = os.environ.get("FAKE_RESTIC_LOG", "")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(" ".join(argv) + "\n")
    mode = os.environ.get("FAKE_RESTIC_MODE", "ok")
    if mode == "timeout":
        time.sleep(30)
    if mode == "broken":
        sys.stderr.write("broken backup\n")
        return 1
    if not argv:
        return 2
    subcommand = argv[0]
    if subcommand == "snapshots":
        snapshot_id = os.environ.get(
            "FAKE_RESTIC_SNAPSHOT",
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        )
        json.dump([{"id": snapshot_id, "time": "2026-12-01T12:00:00Z"}], sys.stdout)
        sys.stdout.write("\n")
        return 0
    if subcommand == "ls":
        revision = os.environ.get("FAKE_RESTIC_REVISION", "")
        tables = json.loads(os.environ.get("FAKE_RESTIC_TABLES", "{}"))
        payload = {
            "revision": revision,
            "tables": tables,
            "checksum": content_checksum(revision, tables),
        }
        json.dump(payload, sys.stdout)
        sys.stdout.write("\n")
        return 0
    if subcommand == "restore":
        json.dump({"restored": True}, sys.stdout)
        sys.stdout.write("\n")
        return 0
    sys.stderr.write("subcommand rejected by fixture\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

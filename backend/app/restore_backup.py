"""Restore a backup into a SEPARATE, EMPTY database and check it (1.46.0).

    python -m app.restore_backup FILE.gbbak --target postgresql+psycopg://user:pw@host:5432/recovery_db

The passphrase is asked for on the keyboard (never on the command line, so it
is not kept in the shell history). The live database (DATABASE_URL) is
refused. The target must have no tables. Afterwards it prints the checks: row
counts against the backup's manifest, journals balancing, owners present,
staff numbers unique, payments belonging to orders, stock moves belonging to
items. Only when they pass is the recovered database a candidate to switch
the server to (documentation/DISASTER-RECOVERY.md, "Switching over").

Also:
    python -m app.restore_backup FILE.gbbak --check-only     decrypt and check, load nothing
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path)
    parser.add_argument("--target", help="address of the separate, empty database to restore into")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--allow-other-schema", action="store_true",
                        help="restore a backup from a different release (check the result carefully)")
    args = parser.parse_args(argv)
    from app.core.config import settings
    from app.migrate import HEAD
    from app.services import backup as B
    if not args.file.is_file():
        print("No such file.", file=sys.stderr)
        return 2
    passphrase = getpass.getpass("Backup passphrase: ")
    try:
        if args.check_only or not args.target:
            report = B.verify(args.file, passphrase)
            m = report["manifest"]
            print(json.dumps({"ok": report["ok"], "problems": report["problems"], "tables": report["tables"],
                              "rows": report["rows"], "created_at": m["created_at"], "app_version": m["app_version"],
                              "schema_head": m["schema_head"]}, indent=1))
            return 0 if report["ok"] else 1
        report = B.restore(args.file, passphrase, args.target, settings.DATABASE_URL, HEAD, args.allow_other_schema)
    except B.BackupError as exc:
        print(f"Stopped: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=1, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

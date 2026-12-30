#!/usr/bin/env python3
"""Restore a backup file into a target database (fresh or existing).

Usage: restore_db.py <backup.db> [target_db]
Default target: DB_PATH env or data/payapp.db. Any existing target is
moved aside to <target>.pre-restore first, so a restore is never a
one-way door. Runs integrity_check on the result before exiting.
"""
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def restore(backup_path: str, target: str | None = None) -> Path:
    src = Path(backup_path)
    if not src.exists():
        raise SystemExit(f"backup file not found: {src}")
    target = Path(target or os.environ.get("DB_PATH", str(ROOT / "data" / "payapp.db")))
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.move(str(target), str(target) + ".pre-restore")
    with sqlite3.connect(src) as s, sqlite3.connect(target) as d:
        s.backup(d)
    with sqlite3.connect(target) as check:
        ok = check.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        raise SystemExit(f"restored database failed integrity check: {ok}")
    return target


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    print(restore(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))

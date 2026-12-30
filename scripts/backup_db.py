#!/usr/bin/env python3
"""Back up the SQLite database using the online backup API (safe while running).

Usage: backup_db.py [source_db] [dest_dir]
Defaults: source = DB_PATH env or data/payapp.db, dest = data/backups/.
Writes payapp-YYYYmmdd-HHMMSS.db and prints the backup path.
"""
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def backup(source: str | None = None, dest_dir: str | None = None) -> Path:
    source = source or os.environ.get("DB_PATH", str(ROOT / "data" / "payapp.db"))
    src = Path(source)
    if not src.exists():
        raise SystemExit(f"source database not found: {src}")
    dest = Path(dest_dir or os.environ.get("BACKUP_DIR", str(ROOT / "data" / "backups")))
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / f"payapp-{time.strftime('%Y%m%d-%H%M%S')}.db"
    with sqlite3.connect(src) as s, sqlite3.connect(out) as d:
        s.backup(d)
    # Verify the copy is readable and consistent before declaring success.
    with sqlite3.connect(out) as check:
        ok = check.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        out.unlink(missing_ok=True)
        raise SystemExit(f"backup failed integrity check: {ok}")
    return out


if __name__ == "__main__":
    path = backup(sys.argv[1] if len(sys.argv) > 1 else None,
                  sys.argv[2] if len(sys.argv) > 2 else None)
    print(path)

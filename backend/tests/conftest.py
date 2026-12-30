"""Shared pytest setup: one deterministic DB per run.

Every test module used to ``setdefault`` its own DB_PATH, but config is
imported once per process, so whichever module loaded first won and the
others silently shared a file. Leftover state from an interrupted run then
bled into later suites. This conftest loads before any test module: it pins
one DB path and deletes any stale file so every run starts clean.
"""
import os
from pathlib import Path

TEST_DB = "/tmp/opencode/payapp-suite.db"
os.environ["DB_PATH"] = TEST_DB
os.environ.setdefault("SECRET_KEY", "test-secret")
Path(TEST_DB).unlink(missing_ok=True)

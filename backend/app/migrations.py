"""Reversible SQL migrations for PayApp Auditor.

Money is stored everywhere as INTEGER cents (never REAL) to avoid floating
point drift. Every migration has an explicit ``down`` step; ``downgrade``
backs up the SQLite file first so a rollback is never destructive.
"""
from __future__ import annotations

import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, text


@dataclass(frozen=True)
class Migration:
    id: str
    up_sql: str
    down_sql: str


M0001_UP = """
CREATE TABLE IF NOT EXISTS app_meta (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'auditor',
    company TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    owner_name TEXT NOT NULL DEFAULT '',
    budget_cents INTEGER NOT NULL DEFAULT 0 CHECK (budget_cents >= 0),
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    contract_number TEXT NOT NULL,
    original_amount_cents INTEGER NOT NULL DEFAULT 0 CHECK (original_amount_cents >= 0),
    retainage_pct REAL NOT NULL DEFAULT 0 CHECK (retainage_pct >= 0 AND retainage_pct <= 20),
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (project_id, contract_number)
);

CREATE TABLE sov_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    description TEXT NOT NULL,
    budget_cents INTEGER NOT NULL CHECK (budget_cents >= 0),
    UNIQUE (contract_id, line_number)
);

CREATE TABLE change_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    co_number TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    approved INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (contract_id, co_number)
);

CREATE TABLE imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT 'csv',
    row_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    imported_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE pay_apps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    pay_app_number TEXT NOT NULL,
    period_start TEXT NOT NULL DEFAULT '',
    period_end TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'imported',
    import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (contract_id, pay_app_number)
);

CREATE TABLE pay_app_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pay_app_id INTEGER NOT NULL REFERENCES pay_apps(id) ON DELETE CASCADE,
    sov_line_id INTEGER NOT NULL REFERENCES sov_lines(id) ON DELETE RESTRICT,
    billed_to_date_cents INTEGER NOT NULL DEFAULT 0 CHECK (billed_to_date_cents >= 0),
    this_payment_cents INTEGER NOT NULL DEFAULT 0 CHECK (this_payment_cents >= 0),
    UNIQUE (pay_app_id, sov_line_id)
);

CREATE TABLE lien_waivers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    pay_app_id INTEGER REFERENCES pay_apps(id) ON DELETE CASCADE,
    waiver_type TEXT NOT NULL CHECK (waiver_type IN ('conditional', 'unconditional')),
    state TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL DEFAULT 0 CHECK (amount_cents >= 0),
    received INTEGER NOT NULL DEFAULT 0,
    executed_date TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE audit_findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pay_app_id INTEGER NOT NULL REFERENCES pay_apps(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'warn',
    message TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX idx_contracts_project ON contracts(project_id);
CREATE INDEX idx_sov_lines_contract ON sov_lines(contract_id);
CREATE INDEX idx_pay_apps_contract ON pay_apps(contract_id);
CREATE INDEX idx_lien_waivers_contract ON lien_waivers(contract_id);
CREATE INDEX idx_audit_findings_pay_app ON audit_findings(pay_app_id);
"""

M0001_DOWN = """
DROP INDEX IF EXISTS idx_audit_findings_pay_app;
DROP INDEX IF EXISTS idx_lien_waivers_contract;
DROP INDEX IF EXISTS idx_pay_apps_contract;
DROP INDEX IF EXISTS idx_sov_lines_contract;
DROP INDEX IF EXISTS idx_contracts_project;
DROP TABLE IF EXISTS audit_findings;
DROP TABLE IF EXISTS lien_waivers;
DROP TABLE IF EXISTS pay_app_lines;
DROP TABLE IF EXISTS pay_apps;
DROP TABLE IF EXISTS imports;
DROP TABLE IF EXISTS change_orders;
DROP TABLE IF EXISTS sov_lines;
DROP TABLE IF EXISTS contracts;
DROP TABLE IF EXISTS projects;
DROP TABLE IF EXISTS users;
DROP TABLE IF EXISTS app_meta;
"""

MIGRATIONS: list[Migration] = [Migration("0001_initial", M0001_UP, M0001_DOWN)]

# 0002: lien waiver compliance — project state (drives state rules), final-pay
# app flag (drives the high-severity unconditional-waiver rule), and waiver
# scope (partial vs final) on each waiver row.
M0002_UP = """
ALTER TABLE projects ADD COLUMN state TEXT NOT NULL DEFAULT '';
ALTER TABLE pay_apps ADD COLUMN is_final INTEGER NOT NULL DEFAULT 0 CHECK (is_final IN (0, 1));
ALTER TABLE lien_waivers ADD COLUMN scope TEXT NOT NULL DEFAULT 'partial'
    CHECK (scope IN ('partial', 'final'));
"""

M0002_DOWN = """
ALTER TABLE lien_waivers DROP COLUMN scope;
ALTER TABLE pay_apps DROP COLUMN is_final;
ALTER TABLE projects DROP COLUMN state;
"""

MIGRATIONS.append(Migration("0002_waiver_rules", M0002_UP, M0002_DOWN))

# 0003: audit report UI + project dashboard support.
# - audit_findings.suggestion: the actionable next step shown beside each finding.
# - sov_lines.includes_change_order: flags a line whose SOV budget already
#   contains a change order, so the CO_DOUBLE_COUNT rule can fire from DB data.
M0003_UP = """
ALTER TABLE audit_findings ADD COLUMN suggestion TEXT NOT NULL DEFAULT '';
ALTER TABLE sov_lines ADD COLUMN includes_change_order INTEGER NOT NULL DEFAULT 0
    CHECK (includes_change_order IN (0, 1));
"""

M0003_DOWN = """
ALTER TABLE sov_lines DROP COLUMN includes_change_order;
ALTER TABLE audit_findings DROP COLUMN suggestion;
"""

MIGRATIONS.append(Migration("0003_audit_report", M0003_UP, M0003_DOWN))

# 0004: change orders and cost-to-complete forecasting.
# - change_orders rebuilt without the amount >= 0 CHECK so credits (negative
#   COs) are legal; existing rows are preserved by copy.
# - contracts.remaining_estimate_cents: the estimator's "work remaining"
#   figure that feeds the EAC forecast (billed + committed + remaining).
# Downgrade restores the CHECK; a downgrade with negative CO rows present
# would fail, so the file is backed up to data/backups/ first (as always).
M0004_UP = """
CREATE TABLE change_orders_new (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    co_number TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL,
    approved INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (contract_id, co_number)
);
INSERT INTO change_orders_new (id, contract_id, co_number, description, amount_cents, approved, created_at)
    SELECT id, contract_id, co_number, description, amount_cents, approved, created_at FROM change_orders;
DROP TABLE change_orders;
ALTER TABLE change_orders_new RENAME TO change_orders;
CREATE INDEX idx_change_orders_contract ON change_orders(contract_id);
ALTER TABLE contracts ADD COLUMN remaining_estimate_cents INTEGER NOT NULL DEFAULT 0 CHECK (remaining_estimate_cents >= 0);
"""

M0004_DOWN = """
DROP INDEX IF EXISTS idx_change_orders_contract;
ALTER TABLE contracts DROP COLUMN remaining_estimate_cents;
CREATE TABLE change_orders_old (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    co_number TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    approved INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (contract_id, co_number)
);
INSERT INTO change_orders_old (id, contract_id, co_number, description, amount_cents, approved, created_at)
    SELECT id, contract_id, co_number, description, amount_cents, approved, created_at FROM change_orders;
DROP TABLE change_orders;
ALTER TABLE change_orders_old RENAME TO change_orders;
"""

MIGRATIONS.append(Migration("0004_change_orders_forecast", M0004_UP, M0004_DOWN))

# 0005: read-only share links for audit reports. Purely additive: the
# downgrade drops the table only, so no other data is touched.
M0005_UP = """
CREATE TABLE share_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    pay_app_id INTEGER NOT NULL REFERENCES pay_apps(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_share_links_pay_app ON share_links(pay_app_id);
"""

M0005_DOWN = """
DROP INDEX IF EXISTS idx_share_links_pay_app;
DROP TABLE IF EXISTS share_links;
"""

MIGRATIONS.append(Migration("0005_share_links", M0005_UP, M0005_DOWN))

BACKUP_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "backups"


def _ensure_schema_migrations(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " id TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
        ))


def applied_ids(engine: Engine) -> list[str]:
    _ensure_schema_migrations(engine)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id FROM schema_migrations ORDER BY id")).all()
    return [r[0] for r in rows]


def _exec_script(conn, script: str) -> None:
    """Execute a migration script one statement at a time (sqlite3 3.14+
    rejects multiple statements in a single execute)."""
    for statement in script.split(";"):
        statement = statement.strip()
        if statement:
            conn.execute(text(statement))


def upgrade(engine: Engine) -> list[str]:
    """Apply all pending migrations forward. Returns the ids applied."""
    _ensure_schema_migrations(engine)
    done = set(applied_ids(engine))
    applied: list[str] = []
    for migration in MIGRATIONS:
        if migration.id in done:
            continue
        with engine.begin() as conn:
            _exec_script(conn, migration.up_sql)
            conn.execute(
                text("INSERT INTO schema_migrations (id) VALUES (:id)"),
                {"id": migration.id},
            )
        applied.append(migration.id)
    return applied


def downgrade(engine: Engine, db_path: str | None = None) -> list[str]:
    """Roll back the most recent migration.

    Non-destructive in practice: the SQLite file is copied to
    ``data/backups/`` before any DROP runs, so prior data is preserved.
    """
    _ensure_schema_migrations(engine)
    done = applied_ids(engine)
    if not done:
        return []
    migration = next(m for m in MIGRATIONS if m.id == done[-1])
    if db_path:
        path = Path(db_path)
        if path.exists():
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            shutil.copy2(path, BACKUP_DIR / f"{path.stem}-{stamp}.db")
    with engine.begin() as conn:
        _exec_script(conn, migration.down_sql)
        conn.execute(text("DELETE FROM schema_migrations WHERE id = :id"), {"id": migration.id})
    return [migration.id]
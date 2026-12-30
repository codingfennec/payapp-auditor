"""Migration + seed tests: FK integrity, cents accuracy, reversible down."""
import os
import sys
from pathlib import Path

os.environ.setdefault("DB_PATH", "/tmp/opencode/payapp-test.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app import migrations  # noqa: E402
from app.models import Contract, Project, User  # noqa: E402
from app.seed import seed  # noqa: E402

EXPECTED_TABLES = {
    "users", "projects", "contracts", "sov_lines", "change_orders",
    "pay_apps", "pay_app_lines", "lien_waivers", "audit_findings", "imports",
    "share_links", "schema_migrations",
}


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(migrations, "BACKUP_DIR", tmp_path / "backups")
    db_path = tmp_path / "test.db"
    eng = create_engine(f"sqlite:///{db_path}")
    # mirror db.py's FK pragma so tests exercise real constraint enforcement
    from sqlalchemy import event

    @event.listens_for(eng, "connect")
    def _fk(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    eng.db_path = str(db_path)
    return eng


def test_upgrade_creates_all_tables(engine):
    applied = migrations.upgrade(engine)
    assert applied == ["0001_initial", "0002_waiver_rules", "0003_audit_report",
                       "0004_change_orders_forecast", "0005_share_links"]
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())


def test_upgrade_is_idempotent(engine):
    migrations.upgrade(engine)
    assert migrations.upgrade(engine) == []
    assert migrations.applied_ids(engine) == [
        "0001_initial", "0002_waiver_rules", "0003_audit_report",
        "0004_change_orders_forecast", "0005_share_links"]


def test_migration_0004_allows_negative_co_and_preserves_rows(engine):
    migrations.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, email, password_hash) "
                          "VALUES ('x', 'x@x.dev', 'h')"))
        user_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        conn.execute(text("INSERT INTO projects (name) VALUES ('p')"))
        project_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        conn.execute(text(
            "INSERT INTO contracts (project_id, user_id, contract_number, "
            "original_amount_cents) VALUES (:p, :u, 'SUB-1', 100)"),
            {"p": project_id, "u": user_id})
        contract_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        conn.execute(text("INSERT INTO change_orders (contract_id, co_number, "
                          "amount_cents, approved) VALUES (:c, 'CO-1', 50, 1)"),
                     {"c": contract_id})
    # rebuild happened: existing row preserved, negative amounts now legal
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO change_orders (contract_id, co_number, "
                          "amount_cents, approved) VALUES (:c, 'CO-2', -20, 1)"),
                     {"c": contract_id})
        rows = conn.execute(text("SELECT co_number, amount_cents FROM change_orders "
                                 "ORDER BY co_number")).all()
    assert rows == [("CO-1", 50), ("CO-2", -20)]
    # reversible: down restores the CHECK (negative rows must be gone first)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM change_orders WHERE amount_cents < 0"))
    assert migrations.downgrade(engine, db_path=engine.db_path) == ["0005_share_links"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0004_change_orders_forecast"]
    with engine.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(contracts)"))}
        rows = conn.execute(text("SELECT co_number FROM change_orders")).all()
    assert "remaining_estimate_cents" not in cols
    assert rows == [("CO-1",)]  # original row survived


def test_migration_0002_is_reversible_and_preserves_data(engine):
    migrations.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, email, password_hash) "
                          "VALUES ('x', 'x@x.dev', 'h')"))
        conn.execute(text("INSERT INTO projects (name, state) VALUES ('p', 'TX')"))
    # roll back 0005, 0004, 0003 then 0002: projects/state column disappears, data preserved
    assert migrations.downgrade(engine, db_path=engine.db_path) == ["0005_share_links"]
    assert migrations.downgrade(engine, db_path=engine.db_path) == ["0004_change_orders_forecast"]
    assert migrations.downgrade(engine, db_path=engine.db_path) == ["0003_audit_report"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0002_waiver_rules"]
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(projects)"))}
    assert "state" not in cols
    # re-upgrade restores the column
    migrations.upgrade(engine)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT state FROM projects WHERE name = 'p'")).all()
    assert row == [("",)]  # dropped-column data resets to default; row itself preserved


def test_migration_0003_is_reversible_and_preserves_data(engine):
    migrations.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, email, password_hash) "
                          "VALUES ('x', 'x@x.dev', 'h')"))
        user_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        conn.execute(text("INSERT INTO projects (name) VALUES ('p')"))
        project_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        conn.execute(text(
            "INSERT INTO contracts (project_id, user_id, contract_number, "
            "original_amount_cents) VALUES (:p, :u, 'SUB-1', 100)"),
            {"p": project_id, "u": user_id})
        contract_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
        conn.execute(text("INSERT INTO sov_lines (contract_id, line_number, "
                          "description, budget_cents) VALUES (:c, 1, 'l', 100)"),
                     {"c": contract_id})
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0005_share_links"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0004_change_orders_forecast"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0003_audit_report"]
    with engine.connect() as conn:
        sov_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(sov_lines)"))}
        finding_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(audit_findings)"))}
    assert "includes_change_order" not in sov_cols
    assert "suggestion" not in finding_cols
    # the row survived the rollback
    with engine.connect() as conn:
        assert conn.execute(text("SELECT description FROM sov_lines")).all() == [("l",)]
    migrations.upgrade(engine)
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT includes_change_order FROM sov_lines")).all()
    assert row == [(0,)]  # new column defaults, existing row preserved


def test_downgrade_backs_up_then_drops(engine):
    migrations.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, email, password_hash) "
                          "VALUES ('x', 'x@x.dev', 'h')"))
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0005_share_links"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0004_change_orders_forecast"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0003_audit_report"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0002_waiver_rules"]
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0001_initial"]
    assert set(inspect(engine).get_table_names()) == {"schema_migrations"}
    backups = list(migrations.BACKUP_DIR.iterdir())
    assert backups, "downgrade must back up the DB file first"
    # backup contains the pre-downgrade row
    backup_engine = create_engine(f"sqlite:///{backups[0]}")
    with backup_engine.connect() as conn:
        rows = conn.execute(text("SELECT email FROM users")).all()
    assert rows == [("x@x.dev",)]


def test_downgrade_twice_is_safe(engine):
    migrations.upgrade(engine)
    assert migrations.downgrade(engine) == ["0005_share_links"]
    assert migrations.downgrade(engine) == ["0004_change_orders_forecast"]
    assert migrations.downgrade(engine) == ["0003_audit_report"]
    assert migrations.downgrade(engine) == ["0002_waiver_rules"]
    assert migrations.downgrade(engine) == ["0001_initial"]
    assert migrations.downgrade(engine) == []


def test_foreign_keys_enforced(engine):
    migrations.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, email, password_hash) "
                          "VALUES ('s', 's@x.dev', 'h')"))
        user_id = conn.execute(text("SELECT last_insert_rowid()")).scalar()
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO contracts (project_id, user_id, contract_number, "
                "original_amount_cents) VALUES (999, :u, 'SUB-1', 0)"
            ), {"u": user_id})


def test_orm_relationships_and_fk_roundtrip(engine):
    from sqlalchemy.orm import Session
    from app.db import Base  # noqa: F401  (Base imported by models)

    migrations.upgrade(engine)
    with Session(engine) as session:
        user = User(name="u", email="u@x.dev", password_hash="h", role="auditor")
        project = Project(name="p", budget_cents=100_00)
        session.add_all([user, project])
        session.flush()
        session.add(Contract(project=project, user=user, contract_number="SUB-1",
                             original_amount_cents=50_00, retainage_pct=10.0))
        session.commit()
    with engine.connect() as conn:
        row = conn.execute(text("SELECT c.original_amount_cents FROM contracts c "
                                "JOIN projects p ON p.id = c.project_id")).all()
    assert row == [(50_00,)]


def test_seed_produces_coherent_dataset(engine):
    migrations.upgrade(engine)
    counts = seed(engine)
    assert counts["contracts"] == 3
    assert counts["sov_lines"] == 9

    with engine.connect() as conn:
        # every contract's SOV lines sum exactly to its original amount (cents)
        rows = conn.execute(text(
            "SELECT c.id, c.original_amount_cents, COALESCE(SUM(s.budget_cents), 0) "
            "FROM contracts c LEFT JOIN sov_lines s ON s.contract_id = c.id "
            "GROUP BY c.id"
        )).all()
        assert rows and all(orig == sov_total for _, orig, sov_total in rows)

        # pay app line amounts are exact ints, never floats
        types = conn.execute(text(
            "SELECT typeof(this_payment_cents), typeof(billed_to_date_cents), "
            "typeof(budget_cents) FROM pay_app_lines JOIN sov_lines "
            "ON sov_lines.id = pay_app_lines.sov_line_id LIMIT 1"
        )).all()
        assert types == [("integer", "integer", "integer")]

        # every pay app has a received conditional waiver; the two non-final
        # contracts also have unconditional (SUB-300's final draw intentionally
        # lacks one so the tracker demo flags it). PA-002 adds a conditional.
        waivers = conn.execute(text(
            "SELECT waiver_type FROM lien_waivers WHERE received = 1 "
            "GROUP BY pay_app_id, waiver_type"
        )).all()
        assert len(waivers) == 6

        # each of the 3 subs is a distinct user with an argon2 (never plaintext) hash
        subs = conn.execute(text("SELECT password_hash FROM users WHERE role = 'subcontractor'")).all()
        assert len(subs) == 3
        assert all(h[0].startswith("$argon2") for h in subs)

        # Demo audit findings: the change order baked into SUB-100's line-2
        # budget flags every draw on that contract (PA-001: 1 finding);
        # PA-002 adds two over-billed lines for 3 findings total, each with a
        # suggested correction. SUB-200/SUB-300 draws stay clean.
        findings = conn.execute(text(
            "SELECT pa.pay_app_number, c.contract_number, f.severity, f.suggestion "
            "FROM audit_findings f JOIN pay_apps pa ON pa.id = f.pay_app_id "
            "JOIN contracts c ON c.id = pa.contract_id"
        )).all()
        assert len(findings) == 4
        assert all(f[2] == "error" and f[3] for f in findings)
        pa002 = [f for f in findings if f[0] == "PA-002"]
        assert len(pa002) == 3
        sub100_pa001 = [f for f in findings
                        if f[0] == "PA-001" and f[1] == "SUB-100"]
        assert len(sub100_pa001) == 1


def test_seed_is_idempotent(engine):
    migrations.upgrade(engine)
    first = seed(engine)
    second = seed(engine)
    assert first == second
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM contracts")).scalar() == 3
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
    "schema_migrations",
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
    assert applied == ["0001_initial", "0002_waiver_rules"]
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())


def test_upgrade_is_idempotent(engine):
    migrations.upgrade(engine)
    assert migrations.upgrade(engine) == []
    assert migrations.applied_ids(engine) == ["0001_initial", "0002_waiver_rules"]


def test_migration_0002_is_reversible_and_preserves_data(engine):
    migrations.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, email, password_hash) "
                          "VALUES ('x', 'x@x.dev', 'h')"))
        conn.execute(text("INSERT INTO projects (name, state) VALUES ('p', 'TX')"))
    # roll back only 0002: projects/state column disappears, data preserved via backup
    reverted = migrations.downgrade(engine, db_path=engine.db_path)
    assert reverted == ["0002_waiver_rules"]
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(projects)"))}
    assert "state" not in cols
    # re-upgrade restores the column
    migrations.upgrade(engine)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT state FROM projects WHERE name = 'p'")).all()
    assert row == [("",)]  # new column defaults, existing row preserved


def test_downgrade_backs_up_then_drops(engine):
    migrations.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, email, password_hash) "
                          "VALUES ('x', 'x@x.dev', 'h')"))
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
        # lacks one so the tracker demo flags it)
        waivers = conn.execute(text(
            "SELECT waiver_type FROM lien_waivers WHERE received = 1 "
            "GROUP BY pay_app_id, waiver_type"
        )).all()
        assert len(waivers) == 5

        # each of the 3 subs is a distinct user with an argon2 (never plaintext) hash
        subs = conn.execute(text("SELECT password_hash FROM users WHERE role = 'subcontractor'")).all()
        assert len(subs) == 3
        assert all(h[0].startswith("$argon2") for h in subs)


def test_seed_is_idempotent(engine):
    migrations.upgrade(engine)
    first = seed(engine)
    second = seed(engine)
    assert first == second
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM contracts")).scalar() == 3
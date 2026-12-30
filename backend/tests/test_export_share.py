"""Export, share links, rate limiting, and backup/restore tests.

Acceptance criteria for this micro-goal:
- Exported CSV matches on-screen findings exactly
- Share link works unauthenticated and expires
- Rate limit returns 429 with Retry-After
- Backup script restores into a fresh DB
"""
import csv
import io
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("DB_PATH", "/tmp/opencode/payapp-export-share-test.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import ratelimit  # noqa: E402
from app.main import app  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent.parent
PY = sys.executable


@pytest.fixture()
def client():
    ratelimit.reset()
    with TestClient(app) as c:
        yield c
    ratelimit.reset()


def _login(client, role="accountant", email=None):
    import uuid
    email = email or f"{role}-{uuid.uuid4().hex[:8]}@payapp.demo"
    r = client.post("/api/auth/register", json={
        "name": f"{role} export", "email": email,
        "password": "demo-password-not-a-secret", "role": role,
        "company": "Export Co",
    })
    assert r.status_code == 201, r.text
    token = r.json()["token"] if "token" in r.json() else None
    if token is None:
        r = client.post("/api/auth/login", json={"email": email,
                                                "password": "demo-password-not-a-secret"})
        token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_draw(client, headers, error=True):
    """Project -> contract -> SOV -> pay app with one injected error."""
    project_id = client.post("/api/projects", headers=headers,
                             json={"name": "Export Test Project",
                                   "owner_name": "City of Trenton",
                                   "budget_cents": 500_000_00, "state": "NJ"}).json()["id"]
    contract_id = client.post(f"/api/projects/{project_id}/contracts", headers=headers,
                              json={"contract_number": f"SUB-{project_id}",
                                    "original_amount_cents": 400_000_00,
                                    "retainage_pct": 10.0}).json()["id"]
    for line, budget in ((1, 250_000_00), (2, 150_000_00)):
        client.post(f"/api/contracts/{contract_id}/sov", headers=headers,
                    json={"line_number": line,
                          "description": f"Work item {line}",
                          "budget_cents": budget})
    completed = 300_000_00 if error else 120_000_00  # line 1 over-billed vs SOV
    r = client.post(f"/api/contracts/{contract_id}/pay-apps", headers=headers,
                    json={"pay_app_number": f"PA-{project_id}", "period_start": "2026-10-01",
                          "period_end": "2026-10-31",
                          "lines": [{"line_number": 1, "completed_to_date_cents": completed,
                                     "stored_materials_cents": 0},
                                    {"line_number": 2, "completed_to_date_cents": 0,
                                     "stored_materials_cents": 0}]})
    assert r.status_code == 201, r.text
    pay_app_id = r.json()["id"]
    r = client.post(f"/api/pay-apps/{pay_app_id}/audit", headers=headers)
    assert r.status_code == 200, r.text
    return pay_app_id


def test_csv_export_matches_on_screen_findings(client):
    headers = _login(client)
    pay_app_id = _seed_draw(client, headers, error=True)
    on_screen = client.get(f"/api/pay-apps/{pay_app_id}/findings", headers=headers).json()
    assert len(on_screen) > 0

    r = client.get(f"/api/pay-apps/{pay_app_id}/report.csv", headers=headers)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    lines = [ln for ln in r.text.splitlines() if not ln.startswith("#")]
    rows = list(csv.reader(io.StringIO("\n".join(lines))))
    assert rows[0] == ["rule", "severity", "message", "detail", "suggestion"]
    exported = [dict(zip(rows[0], row)) for row in rows[1:]]
    assert exported == [{k: f[k] for k in rows[0]} for f in on_screen]


def test_clean_draw_exports_zero_findings(client):
    headers = _login(client, email=f"clean-export-{os.getpid()}@payapp.demo")
    pay_app_id = _seed_draw(client, headers, error=False)
    r = client.get(f"/api/pay-apps/{pay_app_id}/report.csv", headers=headers)
    assert r.status_code == 200
    lines = [ln for ln in r.text.splitlines() if not ln.startswith("#")]
    rows = list(csv.reader(io.StringIO("\n".join(lines))))
    assert len(rows) == 1  # header only


def test_pdf_export_is_valid_pdf(client):
    headers = _login(client)
    pay_app_id = _seed_draw(client, headers, error=True)
    r = client.get(f"/api/pay-apps/{pay_app_id}/report.pdf", headers=headers)
    assert r.status_code == 200
    assert r.content.startswith(b"%PDF-")
    assert r.content.rstrip().endswith(b"%%EOF")


def test_share_link_unauthenticated_and_readonly(client):
    headers = _login(client)
    pay_app_id = _seed_draw(client, headers, error=True)
    r = client.post(f"/api/pay-apps/{pay_app_id}/share", headers=headers)
    assert r.status_code == 201, r.text
    share = r.json()
    assert share["token"] and share["expires_at"]

    # No Authorization header at all — must still work.
    anon = TestClient(app)
    r = anon.get(f"/api/share/{share['token']}")
    assert r.status_code == 200, r.text
    payload = r.json()
    expected_number = client.get(f"/api/pay-apps/{pay_app_id}", headers=headers).json()["pay_app_number"]
    assert payload["pay_app"]["pay_app_number"] == expected_number
    on_screen = client.get(f"/api/pay-apps/{pay_app_id}/findings", headers=headers).json()
    assert payload["findings"] == on_screen
    assert "password_hash" not in str(payload)


def test_share_link_expires(client):
    headers = _login(client)
    pay_app_id = _seed_draw(client, headers, error=True)
    share = client.post(f"/api/pay-apps/{pay_app_id}/share", headers=headers).json()

    from app.db import get_session
    from app.models import ShareLink
    session = next(get_session())
    link = session.query(ShareLink).filter_by(token=share["token"]).one()
    link.expires_at = "2020-01-01T00:00:00+00:00"
    session.commit()

    r = TestClient(app).get(f"/api/share/{share['token']}")
    assert r.status_code == 410
    assert "expired" in r.json()["detail"].lower()


def test_subcontractor_cannot_export_others_draw(client):
    headers = _login(client)
    pay_app_id = _seed_draw(client, headers, error=True)
    sub = _login(client, role="subcontractor", email=f"sub-export@payapp.demo")
    assert client.get(f"/api/pay-apps/{pay_app_id}/report.csv", headers=sub).status_code == 403
    assert client.get(f"/api/pay-apps/{pay_app_id}/report.pdf", headers=sub).status_code == 403
    assert client.post(f"/api/pay-apps/{pay_app_id}/share", headers=sub).status_code == 403


def test_rate_limit_returns_429_with_retry_after(client):
    os.environ["RATE_LIMIT_PER_MIN"] = "3"
    try:
        ratelimit.reset()
        headers = _login(client)  # register + (maybe) login count toward the window
        statuses = [client.get("/api/projects", headers=headers).status_code
                    for _ in range(6)]
        assert 429 in statuses
        idx = statuses.index(429)
        # Find the actual 429 response to check the header.
        # Re-trigger deterministically: hammer until 429, then inspect.
        ratelimit.reset()
        for _ in range(3):
            client.get("/api/projects", headers=headers)
        r = client.get("/api/projects", headers=headers)
        assert r.status_code == 429
        assert r.headers.get("Retry-After"), "429 must carry Retry-After"
        assert int(r.headers["Retry-After"]) >= 1
        # Health is exempt from the limiter.
        assert client.get("/api/health").status_code == 200
    finally:
        os.environ["RATE_LIMIT_PER_MIN"] = "600"
        ratelimit.reset()


def test_backup_restores_into_fresh_db(tmp_path):
    src = tmp_path / "source.db"
    with sqlite3.connect(src) as conn:
        conn.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO projects (name) VALUES ('Riverbank Water Treatment Plant')")
        conn.commit()

    backups = tmp_path / "backups"
    out = subprocess.run([PY, str(ROOT / "scripts" / "backup_db.py"), str(src), str(backups)],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    backup_file = Path(out.stdout.strip())
    assert backup_file.exists()

    fresh = tmp_path / "fresh" / "payapp.db"  # target does not exist yet
    out = subprocess.run([PY, str(ROOT / "scripts" / "restore_db.py"),
                          str(backup_file), str(fresh)],
                        capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert fresh.exists()
    with sqlite3.connect(fresh) as conn:
        row = conn.execute("SELECT name FROM projects").fetchone()
    assert row == ("Riverbank Water Treatment Plant",)

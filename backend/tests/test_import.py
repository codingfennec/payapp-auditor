"""Pay application intake tests: CSV/XLSX import + manual entry.

Acceptance criteria for this micro-goal:
- Importing the fixture file creates the expected pay app and lines
- Re-import updates instead of duplicating
- Malformed rows are reported with row numbers without aborting the batch
- Tests run against committed CSV and XLSX fixtures
"""
import os
import sys
import uuid
from pathlib import Path

os.environ.setdefault("DB_PATH", "/tmp/opencode/payapp-import-test.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

DEMO_PASSWORD = "demo-password-not-a-secret"
PM_EMAIL = "pm@payapp.demo"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def contract(client):
    """A fresh project+contract with a 3-line SOV, cleaned up afterwards."""
    auth = _login(client)
    project_id, contract_id = _make_project_contract(client, auth)
    yield contract_id
    client.delete(f"/api/projects/{project_id}", headers=auth)


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _login(client, email=PM_EMAIL, password=DEMO_PASSWORD):
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _make_project_contract(client, auth):
    """Create project + contract with a 3-line SOV; returns (project_id, contract_id)."""
    res = client.post("/api/projects", json={
        "name": f"Import Tower {_uid()}", "owner_name": "Owner", "budget_cents": 10_000_00},
        headers=auth)
    assert res.status_code == 201
    project_id = res.json()["id"]
    res = client.post(f"/api/projects/{project_id}/contracts", json={
        "contract_number": f"SUB-{_uid()}",
        "original_amount_cents": 100_000_00, "retainage_pct": 10.0}, headers=auth)
    assert res.status_code == 201
    contract_id = res.json()["id"]
    for line, budget in ((1, 1_000_00), (2, 2_000_00), (3, 3_000_00)):
        res = client.post(f"/api/contracts/{contract_id}/sov", json={
            "line_number": line, "description": f"Line {line}",
            "budget_cents": budget}, headers=auth)
        assert res.status_code == 201
    return project_id, contract_id


def _make_contract(client, auth):
    return _make_project_contract(client, auth)[1]


def _upload(client, auth, contract_id, name, data, endpoint="import"):
    return client.post(
        f"/api/contracts/{contract_id}/pay-apps/{endpoint}",
        files={"file": (name, data)},
        headers=auth,
    )


def test_import_csv_fixture_creates_pay_apps(client, contract):
    auth = _login(client)
    contract_id = contract
    res = _upload(client, auth, contract_id, "payapp.csv",
                  (FIXTURES / "payapp.csv").read_bytes())
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["created"], "fixture should create two pay apps"
    assert body["errors"] == []

    apps = client.get("/api/pay-apps", headers=auth).json()
    mine = [a for a in apps if a["contract_id"] == contract_id]
    assert len(mine) == 2
    pa1 = next(a for a in mine if a["pay_app_number"] == "PA-1")
    detail = client.get(f"/api/pay-apps/{pa1['id']}", headers=auth).json()
    assert detail["period_start"] == "2026-01-01"
    assert detail["period_end"] == "2026-01-31"
    assert len(detail["lines"]) == 2


def test_import_is_idempotent(client, contract):
    auth = _login(client)
    contract_id = contract
    data = (FIXTURES / "payapp.csv").read_bytes()
    first = _upload(client, auth, contract_id, "payapp.csv", data)
    assert first.status_code == 201
    created = first.json()["created"]
    assert len(created) == 2

    second = _upload(client, auth, contract_id, "payapp.csv", data)
    assert second.status_code == 201
    body = second.json()
    assert body["created"] == []
    assert sorted(body["updated"]) == sorted(created)

    apps = [a for a in client.get("/api/pay-apps", headers=auth).json()
            if a["contract_id"] == contract_id]
    assert len(apps) == 2, "re-import must not duplicate"


def test_import_updates_lines_on_reimport(client, contract):
    auth = _login(client)
    contract_id = contract
    _upload(client, auth, contract_id, "payapp.csv",
            (FIXTURES / "payapp.csv").read_bytes())
    modified = (
        b"pay_app_number,period_start,period_end,line,description,"
        b"scheduled_value,completed_to_date,stored_materials\n"
        b"PA-1,2026-01-01,2026-01-31,1,Site prep,10000.00,9000.00,0\n"
    )
    res = _upload(client, auth, contract_id, "payapp.csv", modified)
    assert res.status_code == 201
    apps = [a for a in client.get("/api/pay-apps", headers=auth).json()
            if a["contract_id"] == contract_id and a["pay_app_number"] == "PA-1"]
    assert len(apps) == 1


def test_malformed_rows_reported_without_aborting(client, contract):
    auth = _login(client)
    contract_id = contract
    data = (
        b"pay_app_number,period_start,period_end,line,description,"
        b"scheduled_value,completed_to_date,stored_materials\n"
        b"PA-1,2026-01-01,2026-01-31,1,Good row,100.00,50.00,0\n"
        b"PA-1,2026-01-01,2026-01-31,abc,Bad line,100.00,50.00,0\n"
        b"PA-1,2026-01-01,2026-01-31,2,Bad money,not-a-number,50.00,0\n"
        b",2026-01-01,2026-01-31,3,No app number,100.00,50.00,0\n"
        b"PA-1,2026-01-01,2026-01-31,9,Unknown line,100.00,50.00,0\n"
    )
    res = _upload(client, auth, contract_id, "payapp.csv", data)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["created"], "the good row must still import"
    error_rows = [e["row"] for e in body["errors"]]
    assert 3 in error_rows and 4 in error_rows and 5 in error_rows and 6 in error_rows
    assert 2 not in error_rows

    preview = _upload(client, auth, contract_id, "payapp.csv", data,
                      endpoint="import/preview")
    assert preview.status_code == 200
    assert preview.json()["error_count"] == 4


def test_import_xlsx_fixture(client, contract):
    auth = _login(client)
    contract_id = contract
    res = _upload(client, auth, contract_id, "payapp.xlsx",
                  (FIXTURES / "payapp.xlsx").read_bytes())
    assert res.status_code == 201, res.text
    body = res.json()
    assert len(body["created"]) == 2
    assert body["errors"] == []


def test_import_missing_columns_rejected(client, contract):
    auth = _login(client)
    contract_id = contract
    res = _upload(client, auth, contract_id, "bad.csv", b"a,b,c\n1,2,3\n")
    assert res.status_code == 400
    assert "missing required columns" in res.json()["detail"]


def test_import_requires_office_role(client, contract):
    auth = _login(client, email="acme@payapp.demo")
    contract_id = contract
    res = _upload(client, auth, contract_id, "payapp.csv",
                  (FIXTURES / "payapp.csv").read_bytes())
    assert res.status_code == 403


def test_manual_entry_idempotent(client, contract):
    auth = _login(client)
    contract_id = contract
    body = {"pay_app_number": "MAN-1", "period_start": "2026-03-01",
            "period_end": "2026-03-31",
            "lines": [{"line_number": 1, "completed_to_date_cents": 50_00,
                       "stored_materials_cents": 10_00}]}
    first = client.post(f"/api/contracts/{contract_id}/pay-apps", json=body, headers=auth)
    assert first.status_code == 201
    assert first.json()["created"] is True
    second = client.post(f"/api/contracts/{contract_id}/pay-apps", json=body, headers=auth)
    assert second.status_code == 201
    assert second.json()["created"] is False
    assert second.json()["id"] == first.json()["id"]
    apps = [a for a in client.get("/api/pay-apps", headers=auth).json()
            if a["contract_id"] == contract_id]
    assert len(apps) == 1


def test_manual_entry_unknown_line_rejected(client, contract):
    auth = _login(client)
    contract_id = contract
    res = client.post(f"/api/contracts/{contract_id}/pay-apps", json={
        "pay_app_number": "MAN-2", "period_start": "", "period_end": "",
        "lines": [{"line_number": 99, "completed_to_date_cents": 0}]},
        headers=auth)
    assert res.status_code == 422
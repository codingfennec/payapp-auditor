"""Change orders + cost-to-complete forecasting tests.

Acceptance criteria covered here:
- forecast equals billed + committed + remaining estimate
- approving a CO updates contract value and forecast
- a CO added mid-project flows into both
- a negative CO (credit) lowers value and forecast
- subcontractors get role isolation on CO routes
- variance alert fires when the forecast exceeds contract value
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("DB_PATH", "/tmp/opencode/payapp-test.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.forecast import forecast  # noqa: E402
from app.main import app  # noqa: E402

DEMO_PASSWORD = "demo-password-not-a-secret"


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _auth(client, email):
    res = client.post("/api/auth/login",
                      json={"email": email, "password": DEMO_PASSWORD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _contract_id(client, auth, number):
    contracts = client.get("/api/contracts", headers=auth).json()
    return next(c["id"] for c in contracts if c["contract_number"] == number)


def _cleanup_cos(client, auth, contract_id):
    """Remove every CO on a contract so tests don't bleed into each other
    (the suite shares one DB)."""
    for co in client.get(f"/api/contracts/{contract_id}/change-orders",
                         headers=auth).json()["change_orders"]:
        client.delete(f"/api/change-orders/{co['id']}", headers=auth)


# --- pure forecast function -------------------------------------------------

def test_forecast_equals_billed_plus_committed_plus_remaining():
    f = forecast(billed_to_date_cents=1000, committed_cents=500,
                 remaining_estimate_cents=300, contract_value_cents=1800)
    assert f.eac_cents == 1800
    assert f.variance_cents == 0
    assert not f.over_budget


def test_forecast_variance_alerts_when_over_budget():
    f = forecast(1000, 500, 400, 1800)  # EAC 1900 vs value 1800
    assert f.eac_cents == 1900
    assert f.variance_cents == 100
    assert f.over_budget


def test_forecast_handles_negative_credit():
    f = forecast(1000, -200, 0, 800)
    assert f.eac_cents == 800
    assert f.variance_cents == 0
    assert not f.over_budget


# --- API behaviour ----------------------------------------------------------

def test_co_added_mid_project_updates_value_and_forecast(client):
    auth = _auth(client, "pm@payapp.demo")
    cid = _contract_id(client, auth, "SUB-200")  # 60M original, no COs
    _cleanup_cos(client, auth, cid)

    before = client.get(f"/api/contracts/{cid}", headers=auth).json()
    assert before["totals"]["contract_value_cents"] == 60_000_00

    res = client.post(f"/api/contracts/{cid}/change-orders", headers=auth,
                      json={"co_number": "CO-X1", "description": "extra panel",
                            "amount_cents": 2_000_00, "approved": True})
    assert res.status_code == 201, res.text

    after = client.get(f"/api/contracts/{cid}", headers=auth).json()
    assert after["totals"]["contract_value_cents"] == 62_000_00
    assert after["totals"]["change_orders_cents"] == 2_000_00

    fc = client.get(f"/api/contracts/{cid}/forecast", headers=auth).json()
    assert fc["committed_cents"] == 2_000_00
    assert fc["eac_cents"] == fc["billed_to_date_cents"] + fc["committed_cents"] + \
        fc["remaining_estimate_cents"]
    assert fc["contract_value_cents"] == 62_000_00
    _cleanup_cos(client, auth, cid)


def test_approving_pending_co_updates_value_and_forecast(client):
    auth = _auth(client, "pm@payapp.demo")
    cid = _contract_id(client, auth, "SUB-200")
    _cleanup_cos(client, auth, cid)

    res = client.post(f"/api/contracts/{cid}/change-orders", headers=auth,
                      json={"co_number": "CO-X2", "description": "pending",
                            "amount_cents": 1_000_00, "approved": False})
    assert res.status_code == 201

    totals = client.get(f"/api/contracts/{cid}", headers=auth).json()["totals"]
    assert totals["contract_value_cents"] == 60_000_00  # pending excluded

    fc = client.get(f"/api/contracts/{cid}/forecast", headers=auth).json()
    assert fc["committed_cents"] == 0
    assert fc["unapproved_cents"] == 1_000_00

    ok = client.post(f"/api/change-orders/{res.json()['id']}/approve?approved=true",
                     headers=auth)
    assert ok.status_code == 200

    totals = client.get(f"/api/contracts/{cid}", headers=auth).json()["totals"]
    assert totals["contract_value_cents"] == 61_000_00
    fc = client.get(f"/api/contracts/{cid}/forecast", headers=auth).json()
    assert fc["committed_cents"] == 1_000_00
    assert fc["unapproved_cents"] == 0
    _cleanup_cos(client, auth, cid)


def test_negative_co_credit_lowers_value_and_forecast(client):
    auth = _auth(client, "pm@payapp.demo")
    cid = _contract_id(client, auth, "SUB-300")  # 40M
    _cleanup_cos(client, auth, cid)

    res = client.post(f"/api/contracts/{cid}/change-orders", headers=auth,
                      json={"co_number": "CO-C1", "description": "credit: deleted scope",
                            "amount_cents": -3_000_00, "approved": True})
    assert res.status_code == 201, res.text

    totals = client.get(f"/api/contracts/{cid}", headers=auth).json()["totals"]
    assert totals["contract_value_cents"] == 37_000_00

    fc = client.get(f"/api/contracts/{cid}/forecast", headers=auth).json()
    assert fc["committed_cents"] == -3_000_00
    assert fc["eac_cents"] == fc["billed_to_date_cents"] - 3_000_00 + \
        fc["remaining_estimate_cents"]
    _cleanup_cos(client, auth, cid)


def test_variance_alert_when_forecast_exceeds_value(client):
    auth = _auth(client, "pm@payapp.demo")
    cid = _contract_id(client, auth, "SUB-200")
    _cleanup_cos(client, auth, cid)
    # Billed is 225k, committed 0; set a large remaining estimate -> over budget.
    put = client.put(f"/api/contracts/{cid}", headers=auth,
                     json={"contract_number": "SUB-200",
                           "original_amount_cents": 60_000_00,
                           "remaining_estimate_cents": 60_000_00,
                           "retainage_pct": 10.0})
    assert put.status_code == 200, put.text
    fc = client.get(f"/api/contracts/{cid}/forecast", headers=auth).json()
    assert fc["over_budget"] is True
    assert fc["variance_cents"] == fc["eac_cents"] - fc["contract_value_cents"] > 0
    # Restore for other tests.
    client.put(f"/api/contracts/{cid}", headers=auth,
               json={"contract_number": "SUB-200",
                     "original_amount_cents": 60_000_00,
                     "remaining_estimate_cents": 0,
                     "retainage_pct": 10.0})
    _cleanup_cos(client, auth, cid)


def test_change_order_routes_are_role_isolated(client):
    acme = _auth(client, "acme@payapp.demo")  # subcontractor, SUB-100
    cid = _contract_id(client, acme, "SUB-100")
    # Read is allowed for own contract.
    res = client.get(f"/api/contracts/{cid}/change-orders", headers=acme)
    assert res.status_code == 200
    # Write is forbidden.
    res = client.post(f"/api/contracts/{cid}/change-orders", headers=acme,
                      json={"co_number": "CO-HACK", "amount_cents": 100,
                            "approved": True})
    assert res.status_code == 403


def test_duplicate_co_number_rejected(client):
    auth = _auth(client, "pm@payapp.demo")
    cid = _contract_id(client, auth, "SUB-200")
    body = {"co_number": "CO-DUP", "amount_cents": 1000, "approved": True}
    assert client.post(f"/api/contracts/{cid}/change-orders", headers=auth,
                       json=body).status_code == 201
    res = client.post(f"/api/contracts/{cid}/change-orders", headers=auth, json=body)
    assert res.status_code == 409
    _cleanup_cos(client, auth, cid)


def test_dashboard_rows_carry_forecast_fields(client):
    auth = _auth(client, "pm@payapp.demo")
    projects = client.get("/api/projects", headers=auth).json()
    data = client.get(f"/api/projects/{projects[0]['id']}/dashboard",
                      headers=auth).json()
    for c in data["contracts"]:
        assert "eac_cents" in c and "variance_cents" in c and "over_budget" in c
        assert c["variance_cents"] == c["eac_cents"] - c["contract_value_cents"]
        assert c["over_budget"] == (c["variance_cents"] > 0)

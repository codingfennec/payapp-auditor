"""Project dashboard endpoint tests.

Acceptance criteria covered here:
- dashboard figures reconcile with engine output (retainage uses the same
  half-up cents rounding, billed-to-date is the per-line max)
- cash flow chart points reconcile with the billed total at the last point
- subcontractors see only their own contracts' numbers
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("DB_PATH", "/tmp/opencode/payapp-test.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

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


def _project_id(client, auth):
    projects = client.get("/api/projects", headers=auth).json()
    return projects[0]["id"]


def test_dashboard_figures_reconcile_with_engine(client):
    auth = _auth(client, "pm@payapp.demo")
    data = client.get(f"/api/projects/{_project_id(client, auth)}/dashboard",
                      headers=auth).json()

    # Seeded dataset: contract values 90M (85M + 5M CO), 60M, 40M cents.
    assert data["contract_value_cents"] == 190_000_00

    # Billed-to-date per line = max across pay apps (PA-002 overbills two
    # SUB-100 lines): SUB-100 8.5M, SUB-200 225k, SUB-300 134k cents.
    assert data["billed_to_date_cents"] == 8_859_000

    # Retainage held uses the engine's half-up rounding per contract:
    # 10% of 8.5M = 850k, 10% of 225k = 22.5k -> 22_500 (half-up),
    # 5% of 134k = 6.7k -> 6_700.
    from app.audit import _retainage_cents
    expected_held = (_retainage_cents(8_500_000, 10.0)
                     + _retainage_cents(225_000, 10.0)
                     + _retainage_cents(134_000, 5.0))
    assert data["retainage_held_cents"] == expected_held == 879_200

    assert data["cost_to_complete_cents"] == 190_000_00 - 8_859_000

    # Per-contract rows reconcile to the project totals.
    assert sum(c["contract_value_cents"] for c in data["contracts"]) == \
        data["contract_value_cents"]
    assert sum(c["billed_to_date_cents"] for c in data["contracts"]) == \
        data["billed_to_date_cents"]
    for c in data["contracts"]:
        assert c["cost_to_complete_cents"] == \
            c["contract_value_cents"] - c["billed_to_date_cents"]


def test_cash_flow_reconciles_with_billed_total(client):
    auth = _auth(client, "pm@payapp.demo")
    data = client.get(f"/api/projects/{_project_id(client, auth)}/dashboard",
                      headers=auth).json()
    points = data["cash_flow"]
    # 3 contracts x PA-001 + SUB-100 PA-002 = 4 points, ordered by period.
    assert len(points) == 4
    assert [p["period_end"] for p in points] == sorted(p["period_end"] for p in points)
    # Cumulative billed is non-decreasing and the last point equals the
    # dashboard's billed_to_date_cents exactly.
    cumulatives = [p["cumulative_billed_cents"] for p in points]
    assert cumulatives == sorted(cumulatives)
    assert cumulatives[-1] == data["billed_to_date_cents"]
    for p in points:
        assert p["this_period_cents"] >= 0


def test_dashboard_role_isolation(client):
    """A subcontractor sees only their own contract's numbers."""
    acme = _auth(client, "acme@payapp.demo")  # SUB-100, 10% retainage
    data = client.get(f"/api/projects/{_project_id(client, acme)}/dashboard",
                      headers=acme).json()
    assert data["contract_value_cents"] == 90_000_00
    assert data["billed_to_date_cents"] == 8_500_000
    assert len(data["contracts"]) == 1
    assert data["contracts"][0]["contract_number"] == "SUB-100"

    delta = _auth(client, "delta@payapp.demo")  # SUB-200 only
    data = client.get(f"/api/projects/{_project_id(client, delta)}/dashboard",
                      headers=delta).json()
    assert data["contract_value_cents"] == 60_000_00
    assert data["billed_to_date_cents"] == 225_000


def test_dashboard_404_on_missing_project(client):
    auth = _auth(client, "pm@payapp.demo")
    res = client.get("/api/projects/99999/dashboard", headers=auth)
    assert res.status_code == 404

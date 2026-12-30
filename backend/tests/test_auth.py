"""Auth, session tokens, and role-permission tests.

Acceptance criteria covered here:
- passwords never stored in plaintext (hash format asserted)
- invalid/expired tokens rejected with 401
- subcontractor gets 403 on another company's pay app
- allowed and denied routes per role
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("DB_PATH", "/tmp/opencode/payapp-test.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.security import create_token, decode_token  # noqa: E402

DEMO_PASSWORD = "demo-password-not-a-secret"


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _login(client, email, password=DEMO_PASSWORD):
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


# --- registration / login -------------------------------------------------

def test_register_stores_argon2_hash_not_plaintext(client):
    import uuid

    email = f"newsub-{uuid.uuid4().hex[:10]}@payapp.demo"
    res = client.post("/api/auth/register", json={
        "name": "New Sub", "email": email,
        "password": "super-secret-123", "role": "subcontractor",
        "company": "New Sub LLC",
    })
    assert res.status_code == 201, res.text
    # stored value must be an argon2 hash, never the plaintext
    import sqlite3
    from app.config import DB_PATH
    with sqlite3.connect(DB_PATH) as db:
        row = db.execute("SELECT password_hash FROM users WHERE email = ?",
                         (email,)).fetchone()
    assert row is not None
    assert row[0].startswith("$argon2")
    assert "super-secret-123" not in row[0]


def test_register_rejects_duplicate_email_and_bad_role(client):
    res = client.post("/api/auth/register", json={
        "name": "Dupe", "email": "owner@payapp.demo", "password": "long-enough-pw"})
    assert res.status_code == 409
    res = client.post("/api/auth/register", json={
        "name": "Bad", "email": "bad@payapp.demo", "password": "long-enough-pw",
        "role": "superadmin"})
    assert res.status_code == 400


def test_login_success_and_wrong_password_401(client):
    token = _login(client, "owner@payapp.demo")
    assert decode_token(token) is not None
    res = client.post("/api/auth/login", json={
        "email": "owner@payapp.demo", "password": "wrong"})
    assert res.status_code == 401


# --- token handling --------------------------------------------------------

def test_invalid_token_rejected_401(client):
    res = client.get("/api/auth/me", headers=_auth("garbage.not-a-token"))
    assert res.status_code == 401


def test_tampered_token_rejected_401(client):
    token = _login(client, "owner@payapp.demo")
    body, sig = token.split(".", 1)
    tampered = body[:-2] + ("aa" if not body.endswith("aa") else "bb") + "." + sig
    res = client.get("/api/auth/me", headers=_auth(tampered))
    assert res.status_code == 401


def test_expired_token_rejected_401(client):
    token = create_token(1, "owner", ttl=-10)
    assert decode_token(token) is None
    res = client.get("/api/auth/me", headers=_auth(token))
    assert res.status_code == 401


def test_missing_token_rejected_401(client):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/pay-apps").status_code == 401


# --- role isolation --------------------------------------------------------

def test_subcontractor_sees_only_own_contracts_and_pay_apps(client):
    token = _login(client, "acme@payapp.demo")  # Acme Mechanical, SUB-100
    contracts = client.get("/api/projects/1/contracts", headers=_auth(token)).json()
    assert len(contracts) == 1
    assert contracts[0]["contract_number"] == "SUB-100"

    pay_apps = client.get("/api/pay-apps", headers=_auth(token)).json()
    assert len(pay_apps) == 2  # Acme's own draws: PA-001 and PA-002


def test_subcontractor_gets_403_on_other_company_pay_app(client):
    token = _login(client, "acme@payapp.demo")
    # find Delta Electric's pay app via the owner view
    owner_token = _login(client, "owner@payapp.demo")
    all_pay_apps = client.get("/api/pay-apps", headers=_auth(owner_token)).json()
    assert len(all_pay_apps) == 4  # 3 contracts' PA-001 + SUB-100's PA-002
    delta_pay_app_id = next(p["id"] for p in all_pay_apps if p["company"] == "Delta Electric Inc")

    res = client.get(f"/api/pay-apps/{delta_pay_app_id}", headers=_auth(token))
    assert res.status_code == 403

    delta_contract_id = next(p["contract_id"] for p in all_pay_apps
                             if p["company"] == "Delta Electric Inc")
    res = client.get(f"/api/contracts/{delta_contract_id}", headers=_auth(token))
    assert res.status_code == 403


def test_subcontractor_can_view_own_pay_app(client):
    token = _login(client, "delta@payapp.demo")
    pay_apps = client.get("/api/pay-apps", headers=_auth(token)).json()
    assert len(pay_apps) == 1
    res = client.get(f"/api/pay-apps/{pay_apps[0]['id']}", headers=_auth(token))
    assert res.status_code == 200


def test_pm_and_accountant_see_all_draws(client):
    for email in ("pm@payapp.demo", "accountant@payapp.demo"):
        token = _login(client, email)
        assert len(client.get("/api/pay-apps", headers=_auth(token)).json()) == 4


def test_health_is_public(client):
    assert client.get("/api/health").status_code == 200


def test_me_returns_role(client):
    token = _login(client, "acme@payapp.demo")
    me = client.get("/api/auth/me", headers=_auth(token)).json()["user"]
    assert me["role"] == "subcontractor"
    assert me["email"] == "acme@payapp.demo"


def test_token_roundtrip_preserves_identity():
    token = create_token(42, "pm")
    payload = decode_token(token)
    assert payload["sub"] == 42 and payload["role"] == "pm"
    assert payload["exp"] >= time.time()
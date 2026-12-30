"""Lien waiver tracker tests — pure state rules + API wiring.

Acceptance criteria for this micro-goal:
- A final payment lacking an unconditional waiver raises a HIGH-severity finding
- State rule tests pass for at least 3 states
- Waiver CSV import links correctly to pay apps (idempotent, per-row errors)
"""
import os
import sys
import uuid
from pathlib import Path

os.environ.setdefault("DB_PATH", "/tmp/opencode/payapp-waiver-test.db")
os.environ.setdefault("SECRET_KEY", "test-secret")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.waivers import (  # noqa: E402
    BASE_RULES,
    PaymentSnapshot,
    apply_overrides,
    audit_waivers,
    get_rule,
)

DEMO_PASSWORD = "demo-password-not-a-secret"
PM_EMAIL = "pm@payapp.demo"


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _login(client, email=PM_EMAIL, password=DEMO_PASSWORD):
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _make_project(client, auth, state="CA"):
    res = client.post("/api/projects", json={
        "name": f"Wh Tower {_uid()}", "owner_name": "Owner Co",
        "budget_cents": 1_000_00, "state": state}, headers=auth)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _make_contract(client, auth, project_id, number=None, amount=100_00):
    number = number or f"SUB-{_uid()}"
    res = client.post(f"/api/projects/{project_id}/contracts", json={
        "contract_number": number, "original_amount_cents": amount,
        "retainage_pct": 10.0}, headers=auth)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _add_line(client, auth, contract_id, line_number, budget):
    res = client.post(f"/api/contracts/{contract_id}/sov", json={
        "line_number": line_number, "description": f"Line {line_number}",
        "budget_cents": budget}, headers=auth)
    assert res.status_code == 201, res.text


def _add_pay_app(client, auth, contract_id, number, amount, is_final=False):
    res = client.post(f"/api/contracts/{contract_id}/pay-apps", json={
        "pay_app_number": number, "period_start": "2026-01-01",
        "period_end": "2026-01-31", "is_final": is_final,
        "lines": [{"line_number": 1, "completed_to_date_cents": amount,
                   "stored_materials_cents": 0}]}, headers=auth)
    assert res.status_code == 201, res.text
    return res.json()


def _add_waiver(client, auth, contract_id, pay_app_number, waiver_type,
                amount=0, received=True, scope="partial"):
    res = client.post(f"/api/contracts/{contract_id}/lien-waivers", json={
        "pay_app_number": pay_app_number, "waiver_type": waiver_type,
        "scope": scope, "amount_cents": amount, "received": received},
        headers=auth)
    assert res.status_code == 201, res.text
    return res.json()


# --- pure state rules ------------------------------------------------------

def test_clean_contract_yields_no_waiver_findings():
    payments = [
        PaymentSnapshot("PA-1", amount_cents=50_00,
                        waivers=[{"waiver_type": "conditional", "received": True,
                                  "amount_cents": 50_00}]),
        PaymentSnapshot("PA-2", is_final=True, amount_cents=50_00,
                        waivers=[{"waiver_type": "unconditional", "received": True,
                                  "amount_cents": 50_00}]),
    ]
    assert audit_waivers("CA", payments) == []


def test_final_payment_missing_unconditional_is_high_severity():
    payments = [PaymentSnapshot("PA-1", is_final=True, amount_cents=10_00,
                                waivers=[])]
    findings = audit_waivers("CA", payments)
    codes = {f.rule: f.severity for f in findings}
    assert codes["WAIVER_MISSING_UNCONDITIONAL_FINAL"] == "error"


def test_progress_payment_missing_conditional_is_warn():
    payments = [PaymentSnapshot("PA-1", amount_cents=10_00, waivers=[])]
    codes = {f.rule: f.severity for f in audit_waivers("CA", payments)}
    assert codes["WAIVER_MISSING_CONDITIONAL"] == "warn"


def test_state_rules_pass_for_at_least_three_states():
    # CA, TX, NV, FL, AZ are all encoded; every one requires conditional and
    # (except AZ) unconditional-final waivers, and flags both when missing.
    states = ["CA", "TX", "NV", "FL", "AZ"]
    assert len(states) >= 3
    assert set(states) <= set(BASE_RULES)
    for state in states:
        payments = [
            PaymentSnapshot("PA-1", amount_cents=10_00),           # progress
            PaymentSnapshot("PA-2", is_final=True, amount_cents=10_00),
        ]
        codes = {f.rule for f in audit_waivers(state, payments)}
        assert "WAIVER_MISSING_CONDITIONAL" in codes
        expected_final = BASE_RULES[state].unconditional_final_waiver_required
        assert ("WAIVER_MISSING_UNCONDITIONAL_FINAL" in codes) is expected_final


def test_unencoded_state_falls_back_to_conservative_default():
    rule = get_rule("ZZ")
    assert rule.conditional_waiver_required and rule.unconditional_final_waiver_required
    payments = [PaymentSnapshot("PA-1", is_final=True, amount_cents=10_00)]
    codes = {f.rule for f in audit_waivers("ZZ", payments)}
    assert "WAIVER_MISSING_UNCONDITIONAL_FINAL" in codes


def test_rule_overrides_are_configurable():
    overrides = apply_overrides({"TX": {"unconditional_final_waiver_required": False}})
    payments = [PaymentSnapshot("PA-1", is_final=True, amount_cents=10_00,
                                waivers=[{"waiver_type": "conditional", "received": True}])]
    assert audit_waivers("TX", payments, overrides) == []
    # without the override TX still demands the unconditional waiver
    assert any(f.rule == "WAIVER_MISSING_UNCONDITIONAL_FINAL"
               for f in audit_waivers("TX", payments))


def test_received_flag_matters_not_existence():
    payments = [PaymentSnapshot("PA-1", is_final=True, amount_cents=10_00,
                                waivers=[{"waiver_type": "unconditional",
                                          "received": False}])]
    codes = {f.rule for f in audit_waivers("CA", payments)}
    assert "WAIVER_MISSING_UNCONDITIONAL_FINAL" in codes


def test_short_waiver_amount_is_flagged():
    payments = [PaymentSnapshot("PA-1", amount_cents=10_00,
                                waivers=[{"waiver_type": "conditional",
                                          "received": True, "amount_cents": 4_00}])]
    codes = {f.rule for f in audit_waivers("CA", payments)}
    assert "WAIVER_AMOUNT_SHORT" in codes


# --- API wiring -------------------------------------------------------------

def test_waiver_status_and_audit_endpoint(client):
    auth = _login(client)
    pid = _make_project(client, auth, state="CA")
    cid = _make_contract(client, auth, pid)
    _add_line(client, auth, cid, 1, 100_00)
    _add_pay_app(client, auth, cid, "PA-1", 50_00)
    _add_pay_app(client, auth, cid, "PA-2", 50_00, is_final=True)

    status = client.get(f"/api/contracts/{cid}/waiver-status", headers=auth).json()
    assert status["state"] == "CA"
    assert len(status["payments"]) == 2
    assert status["payments"][1]["is_final"] is True
    assert any(f["rule"] == "WAIVER_MISSING_UNCONDITIONAL_FINAL"
               and f["severity"] == "error" for f in status["findings"])

    res = client.post(f"/api/contracts/{cid}/waiver-audit", headers=auth)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["persisted"] >= 2  # both conditional-missing + final findings

    # findings now visible through the existing findings endpoint
    pay_apps = client.get("/api/pay-apps", headers=auth).json()
    pa2 = next(p for p in pay_apps if p["pay_app_number"] == "PA-2"
               and p["contract_id"] == cid)
    findings = client.get(f"/api/pay-apps/{pa2['id']}/findings", headers=auth).json()
    assert any(f["rule"] == "WAIVER_MISSING_UNCONDITIONAL_FINAL"
               and f["severity"] == "error" for f in findings)


def test_waiver_crud_links_to_pay_app(client):
    auth = _login(client)
    pid = _make_project(client, auth, state="TX")
    cid = _make_contract(client, auth, pid)
    _add_line(client, auth, cid, 1, 100_00)
    _add_pay_app(client, auth, cid, "PA-1", 50_00)

    w = _add_waiver(client, auth, cid, "PA-1", "conditional", amount=50_00)
    assert w["pay_app_number"] == "PA-1"
    assert w["state"] == "TX"  # inherited from the project state

    # idempotent upsert: same (pay app, type, scope) updates, never duplicates
    w2 = _add_waiver(client, auth, cid, "PA-1", "conditional", amount=40_00,
                     received=False)
    assert w2["id"] == w["id"]
    waivers = client.get(f"/api/contracts/{cid}/lien-waivers", headers=auth).json()
    assert len(waivers) == 1

    # unknown pay app rejected per-request
    bad = client.post(f"/api/contracts/{cid}/lien-waivers", json={
        "pay_app_number": "PA-99", "waiver_type": "conditional"}, headers=auth)
    assert bad.status_code == 422

    # delete works
    assert client.delete(f"/api/lien-waivers/{w['id']}", headers=auth).status_code == 204


def test_waiver_csv_import_links_and_reports_row_errors(client):
    auth = _login(client)
    pid = _make_project(client, auth, state="NV")
    cid = _make_contract(client, auth, pid)
    _add_line(client, auth, cid, 1, 100_00)
    _add_pay_app(client, auth, cid, "PA-1", 50_00)
    _add_pay_app(client, auth, cid, "PA-2", 50_00, is_final=True)

    csv_text = (
        "pay_app_number,waiver_type,scope,amount,received,executed_date\n"
        "PA-1,conditional,partial,500.00,yes,2026-01-15\n"
        "PA-2,unconditional,final,500.00,yes,2026-02-15\n"
        "PA-9,conditional,partial,100.00,yes,2026-01-15\n"   # unknown pay app
        ",unconditional,final,,maybe,2026-01-15\n"           # bad type-less row
    ).encode()
    res = client.post(f"/api/contracts/{cid}/lien-waivers/import",
                      files={"file": ("waivers.csv", csv_text, "text/csv")},
                      headers=auth)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["imported"] == 2
    assert body["error_count"] == 2  # unknown pay app + malformed row

    waivers = client.get(f"/api/contracts/{cid}/lien-waivers", headers=auth).json()
    assert len(waivers) == 2
    by_number = {w["pay_app_number"]: w for w in waivers}
    assert by_number["PA-1"]["amount_cents"] == 50_000
    assert by_number["PA-2"]["scope"] == "final"
    assert by_number["PA-2"]["received"] is True

    # idempotent re-import: same rows update, count stays 2
    res2 = client.post(f"/api/contracts/{cid}/lien-waivers/import",
                       files={"file": ("waivers.csv", csv_text, "text/csv")},
                       headers=auth)
    assert res2.json()["imported"] == 2
    assert len(client.get(f"/api/contracts/{cid}/lien-waivers", headers=auth).json()) == 2

    # with waivers in place the contract is clean
    status = client.get(f"/api/contracts/{cid}/waiver-status", headers=auth).json()
    assert status["findings"] == []


def test_waiver_rules_endpoint_configurable(client):
    auth = _login(client)
    rules = client.get("/api/waiver-rules", headers=auth).json()
    assert {"CA", "TX", "NV", "FL", "AZ"} <= set(rules)

    res = client.put("/api/waiver-rules/TX", json={
        "name": "Texas (custom)", "unconditional_final_waiver_required": False},
        headers=auth)
    assert res.status_code == 200, res.text
    rules = client.get("/api/waiver-rules", headers=auth).json()
    assert rules["TX"]["unconditional_final_waiver_required"] is False
    assert rules["TX"]["name"] == "Texas (custom)"
    # other states untouched
    assert rules["CA"]["unconditional_final_waiver_required"] is True


def test_waiver_role_isolation(client):
    auth = _login(client)
    pid = _make_project(client, auth, state="CA")
    cid = _make_contract(client, auth, pid)
    _add_line(client, auth, cid, 1, 100_00)
    _add_pay_app(client, auth, cid, "PA-1", 50_00)

    acme = _login(client, email="acme@payapp.demo")
    # subcontractor cannot write waivers
    denied = client.post(f"/api/contracts/{cid}/lien-waivers", json={
        "pay_app_number": "PA-1", "waiver_type": "conditional"}, headers=acme)
    assert denied.status_code == 403
    # cannot configure rules
    assert client.put("/api/waiver-rules/CA", json={}, headers=acme).status_code == 403
    # cannot see another company's contract waivers
    assert client.get(f"/api/contracts/{cid}/lien-waivers", headers=acme).status_code == 403

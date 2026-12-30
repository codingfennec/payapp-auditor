"""Audit engine v1 unit tests — pure rules, no database.

Acceptance criteria for this micro-goal:
- Each error class is injected and the correct finding fires
- A clean pay app yields zero findings
- Engine is pure and processes 500 lines in under 100ms
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audit import (
    ContractSnapshot,
    Finding,
    PayAppLineSnapshot,
    PayAppSnapshot,
    audit_pay_app,
    _retainage_cents,
)


def _clean() -> tuple[ContractSnapshot, PayAppSnapshot]:
    """A clean contract + pay app: all lines within budget, consistent math."""
    contract = ContractSnapshot(retainage_pct=10.0)
    pay_app = PayAppSnapshot(
        lines=[
            PayAppLineSnapshot(1, 1_000_00, 500_00, 100_00),
            PayAppLineSnapshot(2, 2_000_00, 1_000_00, 0),
        ],
        stated_total_cents=1_500_00,
        stated_retainage_cents=_retainage_cents(1_500_00, 10.0),
        stated_net_due_cents=1_500_00 - _retainage_cents(1_500_00, 10.0),
    )
    return contract, pay_app


def _rules(findings: list[Finding]) -> set[str]:
    return {f.rule for f in findings}


def test_clean_pay_app_yields_zero_findings():
    contract, pay_app = _clean()
    assert audit_pay_app(contract, pay_app) == []


def test_negative_completed_amount_fires():
    contract, pay_app = _clean()
    pay_app.lines[0] = PayAppLineSnapshot(1, 1_000_00, -50_00, 0)
    assert "NEGATIVE_AMOUNT" in _rules(audit_pay_app(contract, pay_app))


def test_negative_stored_materials_fires():
    contract, pay_app = _clean()
    pay_app.lines[0] = PayAppLineSnapshot(1, 1_000_00, 500_00, -1)
    assert "NEGATIVE_AMOUNT" in _rules(audit_pay_app(contract, pay_app))


def test_line_over_billed_fires():
    contract, pay_app = _clean()
    pay_app.lines[1] = PayAppLineSnapshot(2, 2_000_00, 2_500_00, 0)
    over = [f for f in audit_pay_app(contract, pay_app)
            if f.rule == "LINE_OVER_BILLED"]
    assert over and over[0].severity == "error"
    assert "250000" in over[0].message


def test_total_mismatch_fires():
    contract, pay_app = _clean()
    pay_app.stated_total_cents = 1_400_00  # lines sum to 1_500_00
    assert "TOTAL_MISMATCH" in _rules(audit_pay_app(contract, pay_app))


def test_retainage_mismatch_fires():
    contract, pay_app = _clean()
    pay_app.stated_retainage_cents = 999_99
    assert "RETAINAGE_MISMATCH" in _rules(audit_pay_app(contract, pay_app))


def test_net_due_mismatch_fires():
    contract, pay_app = _clean()
    pay_app.stated_net_due_cents = 1
    assert "NET_DUE_MISMATCH" in _rules(audit_pay_app(contract, pay_app))


def test_duplicate_change_order_fires():
    contract, pay_app = _clean()
    contract.change_orders = [
        {"co_number": "CO-1", "amount_cents": 100_00, "approved": True},
        {"co_number": "CO-1", "amount_cents": 100_00, "approved": True},
    ]
    assert "CO_DOUBLE_COUNT" in _rules(audit_pay_app(contract, pay_app))


def test_change_order_baked_into_sov_fires():
    contract, pay_app = _clean()
    contract.change_orders = [{"co_number": "CO-1", "amount_cents": 100_00,
                               "approved": True}]
    pay_app.lines[0] = PayAppLineSnapshot(1, 1_000_00, 500_00, 0,
                                          includes_change_order=True)
    assert "CO_DOUBLE_COUNT" in _rules(audit_pay_app(contract, pay_app))


def test_stored_material_double_bill_fires():
    contract, pay_app = _clean()
    pay_app.lines[0] = PayAppLineSnapshot(1, 1_000_00, 1_000_00, 50_00)
    findings = audit_pay_app(contract, pay_app)
    material = [f for f in findings if f.rule == "MATERIAL_DOUBLE_BILL"]
    assert material and material[0].severity == "warn"


def test_each_finding_is_fully_described():
    """Every rule ships a human-readable message and detail rationale."""
    contract, pay_app = _clean()
    pay_app.stated_total_cents = 1
    pay_app.stated_retainage_cents = 1
    pay_app.stated_net_due_cents = 1
    pay_app.lines[0] = PayAppLineSnapshot(1, 100, -1, -1)
    for f in audit_pay_app(contract, pay_app):
        assert f.message and f.detail, f.rule


def test_engine_is_pure_and_fast_on_500_lines():
    contract = ContractSnapshot(retainage_pct=10.0)
    lines = [PayAppLineSnapshot(i, 10_000, i * 10, 0) for i in range(1, 501)]
    pay_app = PayAppSnapshot(lines=lines,
                             stated_total_cents=sum(i * 10 for i in range(1, 501)),
                             stated_retainage_cents=0,
                             stated_net_due_cents=0)
    before = [tuple(l.__dict__.items()) for l in lines]
    start = time.perf_counter()
    audit_pay_app(contract, pay_app)
    elapsed = time.perf_counter() - start
    assert elapsed < 0.1, f"500-line audit took {elapsed:.3f}s"
    # Purity: input snapshots unchanged.
    assert [tuple(l.__dict__.items()) for l in lines] == before

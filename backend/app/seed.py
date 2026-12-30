"""Seed a coherent demo dataset: one project, three subcontracts.

Run: ``python -m app.seed`` (after migrations) or import ``seed(engine)``.
Money values are exact integer cents; SOV line totals equal contract
original amounts, so the dataset is internally consistent by construction.
"""
from __future__ import annotations

from sqlalchemy import Engine, delete, text
from sqlalchemy.orm import Session

from .models import (
    AuditFinding,
    ChangeOrder,
    Contract,
    Import,
    LienWaiver,
    PayApp,
    PayAppLine,
    Project,
    SovLine,
    User,
)

DEMO_PASSWORD = "demo-password-not-a-secret"


def hash_password(password: str) -> str:
    """argon2id — never plaintext; deterministic test assertions use the prefix."""
    from .security import hash_password as _hash

    return _hash(password)


# (contract_number, sub name/email/company, original_cents, retainage_pct, SOV lines)
SUBCONTRACTS = [
    ("SUB-100", "Acme Mechanical", "acme@payapp.demo", "Acme Mechanical LLC",
     85_000_00, 10.0,
     [("HVAC ductwork fabrication", 35_000_00),
      ("HVAC equipment installation", 30_000_00),
      ("Controls and commissioning", 20_000_00)]),
    ("SUB-200", "Delta Electric", "delta@payapp.demo", "Delta Electric Inc",
     60_000_00, 10.0,
     [("Service entrance and metering", 15_000_00),
      ("Branch wiring and devices", 30_000_00),
      ("Panel installation and testing", 15_000_00)]),
    ("SUB-300", "Summit Plumbing", "summit@payapp.demo", "Summit Plumbing Co",
     40_000_00, 5.0,
     [("Underground sanitary storm", 12_000_00),
      ("Rough plumbing", 18_000_00),
      ("Fixtures and trim", 10_000_00)]),
]

# Pay app line amounts as fraction of the contract (numerator/denominator of
# each SOV line's this-payment) — kept simple and exact in cents.
PAY_APP_FRACTIONS = [
    (0.04, 0.02, 0.02),  # contract 1
    (0.03, 0.05, 0.02),  # contract 2
    (0.05, 0.03, 0.02),  # contract 3
]


def _cents(base: int, fraction: float) -> int:
    """Exact cents from a fraction, rounding half up (deterministic)."""
    return int(round(base * fraction))


def seed(engine: Engine) -> dict[str, int]:
    """Wipe domain tables and insert the demo dataset. Idempotent."""
    with Session(engine) as session:
        for model in (
            AuditFinding, LienWaiver, PayAppLine, PayApp, Import,
            ChangeOrder, SovLine, Contract, Project, User,
        ):
            session.execute(delete(model))

        owner = User(name="Dana Owner", email="owner@payapp.demo",
                     password_hash=hash_password(DEMO_PASSWORD), role="owner", company="City of Riverside")
        auditor = User(name="Audra Auditor", email="auditor@payapp.demo",
                       password_hash=hash_password(DEMO_PASSWORD), role="auditor", company="PayApp Auditor LLC")
        pm = User(name="Pat PM", email="pm@payapp.demo",
                  password_hash=hash_password(DEMO_PASSWORD), role="pm", company="Riverside Dev Group")
        accountant = User(name="Alex Accountant", email="accountant@payapp.demo",
                          password_hash=hash_password(DEMO_PASSWORD), role="accountant", company="Riverside Dev Group")
        session.add_all([owner, auditor, pm, accountant])
        session.flush()  # assign PKs so FK columns can reference ids

        project = Project(name="Riverside Mixed-Use Development",
                          owner_name="City of Riverside", budget_cents=250_000_00,
                          state="CA")
        session.add(project)

        import_record = Import(filename="riverside_pay_apps.csv", format="csv",
                               row_count=3, error_count=0, imported_by=accountant.id)
        session.add(import_record)

        counts = {"users": 0, "contracts": 0, "sov_lines": 0, "pay_apps": 0,
                  "pay_app_lines": 0, "lien_waivers": 0, "change_orders": 0}
        counts["users"] = 4
        counts["contracts"] = 3

        first_pay_app_id = None
        for idx, (number, sub_name, email, company, original, retainage, sov) in enumerate(SUBCONTRACTS):
            sub = User(name=sub_name, email=email, password_hash=hash_password(DEMO_PASSWORD),
                       role="subcontractor", company=company)
            session.add(sub)
            counts["users"] += 1

            contract = Contract(project=project, user=sub, contract_number=number,
                                original_amount_cents=original, retainage_pct=retainage)
            session.add(contract)

            sov_line_ids = []
            for line_no, (description, budget) in enumerate(sov, start=1):
                sov_line_ids.append(SovLine(contract=contract, line_number=line_no,
                                            description=description, budget_cents=budget))
            session.add_all(sov_line_ids)
            counts["sov_lines"] += len(sov)

            if number == "SUB-100":
                co = ChangeOrder(contract=contract, co_number="CO-001",
                                 description="Rooftop unit relocation", amount_cents=5_000_00, approved=True)
                session.add(co)
                counts["change_orders"] += 1
                # Unapproved CO: tracked but excluded from contract value and
                # the forecast until approved (demo of the pending bucket).
                pending = ChangeOrder(contract=contract, co_number="CO-002",
                                      description="Extra controls wiring (pending approval)",
                                      amount_cents=1_500_00, approved=False)
                session.add(pending)
                counts["change_orders"] += 1
                # Estimator's remaining-work figure feeds the EAC forecast.
                contract.remaining_estimate_cents = 300_000

            fractions = PAY_APP_FRACTIONS[idx]
            # SUB-300's only pay app is the final draw and intentionally lacks
            # its unconditional waiver — the demo dataset shows a live
            # high-severity waiver finding in the UI.
            is_final = number == "SUB-300"
            pay_app = PayApp(contract=contract, pay_app_number="PA-001",
                             period_start="2026-11-01", period_end="2026-11-30",
                             status="imported", is_final=is_final,
                             import_record=import_record)
            session.add(pay_app)
            counts["pay_apps"] += 1
            if first_pay_app_id is None:
                session.flush()
                first_pay_app_id = pay_app.id

            for sov_line, fraction in zip(sov_line_ids, fractions):
                this_payment = _cents(sov_line.budget_cents, fraction)
                session.add(PayAppLine(pay_app=pay_app, sov_line=sov_line,
                                       billed_to_date_cents=this_payment,
                                       this_payment_cents=this_payment))
                counts["pay_app_lines"] += 1

            # SUB-100 gets a second draw (PA-002) with three injected errors:
            # two lines over-billed against their SOV budget and a change
            # order baked into a line budget while also carried in the ledger.
            # The seed runs the audit engine on it so the demo UI shows real
            # findings immediately; SUB-200/SUB-300 draws stay clean.
            if number == "SUB-100":
                sov_line_ids[1].includes_change_order = True  # CO-001 baked in
                second = PayApp(contract=contract, pay_app_number="PA-002",
                                period_start="2026-12-01", period_end="2026-12-31",
                                status="imported", import_record=import_record)
                session.add(second)
                counts["pay_apps"] += 1
                session.flush()
                # (billed_to_date, this_payment/stored) per line, in cents —
                # lines 1 and 3 exceed their SOV budgets (3.5M / 2.0M cents);
                # line 2 is within budget and carries the change-order flag.
                # Stored materials stay at 0 on the over-billed lines so the
                # draw surfaces exactly the three injected errors.
                injected = [(4_000_000, 0),          # budget 3_500_000 -> over
                            (2_000_000, 2_000_000),  # budget 3_000_000, CO flag
                            (2_500_000, 0)]          # budget 2_000_000 -> over
                for sov_line, (billed, this_pay) in zip(sov_line_ids, injected):
                    session.add(PayAppLine(pay_app=second, sov_line=sov_line,
                                           billed_to_date_cents=billed,
                                           this_payment_cents=this_pay))
                    counts["pay_app_lines"] += 1
                session.add(LienWaiver(contract=contract, pay_app=second,
                                       waiver_type="conditional", state="CA",
                                       amount_cents=sum(b for b, _ in injected),
                                       received=True, executed_date="2026-12-31"))
                counts["lien_waivers"] += 1

            if not is_final:
                # Final draws intentionally lack the unconditional waiver on
                # SUB-300 so the tracker flags a live high-severity finding.
                session.add(LienWaiver(contract=contract, pay_app=pay_app,
                                       waiver_type="unconditional", state="CA",
                                       amount_cents=_cents(original, 0.10), received=True,
                                       executed_date="2026-10-28"))
            session.add(LienWaiver(contract=contract, pay_app=pay_app,
                                   waiver_type="conditional", state="CA",
                                   amount_cents=sum(_cents(s[1], f) for s, f in zip(sov, fractions)),
                                   received=True, executed_date="2026-11-30"))
            counts["lien_waivers"] += 2

        # Run the audit engine over every seeded pay app and persist findings,
        # so the demo UI shows a clean draw (PA-001) and an errored draw
        # (PA-002, three injected errors) without manual intervention.
        from .audit import (
            ContractSnapshot,
            PayAppLineSnapshot,
            PayAppSnapshot,
            _retainage_cents,
            audit_pay_app,
        )

        for pay_app in session.query(PayApp).all():
            contract = pay_app.contract
            contract_snap = ContractSnapshot(
                retainage_pct=contract.retainage_pct,
                change_orders=[{"co_number": co.co_number,
                                "amount_cents": co.amount_cents,
                                "approved": co.approved}
                               for co in contract.change_orders],
            )
            lines = [PayAppLineSnapshot(
                line_number=line.sov_line.line_number,
                budget_cents=line.sov_line.budget_cents,
                completed_to_date_cents=line.billed_to_date_cents,
                stored_materials_cents=line.this_payment_cents,
                includes_change_order=line.sov_line.includes_change_order)
                for line in pay_app.lines]
            total = sum(line.completed_to_date_cents for line in lines)
            retainage = _retainage_cents(total, contract.retainage_pct)
            findings = audit_pay_app(contract_snap, PayAppSnapshot(
                lines=lines, stated_total_cents=total,
                stated_retainage_cents=retainage,
                stated_net_due_cents=total - retainage))
            for f in findings:
                session.add(AuditFinding(pay_app_id=pay_app.id, code=f.rule,
                                         severity=f.severity, message=f.message,
                                         detail=f.detail, suggestion=f.suggestion))
                counts["findings"] = counts.get("findings", 0) + 1

        session.commit()

    with engine.connect() as conn:
        conn.execute(text(
            "INSERT OR REPLACE INTO app_meta (key, value, updated_at) "
            "VALUES ('seeded', 'demo-v1', datetime('now'))"))
        conn.commit()
    return counts


if __name__ == "__main__":
    from .config import DATABASE_URL, DB_PATH
    from .db import engine, init_db
    from .migrations import upgrade

    upgrade(engine)
    result = seed(engine)
    print(f"Seeded demo dataset: {result}")
"""Protected domain routes with role-based access control.

Subcontractors may only see their OWN contracts and pay apps (403 on anyone
else's); owner/pm/accountant/auditor see everything.

Money convention: every amount is an integer number of cents (``*_cents``).
Contract value = original amount + approved change orders; the SOV total is
the sum of line budgets and must reconcile to contract value within
``RECONCILE_TOLERANCE`` (1% of contract value, at least $1).
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from fastapi import File, UploadFile

from .audit import (
    ContractSnapshot,
    PayAppLineSnapshot,
    PayAppSnapshot,
    _retainage_cents,
    audit_pay_app,
)
from .auth import current_user
from .config import SHARE_TTL_HOURS
from .db import get_session
from .export import findings_csv, findings_pdf
from .forecast import billed_to_date, co_totals, forecast
from .importer import ImportError_, parse_file
from .models import (
    AppMeta,
    AuditFinding,
    ChangeOrder,
    Contract,
    Import,
    LienWaiver,
    PayApp,
    PayAppLine,
    Project,
    ShareLink,
    SovLine,
)
from .security import FULL_ACCESS_ROLES
from .waivers import (
    CONDITIONAL,
    UNCONDITIONAL,
    PaymentSnapshot,
    all_rules,
    apply_overrides,
    audit_waivers,
)

router = APIRouter(prefix="/api", tags=["domain"])

# SOV total must match contract value within 1% (minimum $1.00 = 100 cents).
TOLERANCE_PCT = Decimal("0.01")
MIN_TOLERANCE_CENTS = 100


def _round_cents(value: Decimal) -> int:
    """Round a fractional-cent amount to whole cents, half-up."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def contract_totals(session: Session, contract: Contract) -> dict:
    """Compute SOV total, change orders, contract value, retainage, and
    reconciliation status. All values are integer cents."""
    sov_total = sum(line.budget_cents for line in contract.sov_lines)
    co_total = sum(co.amount_cents for co in contract.change_orders if co.approved)
    contract_value = contract.original_amount_cents + co_total
    retainage_cents = _round_cents(
        Decimal(contract.original_amount_cents) * Decimal(str(contract.retainage_pct)) / 100
    )
    tolerance = max(MIN_TOLERANCE_CENTS, _round_cents(Decimal(abs(contract_value)) * TOLERANCE_PCT))
    diff = sov_total - contract_value
    return {
        "sov_total_cents": sov_total,
        "original_amount_cents": contract.original_amount_cents,
        "change_orders_cents": co_total,
        "contract_value_cents": contract_value,
        "retainage_cents": retainage_cents,
        "diff_cents": diff,
        "tolerance_cents": tolerance,
        "within_tolerance": abs(diff) <= tolerance,
    }


# --- request bodies -------------------------------------------------------

class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    owner_name: str = Field(default="", max_length=200)
    budget_cents: int = Field(default=0, ge=0)
    state: str = Field(default="", max_length=64)
    status: str = Field(default="active", max_length=32)


class ContractIn(BaseModel):
    contract_number: str = Field(min_length=1, max_length=64)
    original_amount_cents: int = Field(ge=0)
    remaining_estimate_cents: int = Field(default=0, ge=0)
    retainage_pct: float = Field(default=0.0, ge=0.0, le=20.0)
    status: str = Field(default="active", max_length=32)


class SovLineIn(BaseModel):
    line_number: int = Field(ge=1)
    description: str = Field(min_length=1, max_length=400)
    budget_cents: int = Field(ge=0)  # schema CHECK: budget_cents >= 0


def _require_full_access(user) -> None:
    if user.role not in FULL_ACCESS_ROLES:
        raise HTTPException(status_code=403, detail="Write access is limited to office roles")


def _project_out(project: Project) -> dict:
    return {"id": project.id, "name": project.name, "owner_name": project.owner_name,
            "budget_cents": project.budget_cents, "state": project.state,
            "status": project.status}


def _assert_contract_access(user, contract: Contract) -> None:
    """403 unless the user may view this contract."""
    if user.role in FULL_ACCESS_ROLES:
        return
    if contract.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your contract")


def _contract_out(contract: Contract) -> dict:
    return {
        "id": contract.id,
        "project_id": contract.project_id,
        "contract_number": contract.contract_number,
        "original_amount_cents": contract.original_amount_cents,
        "remaining_estimate_cents": contract.remaining_estimate_cents,
        "retainage_pct": contract.retainage_pct,
        "status": contract.status,
        "company": contract.user.company if contract.user else "",
        "sub_name": contract.user.name if contract.user else "",
    }


def _pay_app_out(pay_app: PayApp) -> dict:
    return {
        "id": pay_app.id,
        "contract_id": pay_app.contract_id,
        "pay_app_number": pay_app.pay_app_number,
        "period_start": pay_app.period_start,
        "period_end": pay_app.period_end,
        "status": pay_app.status,
        "is_final": pay_app.is_final,
        "company": pay_app.contract.user.company if pay_app.contract and pay_app.contract.user else "",
        "retainage_pct": pay_app.contract.retainage_pct if pay_app.contract else 0.0,
        "waivers": [
            {"waiver_type": w.waiver_type, "scope": w.scope, "received": w.received,
             "amount_cents": w.amount_cents, "executed_date": w.executed_date}
            for w in pay_app.lien_waivers
        ],
        "lines": [
            {"line_number": line.sov_line.line_number,
             "description": line.sov_line.description,
             "budget_cents": line.sov_line.budget_cents,
             "includes_change_order": line.sov_line.includes_change_order,
             "billed_to_date_cents": line.billed_to_date_cents,
             "stored_materials_cents": line.this_payment_cents}
            for line in pay_app.lines
        ],
    }


@router.get("/projects")
def list_projects(user=Depends(current_user), session: Session = Depends(get_session)) -> list:
    projects = session.query(Project).order_by(Project.id).all()
    return [_project_out(p) for p in projects]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, user=Depends(current_user),
                   session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    project = Project(**body.model_dump())
    session.add(project)
    session.commit()
    return _project_out(project)


@router.get("/projects/{project_id}")
def get_project(project_id: int, user=Depends(current_user),
                session: Session = Depends(get_session)) -> dict:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    contracts = session.query(Contract).filter_by(project_id=project.id).all()
    if user.role not in FULL_ACCESS_ROLES:
        contracts = [c for c in contracts if c.user_id == user.id]
    return {**_project_out(project),
            "contracts": [_contract_out(c) for c in contracts]}


@router.get("/projects/{project_id}/dashboard")
def project_dashboard(project_id: int, user=Depends(current_user),
                      session: Session = Depends(get_session)) -> dict:
    """Project-level financial dashboard.

    Reconciliation rules (all integer cents, matching the engine):
    - billed_to_date per SOV line = max billed_to_date across its pay apps
      (billed-to-date is cumulative, so the latest draw wins),
    - retainage_held = round(contract-billed total * retainage_pct),
    - cost_to_complete = contract value - billed to date,
    - cash_flow points = cumulative billed per pay app, ordered by period.
    Subcontractors see only their own contracts' numbers.
    """
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    contracts = session.query(Contract).filter_by(project_id=project.id).all()
    if user.role not in FULL_ACCESS_ROLES:
        contracts = [c for c in contracts if c.user_id == user.id]

    contract_value = 0
    billed_total = 0
    retainage_held = 0
    per_contract: list[dict] = []
    cash_flow: list[dict] = []
    for contract in sorted(contracts, key=lambda c: c.id):
        totals = contract_totals(session, contract)
        # Cumulative billed per SOV line: latest (max) billed_to_date wins.
        billed = billed_to_date(contract.pay_apps)
        held = _retainage_cents(billed, contract.retainage_pct)
        committed = co_totals(contract.change_orders)["committed_cents"]
        contract_value += totals["contract_value_cents"]
        billed_total += billed
        retainage_held += held
        fc = forecast(billed, committed, contract.remaining_estimate_cents,
                      totals["contract_value_cents"])
        per_contract.append({
            "contract_id": contract.id,
            "contract_number": contract.contract_number,
            "company": contract.user.company if contract.user else "",
            "contract_value_cents": totals["contract_value_cents"],
            "billed_to_date_cents": billed,
            "retainage_held_cents": held,
            "cost_to_complete_cents": totals["contract_value_cents"] - billed,
            "retainage_pct": contract.retainage_pct,
            "eac_cents": fc.eac_cents,
            "variance_cents": fc.variance_cents,
            "over_budget": fc.over_budget,
        })
        # Cash-flow points: one per pay app, ordered by period end.
        for pay_app in sorted(contract.pay_apps,
                              key=lambda p: (p.period_end or "", p.id)):
            this_period = sum(line.this_payment_cents for line in pay_app.lines)
            cash_flow.append({
                "pay_app_id": pay_app.id,
                "pay_app_number": pay_app.pay_app_number,
                "contract_number": contract.contract_number,
                "period_end": pay_app.period_end,
                "this_period_cents": this_period,
            })

    cash_flow.sort(key=lambda p: (p["period_end"], p["contract_number"],
                                  p["pay_app_number"]))
    # Cumulative billed at each point = sum over SOV lines of the max
    # billed_to_date seen up to and including that pay app. Because
    # billed_to_date is cumulative per line, the final point equals the
    # dashboard's billed_to_date_cents exactly.
    contract_by_number = {c.contract_number: c for c in contracts}
    per_line: dict[tuple[int, int], int] = {}
    for point in cash_flow:
        contract = contract_by_number[point["contract_number"]]
        pay_app = next(p for p in contract.pay_apps
                       if p.pay_app_number == point["pay_app_number"])
        for pay_line in pay_app.lines:
            key = (contract.id, pay_line.sov_line_id)
            per_line[key] = max(per_line.get(key, 0),
                                pay_line.billed_to_date_cents)
        point["cumulative_billed_cents"] = sum(per_line.values())

    return {
        "project": _project_out(project),
        "contract_value_cents": contract_value,
        "billed_to_date_cents": billed_total,
        "retainage_held_cents": retainage_held,
        "cost_to_complete_cents": contract_value - billed_total,
        "percent_billed": round(billed_total / contract_value * 100, 1)
        if contract_value else 0.0,
        "contracts": per_contract,
        "cash_flow": cash_flow,
    }


@router.put("/projects/{project_id}")
def update_project(project_id: int, body: ProjectIn, user=Depends(current_user),
                   session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    for key, value in body.model_dump().items():
        setattr(project, key, value)
    session.commit()
    return _project_out(project)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: int, user=Depends(current_user),
                   session: Session = Depends(get_session)) -> None:
    _require_full_access(user)
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    session.delete(project)
    session.commit()


@router.get("/projects/{project_id}/contracts")
def list_project_contracts(project_id: int, user=Depends(current_user),
                           session: Session = Depends(get_session)) -> list:
    contracts = session.query(Contract).filter_by(project_id=project_id).all()
    if user.role not in FULL_ACCESS_ROLES:
        contracts = [c for c in contracts if c.user_id == user.id]
    return [_contract_out(c) for c in contracts]


@router.post("/projects/{project_id}/contracts", status_code=201)
def create_contract(project_id: int, body: ContractIn, user=Depends(current_user),
                    session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    if session.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if session.query(Contract).filter_by(project_id=project_id,
                                         contract_number=body.contract_number).first():
        raise HTTPException(status_code=409, detail="Contract number already exists on this project")
    contract = Contract(project_id=project_id, user_id=user.id, **body.model_dump())
    session.add(contract)
    session.commit()
    return _contract_out(contract)


@router.get("/contracts")
def list_all_contracts(user=Depends(current_user), session: Session = Depends(get_session)) -> list:
    contracts = session.query(Contract).order_by(Contract.id).all()
    if user.role not in FULL_ACCESS_ROLES:
        contracts = [c for c in contracts if c.user_id == user.id]
    return [_contract_out(c) for c in contracts]


@router.get("/contracts/{contract_id}")
def get_contract(contract_id: int, user=Depends(current_user),
                 session: Session = Depends(get_session)) -> dict:
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    return {**_contract_out(contract), "totals": contract_totals(session, contract)}


@router.put("/contracts/{contract_id}")
def update_contract(contract_id: int, body: ContractIn, user=Depends(current_user),
                    session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    data = body.model_dump()
    if data["contract_number"] != contract.contract_number:
        clash = session.query(Contract).filter(
            Contract.project_id == contract.project_id,
            Contract.contract_number == data["contract_number"],
            Contract.id != contract.id,
        ).first()
        if clash:
            raise HTTPException(status_code=409, detail="Contract number already exists on this project")
    for key, value in data.items():
        setattr(contract, key, value)
    session.commit()
    return {**_contract_out(contract), "totals": contract_totals(session, contract)}


@router.delete("/contracts/{contract_id}", status_code=204)
def delete_contract(contract_id: int, user=Depends(current_user),
                    session: Session = Depends(get_session)) -> None:
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    session.delete(contract)
    session.commit()


# --- schedule of values ----------------------------------------------------

@router.get("/contracts/{contract_id}/sov")
def list_sov(contract_id: int, user=Depends(current_user),
             session: Session = Depends(get_session)) -> dict:
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    lines = sorted(contract.sov_lines, key=lambda l: l.line_number)
    return {
        "lines": [{"id": l.id, "line_number": l.line_number,
                   "description": l.description, "budget_cents": l.budget_cents} for l in lines],
        "totals": contract_totals(session, contract),
    }


@router.post("/contracts/{contract_id}/sov", status_code=201)
def create_sov_line(contract_id: int, body: SovLineIn, user=Depends(current_user),
                    session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    if session.query(SovLine).filter_by(contract_id=contract_id,
                                        line_number=body.line_number).first():
        raise HTTPException(status_code=409, detail=f"Line {body.line_number} already exists")
    line = SovLine(contract_id=contract_id, **body.model_dump())
    session.add(line)
    session.commit()
    return {"id": line.id, "line_number": line.line_number,
            "description": line.description, "budget_cents": line.budget_cents,
            "totals": contract_totals(session, contract)}


@router.put("/sov-lines/{line_id}")
def update_sov_line(line_id: int, body: SovLineIn, user=Depends(current_user),
                    session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    line = session.get(SovLine, line_id)
    if line is None:
        raise HTTPException(status_code=404, detail="SOV line not found")
    contract = line.contract
    if body.line_number != line.line_number:
        clash = session.query(SovLine).filter(
            SovLine.contract_id == contract.id,
            SovLine.line_number == body.line_number,
            SovLine.id != line.id,
        ).first()
        if clash:
            raise HTTPException(status_code=409, detail=f"Line {body.line_number} already exists")
    for key, value in body.model_dump().items():
        setattr(line, key, value)
    session.commit()
    return {"id": line.id, "line_number": line.line_number,
            "description": line.description, "budget_cents": line.budget_cents,
            "totals": contract_totals(session, contract)}


@router.delete("/sov-lines/{line_id}", status_code=204)
def delete_sov_line(line_id: int, user=Depends(current_user),
                    session: Session = Depends(get_session)) -> None:
    _require_full_access(user)
    line = session.get(SovLine, line_id)
    if line is None:
        raise HTTPException(status_code=404, detail="SOV line not found")
    session.delete(line)
    session.commit()


@router.get("/contracts/{contract_id}/totals")
def get_contract_totals(contract_id: int, user=Depends(current_user),
                        session: Session = Depends(get_session)) -> dict:
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    return contract_totals(session, contract)


# --- change orders and cost-to-complete forecasting ------------------------
#
# Approved COs are committed value: they raise contract value (original +
# approved COs) and feed the EAC forecast (billed + committed + remaining
# estimate). Unapproved COs are tracked but excluded until approved. A
# negative amount is a credit: it lowers contract value and the forecast.

class ChangeOrderIn(BaseModel):
    co_number: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=400)
    amount_cents: int = Field(ge=-1_000_000_000, le=1_000_000_000)  # negative = credit
    approved: bool = True


def _co_out(co: ChangeOrder) -> dict:
    return {"id": co.id, "contract_id": co.contract_id, "co_number": co.co_number,
            "description": co.description, "amount_cents": co.amount_cents,
            "approved": co.approved}


@router.get("/contracts/{contract_id}/change-orders")
def list_change_orders(contract_id: int, user=Depends(current_user),
                       session: Session = Depends(get_session)) -> dict:
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    rows = sorted(contract.change_orders, key=lambda c: c.id)
    return {"change_orders": [_co_out(c) for c in rows],
            "totals": co_totals(rows)}


@router.post("/contracts/{contract_id}/change-orders", status_code=201)
def create_change_order(contract_id: int, body: ChangeOrderIn,
                        user=Depends(current_user),
                        session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    if session.query(ChangeOrder).filter_by(contract_id=contract_id,
                                            co_number=body.co_number).first():
        raise HTTPException(status_code=409,
                            detail=f"Change order {body.co_number} already exists")
    co = ChangeOrder(contract_id=contract_id, **body.model_dump())
    session.add(co)
    session.commit()
    return _co_out(co)


@router.put("/change-orders/{co_id}")
def update_change_order(co_id: int, body: ChangeOrderIn,
                        user=Depends(current_user),
                        session: Session = Depends(get_session)) -> dict:
    co = session.get(ChangeOrder, co_id)
    if co is None:
        raise HTTPException(status_code=404, detail="Change order not found")
    _require_full_access(user)
    contract = co.contract
    if body.co_number != co.co_number:
        clash = session.query(ChangeOrder).filter(
            ChangeOrder.contract_id == contract.id,
            ChangeOrder.co_number == body.co_number,
            ChangeOrder.id != co.id,
        ).first()
        if clash:
            raise HTTPException(status_code=409,
                                detail=f"Change order {body.co_number} already exists")
    for key, value in body.model_dump().items():
        setattr(co, key, value)
    session.commit()
    return _co_out(co)


@router.post("/change-orders/{co_id}/approve")
def set_change_order_approval(co_id: int, approved: bool = True,
                              user=Depends(current_user),
                              session: Session = Depends(get_session)) -> dict:
    """Approve/unapprove a CO. Approval moves it into committed value,
    which updates contract value and the forecast immediately."""
    co = session.get(ChangeOrder, co_id)
    if co is None:
        raise HTTPException(status_code=404, detail="Change order not found")
    _require_full_access(user)
    co.approved = approved
    session.commit()
    return _co_out(co)


@router.delete("/change-orders/{co_id}", status_code=204)
def delete_change_order(co_id: int, user=Depends(current_user),
                        session: Session = Depends(get_session)) -> None:
    _require_full_access(user)
    co = session.get(ChangeOrder, co_id)
    if co is None:
        raise HTTPException(status_code=404, detail="Change order not found")
    session.delete(co)
    session.commit()


def _forecast_for(contract: Contract) -> dict:
    """EAC forecast for one contract: billed + committed + remaining."""
    billed = billed_to_date(contract.pay_apps)
    committed = co_totals(contract.change_orders)["committed_cents"]
    sov_total = sum(line.budget_cents for line in contract.sov_lines)
    contract_value = contract.original_amount_cents + committed
    data = forecast(billed, committed, contract.remaining_estimate_cents,
                    contract_value).to_dict()
    data["sov_total_cents"] = sov_total
    data["original_amount_cents"] = contract.original_amount_cents
    data["unapproved_cents"] = co_totals(contract.change_orders)["unapproved_cents"]
    return data


@router.get("/contracts/{contract_id}/forecast")
def get_forecast(contract_id: int, user=Depends(current_user),
                 session: Session = Depends(get_session)) -> dict:
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    return _forecast_for(contract)


@router.get("/pay-apps")
def list_pay_apps(user=Depends(current_user), session: Session = Depends(get_session)) -> list:
    pay_apps = session.query(PayApp).order_by(PayApp.id).all()
    if user.role not in FULL_ACCESS_ROLES:
        pay_apps = [p for p in pay_apps if p.contract.user_id == user.id]
    return [_pay_app_out(p) for p in pay_apps]


@router.get("/pay-apps/{pay_app_id}")
def get_pay_app(pay_app_id: int, user=Depends(current_user),
                session: Session = Depends(get_session)) -> dict:
    pay_app = session.get(PayApp, pay_app_id)
    if pay_app is None:
        raise HTTPException(status_code=404, detail="Pay app not found")
    _assert_contract_access(user, pay_app.contract)
    return _pay_app_out(pay_app)

# --- pay application intake: CSV/XLSX import + manual entry ---------------

class PayAppLineIn(BaseModel):
    line_number: int = Field(ge=1)
    completed_to_date_cents: int = Field(default=0, ge=0)
    stored_materials_cents: int = Field(default=0, ge=0)


class PayAppIn(BaseModel):
    pay_app_number: str = Field(min_length=1, max_length=64)
    period_start: str = Field(default="", max_length=32)
    period_end: str = Field(default="", max_length=32)
    is_final: bool = False
    lines: list[PayAppLineIn] = Field(default_factory=list)


def _upsert_pay_app(session: Session, contract: Contract, body: PayAppIn,
                    import_id: int | None = None) -> tuple[PayApp, bool]:
    """Create or update a pay app keyed on contract + app number + period.

    Returns ``(pay_app, created)``. Rows referencing unknown SOV lines raise
    HTTPException 422 so the caller can report them per row.
    """
    pay_app = session.query(PayApp).filter(
        PayApp.contract_id == contract.id,
        PayApp.pay_app_number == body.pay_app_number,
        PayApp.period_start == body.period_start,
        PayApp.period_end == body.period_end,
    ).one_or_none()
    created = pay_app is None
    if created:
        pay_app = PayApp(contract_id=contract.id, pay_app_number=body.pay_app_number,
                         period_start=body.period_start, period_end=body.period_end,
                         is_final=body.is_final, import_id=import_id)
        session.add(pay_app)
        session.flush()
    elif import_id is not None:
        pay_app.import_id = import_id
    if created or body.is_final:
        pay_app.is_final = body.is_final

    sov_by_number = {line.line_number: line.id for line in contract.sov_lines}
    seen: set[int] = set()
    for item in body.lines:
        sov_line_id = sov_by_number.get(item.line_number)
        if sov_line_id is None:
            raise HTTPException(status_code=422,
                                detail=f"unknown SOV line {item.line_number}")
        existing = session.query(PayAppLine).filter(
            PayAppLine.pay_app_id == pay_app.id,
            PayAppLine.sov_line_id == sov_line_id,
        ).one_or_none()
        if existing:
            existing.billed_to_date_cents = item.completed_to_date_cents
            existing.this_payment_cents = item.stored_materials_cents
        else:
            session.add(PayAppLine(pay_app_id=pay_app.id, sov_line_id=sov_line_id,
                                   billed_to_date_cents=item.completed_to_date_cents,
                                   this_payment_cents=item.stored_materials_cents))
        seen.add(sov_line_id)
    # Drop stale lines that are no longer in the incoming batch.
    stale = session.query(PayAppLine).filter(
        PayAppLine.pay_app_id == pay_app.id,
        PayAppLine.sov_line_id.not_in(seen or {-1}),
    ).all()
    for line in stale:
        session.delete(line)
    return pay_app, created


@router.post("/contracts/{contract_id}/pay-apps/import/preview")
def import_preview(contract_id: int, file: UploadFile = File(...),
                   user=Depends(current_user),
                   session: Session = Depends(get_session)) -> dict:
    """Parse a CSV/XLSX upload and return per-row errors without writing."""
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    try:
        preview = parse_file(file.filename or "", file.file.read())
    except ImportError_ as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    known_lines = {line.line_number for line in contract.sov_lines}
    for row in preview.rows:
        if row.ok and row.line not in known_lines:
            row.errors.append(f"unknown SOV line {row.line}")
    return preview.to_dict()


@router.post("/contracts/{contract_id}/pay-apps/import", status_code=201)
def import_pay_apps(contract_id: int, file: UploadFile = File(...),
                    user=Depends(current_user),
                    session: Session = Depends(get_session)) -> dict:
    """Idempotent CSV/XLSX import: valid rows create/update pay apps;
    malformed rows are reported with row numbers and never abort the batch.
    """
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    try:
        preview = parse_file(file.filename or "", file.file.read())
    except ImportError_ as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    sov_by_number = {line.line_number: line for line in contract.sov_lines}
    groups: dict[tuple[str, str, str], list] = {}
    errors: list[dict] = []
    for row in preview.rows:
        if not row.ok:
            errors.append({"row": row.row_number, "errors": row.errors})
            continue
        if row.line not in sov_by_number:
            errors.append({"row": row.row_number,
                           "errors": [f"unknown SOV line {row.line}"]})
            continue
        groups.setdefault((row.pay_app_number, row.period_start, row.period_end), []).append(row)

    record = Import(filename=file.filename or "upload", row_count=len(preview.rows),
                    error_count=len(errors), imported_by=user.id)
    session.add(record)
    session.flush()

    created_ids: list[int] = []
    updated_ids: list[int] = []
    for (number, start, end), rows in groups.items():
        body = PayAppIn(pay_app_number=number, period_start=start, period_end=end,
                        lines=[PayAppLineIn(line_number=r.line,
                                            completed_to_date_cents=r.completed_to_date_cents,
                                            stored_materials_cents=r.stored_materials_cents)
                               for r in rows])
        pay_app, created = _upsert_pay_app(session, contract, body, import_id=record.id)
        (created_ids if created else updated_ids).append(pay_app.id)

    session.commit()
    return {"import_id": record.id, "created": created_ids, "updated": updated_ids,
            "errors": errors, "error_count": len(errors)}


@router.post("/contracts/{contract_id}/pay-apps", status_code=201)
def create_pay_app(contract_id: int, body: PayAppIn,
                   user=Depends(current_user),
                   session: Session = Depends(get_session)) -> dict:
    """Manual entry, same idempotency key as file import."""
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    try:
        pay_app, created = _upsert_pay_app(session, contract, body)
    except HTTPException as exc:
        session.rollback()
        raise
    session.commit()
    return {"id": pay_app.id, "created": created, **_pay_app_out(pay_app)}


def _audit_snapshot(pay_app: PayApp) -> tuple[ContractSnapshot, PayAppSnapshot]:
    """Build pure-engine snapshots from ORM rows.

    Stated totals are the recomputed values (the DB stores only line
    amounts), so the total/retainage/net rules never false-positive on
    imported data; injected errors come from line-level mistakes.
    """
    contract = pay_app.contract
    contract_snap = ContractSnapshot(
        retainage_pct=contract.retainage_pct,
        change_orders=[{"co_number": co.co_number, "amount_cents": co.amount_cents,
                        "approved": co.approved} for co in contract.change_orders],
    )
    lines = [
        PayAppLineSnapshot(line_number=line.sov_line.line_number,
                           budget_cents=line.sov_line.budget_cents,
                           completed_to_date_cents=line.billed_to_date_cents,
                           stored_materials_cents=line.this_payment_cents,
                           includes_change_order=line.sov_line.includes_change_order)
        for line in pay_app.lines
    ]
    total = sum(line.completed_to_date_cents for line in lines)
    retainage = _retainage_cents(total, contract.retainage_pct)
    pay_app_snap = PayAppSnapshot(
        lines=lines, stated_total_cents=total,
        stated_retainage_cents=retainage, stated_net_due_cents=total - retainage,
    )
    return contract_snap, pay_app_snap


@router.post("/pay-apps/{pay_app_id}/audit")
def run_audit(pay_app_id: int, user=Depends(current_user),
              session: Session = Depends(get_session)) -> dict:
    """Run the rules engine over a pay app and persist its findings.

    Findings are replaced on every run so re-auditing after a fix is clean.
    """
    pay_app = session.get(PayApp, pay_app_id)
    if pay_app is None:
        raise HTTPException(status_code=404, detail="Pay app not found")
    _assert_contract_access(user, pay_app.contract)

    findings = audit_pay_app(*_audit_snapshot(pay_app))
    session.query(AuditFinding).filter(AuditFinding.pay_app_id == pay_app.id).delete()
    for f in findings:
        session.add(AuditFinding(pay_app_id=pay_app.id, code=f.rule,
                                 severity=f.severity, message=f.message,
                                 detail=f.detail, suggestion=f.suggestion))
    session.commit()
    return {"pay_app_id": pay_app.id, "findings": [f.to_dict() for f in findings]}


@router.get("/pay-apps/{pay_app_id}/findings")
def list_findings(pay_app_id: int, user=Depends(current_user),
                  session: Session = Depends(get_session)) -> list:
    pay_app = session.get(PayApp, pay_app_id)
    if pay_app is None:
        raise HTTPException(status_code=404, detail="Pay app not found")
    _assert_contract_access(user, pay_app.contract)
    rows = (session.query(AuditFinding)
            .filter(AuditFinding.pay_app_id == pay_app.id)
            .order_by(AuditFinding.id).all())
    return [{"rule": r.code, "severity": r.severity, "message": r.message,
             "detail": r.detail, "suggestion": r.suggestion} for r in rows]


# --- lien waiver compliance tracker ---------------------------------------
#
# Waivers are tracked per payment: conditional/unconditional x partial/final,
# linked to a pay app, with missing waivers flagged against configurable
# per-state rules (see app/waivers.py). Rule overrides live in app_meta as
# JSON so they survive restarts without a schema change.

RULES_OVERRIDE_KEY = "waiver_rule_overrides"


def _rule_overrides(session: Session) -> dict:
    import json

    meta = session.query(AppMeta).filter_by(key=RULES_OVERRIDE_KEY).one_or_none()
    if meta is None:
        return {}
    try:
        data = json.loads(meta.value)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _waiver_out(w: LienWaiver) -> dict:
    return {
        "id": w.id,
        "contract_id": w.contract_id,
        "pay_app_id": w.pay_app_id,
        "pay_app_number": w.pay_app.pay_app_number if w.pay_app else "",
        "waiver_type": w.waiver_type,
        "scope": w.scope,
        "state": w.state,
        "amount_cents": w.amount_cents,
        "received": w.received,
        "executed_date": w.executed_date,
    }


class LienWaiverIn(BaseModel):
    pay_app_number: str = Field(min_length=1, max_length=64)
    waiver_type: str = Field(pattern="^(conditional|unconditional)$")
    scope: str = Field(default="partial", pattern="^(partial|final)$")
    amount_cents: int = Field(default=0, ge=0)
    received: bool = False
    executed_date: str = Field(default="", max_length=32)


def _upsert_waiver(session: Session, contract: Contract, body: LienWaiverIn) -> LienWaiver:
    """Idempotent: one waiver row per (pay app, waiver type, scope)."""
    pay_app = session.query(PayApp).filter(
        PayApp.contract_id == contract.id,
        PayApp.pay_app_number == body.pay_app_number,
    ).one_or_none()
    if pay_app is None:
        raise HTTPException(status_code=422,
                            detail=f"unknown pay app {body.pay_app_number}")
    waiver = session.query(LienWaiver).filter(
        LienWaiver.contract_id == contract.id,
        LienWaiver.pay_app_id == pay_app.id,
        LienWaiver.waiver_type == body.waiver_type,
        LienWaiver.scope == body.scope,
    ).one_or_none()
    if waiver is None:
        waiver = LienWaiver(contract_id=contract.id, pay_app_id=pay_app.id)
        session.add(waiver)
    waiver.waiver_type = body.waiver_type
    waiver.scope = body.scope
    waiver.state = contract.project.state if contract.project else ""
    waiver.amount_cents = body.amount_cents
    waiver.received = body.received
    waiver.executed_date = body.executed_date
    session.commit()
    return waiver


@router.get("/contracts/{contract_id}/lien-waivers")
def list_lien_waivers(contract_id: int, user=Depends(current_user),
                      session: Session = Depends(get_session)) -> list:
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    rows = (session.query(LienWaiver)
            .filter(LienWaiver.contract_id == contract.id)
            .order_by(LienWaiver.id).all())
    return [_waiver_out(w) for w in rows]


@router.post("/contracts/{contract_id}/lien-waivers", status_code=201)
def create_lien_waiver(contract_id: int, body: LienWaiverIn,
                       user=Depends(current_user),
                       session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    return _waiver_out(_upsert_waiver(session, contract, body))


@router.put("/lien-waivers/{waiver_id}")
def update_lien_waiver(waiver_id: int, body: LienWaiverIn,
                       user=Depends(current_user),
                       session: Session = Depends(get_session)) -> dict:
    _require_full_access(user)
    waiver = session.get(LienWaiver, waiver_id)
    if waiver is None:
        raise HTTPException(status_code=404, detail="Waiver not found")
    return _waiver_out(_upsert_waiver(session, waiver.contract, body))


@router.delete("/lien-waivers/{waiver_id}", status_code=204)
def delete_lien_waiver(waiver_id: int, user=Depends(current_user),
                       session: Session = Depends(get_session)) -> None:
    _require_full_access(user)
    waiver = session.get(LienWaiver, waiver_id)
    if waiver is None:
        raise HTTPException(status_code=404, detail="Waiver not found")
    session.delete(waiver)
    session.commit()


# --- waiver CSV import -----------------------------------------------------
#
# Columns (case-insensitive): pay_app_number, waiver_type, scope, amount,
# received, executed_date. Idempotent by (pay app, waiver type, scope);
# unknown pay apps and malformed rows are reported per row and never abort.

WAIVER_CSV_COLUMNS = ("pay_app_number", "waiver_type", "scope",
                      "amount", "received", "executed_date")


def _parse_bool(text: str) -> bool | None:
    value = text.strip().lower()
    if value in ("1", "true", "yes", "y", "received"):
        return True
    if value in ("0", "false", "no", "n", ""):
        return False
    return None


def parse_waiver_csv(data: bytes) -> tuple[list[dict], list[dict]]:
    """Parse a waiver CSV into (valid_rows, row_errors). Never raises on rows."""
    import csv
    import io

    from .importer import ImportError_, _cents

    text = data.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ImportError_("file is empty")
    names = [str(h).strip().lower() for h in header]
    index = {name: i for i, name in enumerate(names)}
    missing = [c for c in WAIVER_CSV_COLUMNS if c not in index]
    if missing:
        raise ImportError_(f"missing required columns: {', '.join(missing)}")

    def cell(row, name) -> str:
        i = index.get(name)
        if i is None or i >= len(row) or row[i] is None:
            return ""
        return str(row[i]).strip()

    valid: list[dict] = []
    errors: list[dict] = []
    for offset, row in enumerate(reader):
        if not any(str(c).strip() for c in row):
            continue
        row_no = offset + 2
        row_errors: list[str] = []
        number = cell(row, "pay_app_number")
        if not number:
            row_errors.append("missing pay_app_number")
        waiver_type = cell(row, "waiver_type").lower()
        if waiver_type not in (CONDITIONAL, UNCONDITIONAL):
            row_errors.append(f"invalid waiver_type: {cell(row, 'waiver_type')!r}")
        scope = cell(row, "scope").lower() or "partial"
        if scope not in ("partial", "final"):
            row_errors.append(f"invalid scope: {scope!r}")
        amount_raw = cell(row, "amount")
        amount_cents = 0
        if amount_raw:
            try:
                amount_cents = _cents(amount_raw)
            except ValueError as exc:
                row_errors.append(str(exc))
        received = _parse_bool(cell(row, "received"))
        if received is None:
            row_errors.append(f"invalid received: {cell(row, 'received')!r}")
        if row_errors:
            errors.append({"row": row_no, "errors": row_errors})
            continue
        valid.append({"pay_app_number": number, "waiver_type": waiver_type,
                      "scope": scope, "amount_cents": amount_cents,
                      "received": bool(received),
                      "executed_date": cell(row, "executed_date")})
    return valid, errors


@router.post("/contracts/{contract_id}/lien-waivers/import", status_code=201)
def import_lien_waivers(contract_id: int, file: UploadFile = File(...),
                        user=Depends(current_user),
                        session: Session = Depends(get_session)) -> dict:
    """Idempotent CSV import of waivers, linked to pay apps by number."""
    _require_full_access(user)
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    try:
        valid, errors = parse_waiver_csv(file.file.read())
    except ImportError_ as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    known = {p.pay_app_number for p in contract.pay_apps}
    kept: list[dict] = []
    for row in valid:
        if row["pay_app_number"] not in known:
            errors.append({"row": -1, "pay_app_number": row["pay_app_number"],
                           "errors": [f"unknown pay app {row['pay_app_number']}"]})
        else:
            kept.append(row)
    for row in kept:
        _upsert_waiver(session, contract, LienWaiverIn(**row))
    return {"imported": len(kept), "errors": errors, "error_count": len(errors)}


# --- waiver rules (configurable) and waiver audit --------------------------

@router.get("/waiver-rules")
def list_waiver_rules(user=Depends(current_user),
                      session: Session = Depends(get_session)) -> dict:
    """All known state rules (base + configured overrides)."""
    overrides = apply_overrides(_rule_overrides(session))
    return {code: rule.to_dict() for code, rule in all_rules(overrides).items()}


class WaiverRuleIn(BaseModel):
    name: str = Field(default="", max_length=200)
    conditional_waiver_required: bool = True
    unconditional_final_waiver_required: bool = True
    preliminary_notice_required: bool = False
    notes: str = Field(default="", max_length=400)


@router.put("/waiver-rules/{state}")
def set_waiver_rule(state: str, body: WaiverRuleIn,
                    user=Depends(current_user),
                    session: Session = Depends(get_session)) -> dict:
    """Configure (or override) the rule for one state, persisted in app_meta."""
    _require_full_access(user)
    import json

    code = state.strip().upper()
    if not code:
        raise HTTPException(status_code=422, detail="state code is required")
    overrides = _rule_overrides(session)
    overrides[code] = body.model_dump()
    meta = session.query(AppMeta).filter_by(key=RULES_OVERRIDE_KEY).one_or_none()
    if meta is None:
        meta = AppMeta(key=RULES_OVERRIDE_KEY, value=json.dumps(overrides))
        session.add(meta)
    else:
        meta.value = json.dumps(overrides)
    session.commit()
    return body.model_dump()


def _waiver_payments(contract: Contract) -> list[PaymentSnapshot]:
    """Build payment snapshots with each pay app's waivers attached."""
    payments: list[PaymentSnapshot] = []
    for pay_app in sorted(contract.pay_apps, key=lambda p: p.id):
        amount = sum(line.this_payment_cents for line in pay_app.lines)
        waivers = [{"waiver_type": w.waiver_type, "received": w.received,
                    "amount_cents": w.amount_cents}
                   for w in pay_app.lien_waivers]
        payments.append(PaymentSnapshot(pay_app_number=pay_app.pay_app_number,
                                        is_final=pay_app.is_final,
                                        amount_cents=amount, waivers=waivers))
    return payments


@router.get("/contracts/{contract_id}/waiver-status")
def waiver_status(contract_id: int, user=Depends(current_user),
                  session: Session = Depends(get_session)) -> dict:
    """Per-payment waiver status plus findings against the project's state rule."""
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    overrides = apply_overrides(_rule_overrides(session))
    state = contract.project.state if contract.project else ""
    from .waivers import get_rule

    payments = _waiver_payments(contract)
    findings = audit_waivers(state, payments, overrides)
    return {
        "state": state,
        "rule": get_rule(state, overrides).to_dict(),
        "payments": [
            {"pay_app_number": p.pay_app_number, "is_final": p.is_final,
             "amount_cents": p.amount_cents,
             "conditional_received": p.has_received(CONDITIONAL),
             "unconditional_received": p.has_received(UNCONDITIONAL)}
            for p in payments
        ],
        "findings": [f.to_dict() for f in findings],
    }


@router.post("/contracts/{contract_id}/waiver-audit")
def run_waiver_audit(contract_id: int, user=Depends(current_user),
                     session: Session = Depends(get_session)) -> dict:
    """Run waiver rules and persist findings onto the affected pay apps.

    Findings are stored per pay app (matched by number) so the existing
    findings UI shows them alongside draw findings.
    """
    contract = session.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found")
    _assert_contract_access(user, contract)
    overrides = apply_overrides(_rule_overrides(session))
    state = contract.project.state if contract.project else ""
    payments = _waiver_payments(contract)
    findings = audit_waivers(state, payments, overrides)

    by_number = {p.pay_app_number: p for p in contract.pay_apps}
    persisted = 0
    for f in findings:
        number = f.message.split(":", 1)[0].strip()
        pay_app = by_number.get(number)
        if pay_app is None:
            continue
        # Replace only waiver-code findings for this pay app, keeping draw findings.
        waiver_codes = ("WAIVER_MISSING_CONDITIONAL",
                        "WAIVER_MISSING_UNCONDITIONAL_FINAL", "WAIVER_AMOUNT_SHORT")
        session.query(AuditFinding).filter(
            AuditFinding.pay_app_id == pay_app.id,
            AuditFinding.code.in_(waiver_codes),
        ).delete()
        session.add(AuditFinding(pay_app_id=pay_app.id, code=f.rule,
                                 severity=f.severity, message=f.message,
                                 detail=f.detail, suggestion=f.suggestion))
        persisted += 1
    session.commit()
    return {"state": state, "findings": [f.to_dict() for f in findings],
            "persisted": persisted}


# --- export, share links, hardening ----------------------------------------

def _report_summary(pay_app: PayApp) -> dict:
    """Draw context shared by CSV/PDF exports and the share payload."""
    contract = pay_app.contract
    billed = sum(line.billed_to_date_cents for line in pay_app.lines)
    held = _retainage_cents(billed, contract.retainage_pct)
    return {
        "pay_app_id": pay_app.id,
        "pay_app_number": pay_app.pay_app_number,
        "period_start": pay_app.period_start,
        "period_end": pay_app.period_end,
        "company": contract.user.company if contract.user else "",
        "contract_number": contract.contract_number,
        "billed_to_date_cents": billed,
        "retainage_held_cents": held,
        "net_due_cents": billed - held,
        "is_final": pay_app.is_final,
    }


def _findings_rows(session: Session, pay_app_id: int) -> list[dict]:
    rows = (session.query(AuditFinding)
            .filter(AuditFinding.pay_app_id == pay_app_id)
            .order_by(AuditFinding.id).all())
    return [{"rule": r.code, "severity": r.severity, "message": r.message,
             "detail": r.detail, "suggestion": r.suggestion} for r in rows]


@router.get("/pay-apps/{pay_app_id}/report.csv")
def export_report_csv(pay_app_id: int, user=Depends(current_user),
                      session: Session = Depends(get_session)):
    """CSV export of the persisted findings — same rows the UI renders."""
    from fastapi.responses import Response as RawResponse

    pay_app = session.get(PayApp, pay_app_id)
    if pay_app is None:
        raise HTTPException(status_code=404, detail="Pay app not found")
    _assert_contract_access(user, pay_app.contract)
    data = findings_csv(_report_summary(pay_app), _findings_rows(session, pay_app_id))
    filename = f"payapp-{pay_app.pay_app_number}-audit.csv".replace(" ", "_")
    return RawResponse(content=data, media_type="text/csv",
                       headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/pay-apps/{pay_app_id}/report.pdf")
def export_report_pdf(pay_app_id: int, user=Depends(current_user),
                      session: Session = Depends(get_session)):
    """PDF export of the same findings, formatted for printing/sharing."""
    from fastapi.responses import Response as RawResponse

    pay_app = session.get(PayApp, pay_app_id)
    if pay_app is None:
        raise HTTPException(status_code=404, detail="Pay app not found")
    _assert_contract_access(user, pay_app.contract)
    data = bytes(findings_pdf(_report_summary(pay_app), _findings_rows(session, pay_app_id)))
    filename = f"payapp-{pay_app.pay_app_number}-audit.pdf".replace(" ", "_")
    return RawResponse(content=data, media_type="application/pdf",
                       headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/pay-apps/{pay_app_id}/share", status_code=201)
def create_share_link(pay_app_id: int, user=Depends(current_user),
                      session: Session = Depends(get_session)) -> dict:
    """Mint a read-only share token for this pay app's audit report.

    The token is the only credential the share page needs; it expires after
    ``SHARE_TTL_HOURS`` (default 24h).
    """
    from datetime import datetime, timedelta, timezone
    import secrets as _secrets

    pay_app = session.get(PayApp, pay_app_id)
    if pay_app is None:
        raise HTTPException(status_code=404, detail="Pay app not found")
    _assert_contract_access(user, pay_app.contract)
    expires = datetime.now(timezone.utc) + timedelta(hours=SHARE_TTL_HOURS)
    link = ShareLink(token=_secrets.token_urlsafe(24),
                     pay_app_id=pay_app.id,
                     expires_at=expires.isoformat(),
                     created_by=user.id)
    session.add(link)
    session.commit()
    return {"token": link.token, "expires_at": link.expires_at,
            "path": f"/share/{link.token}"}


@router.get("/share/{token}")
def get_shared_report(token: str, session: Session = Depends(get_session)) -> dict:
    """Public, read-only view of one shared pay app report. No auth needed."""
    from datetime import datetime, timezone

    link = session.query(ShareLink).filter_by(token=token).one_or_none()
    if link is None:
        raise HTTPException(status_code=404, detail="Share link not found")
    expires = datetime.fromisoformat(link.expires_at)
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="Share link expired")
    pay_app = session.get(PayApp, link.pay_app_id)
    if pay_app is None:
        raise HTTPException(status_code=404, detail="Pay app not found")
    return {"pay_app": _report_summary(pay_app),
            "lines": [{"line_number": l.sov_line.line_number,
                       "description": l.sov_line.description,
                       "budget_cents": l.sov_line.budget_cents,
                       "billed_to_date_cents": l.billed_to_date_cents}
                      for l in pay_app.lines],
            "findings": _findings_rows(session, pay_app.id),
            "expires_at": link.expires_at}

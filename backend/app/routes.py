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

from .auth import current_user
from .db import get_session
from .models import ChangeOrder, Contract, PayApp, Project, SovLine
from .security import FULL_ACCESS_ROLES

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
    status: str = Field(default="active", max_length=32)


class ContractIn(BaseModel):
    contract_number: str = Field(min_length=1, max_length=64)
    original_amount_cents: int = Field(ge=0)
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
            "budget_cents": project.budget_cents, "status": project.status}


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
        "company": pay_app.contract.user.company if pay_app.contract and pay_app.contract.user else "",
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
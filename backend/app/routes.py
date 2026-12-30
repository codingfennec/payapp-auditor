"""Protected domain routes with role-based access control.

Subcontractors may only see their OWN contracts and pay apps (403 on anyone
else's); owner/pm/accountant/auditor see everything.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .auth import current_user
from .db import get_session
from .models import Contract, PayApp, Project
from .security import FULL_ACCESS_ROLES

router = APIRouter(prefix="/api", tags=["domain"])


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
    return [{"id": p.id, "name": p.name, "owner_name": p.owner_name,
             "budget_cents": p.budget_cents, "status": p.status} for p in projects]


@router.get("/projects/{project_id}/contracts")
def list_project_contracts(project_id: int, user=Depends(current_user),
                           session: Session = Depends(get_session)) -> list:
    contracts = session.query(Contract).filter_by(project_id=project_id).all()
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
    return _contract_out(contract)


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
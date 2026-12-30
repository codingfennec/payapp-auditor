"""Auth endpoints: register, login, and current-user lookup."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from .db import get_session
from .models import User
from .security import (
    MIN_PASSWORD_LENGTH,
    ROLES,
    ROLE_ACCOUNTANT,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=200)
    role: str = ROLE_ACCOUNTANT
    company: str = Field(default="", max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    role: str
    company: str


def _user_out(user: User) -> UserOut:
    return UserOut(id=user.id, name=user.name, email=user.email,
                   role=user.role, company=user.company)


def current_user(authorization: str | None = Header(default=None),
                 session: Session = Depends(get_session)) -> User:
    """Resolve the bearer token to a User; 401 on missing/invalid/expired."""
    token = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not token:
        raise HTTPException(status_code=401, detail="Missing authentication")
    payload = decode_token(token)
    if payload is None:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    user = session.get(User, payload["sub"])
    if user is None:
        raise HTTPException(status_code=401, detail="Unknown user")
    return user


@router.post("/register", status_code=201)
def register(body: RegisterIn, session: Session = Depends(get_session)) -> dict:
    if body.role not in ROLES:
        raise HTTPException(status_code=400, detail=f"role must be one of {ROLES}")
    if session.query(User).filter_by(email=body.email).first():
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(name=body.name, email=body.email,
                password_hash=hash_password(body.password),
                role=body.role, company=body.company)
    session.add(user)
    session.commit()
    return {"user": _user_out(user).model_dump()}


@router.post("/login")
def login(body: LoginIn, session: Session = Depends(get_session)) -> dict:
    user = session.query(User).filter_by(email=body.email).first()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": create_token(user.id, user.role), "user": _user_out(user).model_dump()}


@router.get("/me")
def me(user: User = Depends(current_user)) -> dict:
    return {"user": _user_out(user).model_dump()}
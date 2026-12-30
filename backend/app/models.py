"""ORM models mirroring the migration schema.

Convention: all money columns are ``Integer`` cents (``*_cents``). Never use
REAL/FLOAT for money — cents accuracy is a hard requirement.
"""
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AppMeta(Base):
    __tablename__ = "app_meta"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(32), default="auditor")
    company: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    owner_name: Mapped[str] = mapped_column(String(200), default="")
    budget_cents: Mapped[int] = mapped_column(Integer, default=0)
    state: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    contracts: Mapped[list["Contract"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class Contract(Base):
    __tablename__ = "contracts"
    __table_args__ = (UniqueConstraint("project_id", "contract_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    contract_number: Mapped[str] = mapped_column(String(64))
    original_amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    remaining_estimate_cents: Mapped[int] = mapped_column(Integer, default=0)
    retainage_pct: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(32), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    project: Mapped[Project] = relationship(back_populates="contracts")
    user: Mapped[User] = relationship()
    sov_lines: Mapped[list["SovLine"]] = relationship(
        back_populates="contract", cascade="all, delete-orphan"
    )
    change_orders: Mapped[list["ChangeOrder"]] = relationship(
        back_populates="contract", cascade="all, delete-orphan"
    )
    pay_apps: Mapped[list["PayApp"]] = relationship(
        back_populates="contract", cascade="all, delete-orphan"
    )
    lien_waivers: Mapped[list["LienWaiver"]] = relationship(
        back_populates="contract", cascade="all, delete-orphan"
    )


class SovLine(Base):
    __tablename__ = "sov_lines"
    __table_args__ = (UniqueConstraint("contract_id", "line_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"))
    line_number: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(String(400))
    budget_cents: Mapped[int] = mapped_column(Integer)
    includes_change_order: Mapped[bool] = mapped_column(Boolean, default=False)

    contract: Mapped[Contract] = relationship(back_populates="sov_lines")


class ChangeOrder(Base):
    __tablename__ = "change_orders"
    __table_args__ = (UniqueConstraint("contract_id", "co_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"))
    co_number: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(400), default="")
    amount_cents: Mapped[int] = mapped_column(Integer)
    approved: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    contract: Mapped[Contract] = relationship(back_populates="change_orders")


class Import(Base):
    __tablename__ = "imports"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(400))
    format: Mapped[str] = mapped_column(String(16), default="csv")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    imported_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class PayApp(Base):
    __tablename__ = "pay_apps"
    __table_args__ = (UniqueConstraint("contract_id", "pay_app_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"))
    pay_app_number: Mapped[str] = mapped_column(String(64))
    period_start: Mapped[str] = mapped_column(String(32), default="")
    period_end: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(32), default="imported")
    is_final: Mapped[bool] = mapped_column(Boolean, default=False)
    import_id: Mapped[int | None] = mapped_column(ForeignKey("imports.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    contract: Mapped[Contract] = relationship(back_populates="pay_apps")
    import_record: Mapped[Import | None] = relationship()
    lien_waivers: Mapped[list["LienWaiver"]] = relationship(
        back_populates="pay_app", cascade="all, delete-orphan"
    )
    lines: Mapped[list["PayAppLine"]] = relationship(
        back_populates="pay_app", cascade="all, delete-orphan"
    )
    findings: Mapped[list["AuditFinding"]] = relationship(
        back_populates="pay_app", cascade="all, delete-orphan"
    )
    share_links: Mapped[list["ShareLink"]] = relationship(
        cascade="all, delete-orphan"
    )


class PayAppLine(Base):
    __tablename__ = "pay_app_lines"
    __table_args__ = (UniqueConstraint("pay_app_id", "sov_line_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    pay_app_id: Mapped[int] = mapped_column(ForeignKey("pay_apps.id", ondelete="CASCADE"))
    sov_line_id: Mapped[int] = mapped_column(ForeignKey("sov_lines.id", ondelete="RESTRICT"))
    billed_to_date_cents: Mapped[int] = mapped_column(Integer, default=0)
    this_payment_cents: Mapped[int] = mapped_column(Integer, default=0)

    pay_app: Mapped[PayApp] = relationship(back_populates="lines")
    sov_line: Mapped[SovLine] = relationship()


class LienWaiver(Base):
    __tablename__ = "lien_waivers"

    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"))
    pay_app_id: Mapped[int | None] = mapped_column(ForeignKey("pay_apps.id", ondelete="CASCADE"))
    waiver_type: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(16), default="partial")
    state: Mapped[str] = mapped_column(String(64), default="")
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    received: Mapped[bool] = mapped_column(Boolean, default=False)
    executed_date: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    contract: Mapped[Contract] = relationship(back_populates="lien_waivers")
    pay_app: Mapped[PayApp | None] = relationship()


class ShareLink(Base):
    """Read-only share token for one pay app's audit report.

    Tokens are unguessable (``secrets.token_urlsafe``) and expire; the share
    endpoint needs no session, so the token itself is the credential.
    """

    __tablename__ = "share_links"
    __table_args__ = (UniqueConstraint("token"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    pay_app_id: Mapped[int] = mapped_column(ForeignKey("pay_apps.id", ondelete="CASCADE"))
    expires_at: Mapped[str] = mapped_column(String(40))  # ISO-8601 UTC
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now
    )


class AuditFinding(Base):
    __tablename__ = "audit_findings"

    id: Mapped[int] = mapped_column(primary_key=True)
    pay_app_id: Mapped[int] = mapped_column(ForeignKey("pay_apps.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16), default="warn")
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text, default="")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    pay_app: Mapped[PayApp] = relationship(back_populates="findings")
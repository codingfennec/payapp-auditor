"""Audit engine v1 — pure rules for subcontractor draw review.

The engine is **pure**: it takes plain dataclass snapshots (no database, no
ORM, no side effects) and returns a list of ``Finding`` objects. Callers
(persisting findings via the API, tests, CLI) decide what to do with them.

Money is always integer cents; retainage is rounded half-up to cents, which
matches the convention used by the importer and seed data.

Rules and their rationale
-------------------------
``NEGATIVE_AMOUNT`` (error)
    A negative completed-to-date, stored-materials, or prior-payment figure
    means either a data-entry error or an unreviewed credit. Credits change
    the draw arithmetic and must be surfaced before any payment is approved.

``LINE_OVER_BILLED`` (error)
    Cumulative billing on a SOV line may never exceed that line's scheduled
    value. Anything beyond the budget is overbilling: there is no contract
    basis for the excess, and it compounds across pay apps if unnoticed.

``TOTAL_MISMATCH`` (error)
    The pay app's stated total must equal the sum of its line completed
    amounts. A mismatch means an arithmetic error or dropped/duplicated rows
    — the single most common pay app mistake.

``RETAINAGE_MISMATCH`` (error)
    Retainage is contractually a fixed percentage of work billed. If the
    stated retainage differs from ``round(total * pct / 100)`` the sub is
    either withholding too much or too little relative to the contract.

``NET_DUE_MISMATCH`` (error)
    Net due = total − retainage. Any deviation means the draw form's own
    arithmetic is wrong, regardless of which component is at fault.

``CO_DOUBLE_COUNT`` (error)
    A change order must be counted exactly once. Two failure modes: the same
    CO number recorded twice in the change-order ledger, or a CO amount that
    is already baked into a SOV line's budget *and* carried again in the CO
    ledger. Both inflate contract value and draw limits.

``MATERIAL_DOUBLE_BILL`` (warn)
    Stored materials are billed before installation, against value that will
    later be billed again as installed work. Billing stored materials on a
    line already completed to (or beyond) its budget double-bills the same
    value. Warn rather than error because legitimate cases exist (materials
    staged on a line whose budget covers both), so a human must confirm.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Finding:
    """One audit finding: rule id, severity, explanation, suggested fix."""

    rule: str
    severity: str  # "info" | "warn" | "error"
    message: str
    detail: str = ""
    suggestion: str = ""  # actionable next step for the reviewer

    def to_dict(self) -> dict:
        return {"rule": self.rule, "severity": self.severity,
                "message": self.message, "detail": self.detail,
                "suggestion": self.suggestion}


@dataclass
class ContractSnapshot:
    retainage_pct: float = 0.0
    change_orders: list[dict] = field(default_factory=list)
    # each: {"co_number": str, "amount_cents": int, "approved": bool}


@dataclass
class PayAppLineSnapshot:
    line_number: int
    budget_cents: int              # SOV line budget the line bills against
    completed_to_date_cents: int
    stored_materials_cents: int = 0
    includes_change_order: bool = False  # SOV budget already contains a CO


@dataclass
class PayAppSnapshot:
    lines: list[PayAppLineSnapshot] = field(default_factory=list)
    # Optional stated values from the draw form. When present they are
    # checked against the recomputed values; when None the rule is skipped
    # (e.g. DB-sourced pay apps store only recomputed totals).
    stated_total_cents: int | None = None
    stated_retainage_cents: int | None = None
    stated_net_due_cents: int | None = None


def _retainage_cents(total_cents: int, pct: float) -> int:
    """Retainage in cents, rounded half-up (matches importer convention)."""
    from decimal import Decimal, ROUND_HALF_UP

    d = Decimal(total_cents) * Decimal(str(pct)) / Decimal(100)
    return int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def audit_pay_app(contract: ContractSnapshot,
                  pay_app: PayAppSnapshot) -> list[Finding]:
    """Run all rules against one pay app. Pure: returns findings, changes nothing.

    A clean pay app yields an empty list.
    """
    findings: list[Finding] = []
    total = sum(line.completed_to_date_cents for line in pay_app.lines)
    expected_retainage = _retainage_cents(total, contract.retainage_pct)

    # NEGATIVE_AMOUNT — negative figures are data errors or unreviewed credits.
    for line in pay_app.lines:
        for label, value in (("completed to date", line.completed_to_date_cents),
                             ("stored materials", line.stored_materials_cents)):
            if value < 0:
                findings.append(Finding(
                    "NEGATIVE_AMOUNT", "error",
                    f"Line {line.line_number}: negative {label} "
                    f"({value} cents).",
                    "Negative billing figures indicate a credit or data-entry "
                    "error; review before approving the draw.",
                    "Correct the figure, or record the credit as a separate "
                    "change order and re-import the pay app."))

    # LINE_OVER_BILLED — cumulative billing may not exceed the SOV budget.
    for line in pay_app.lines:
        if line.completed_to_date_cents > line.budget_cents:
            excess = line.completed_to_date_cents - line.budget_cents
            findings.append(Finding(
                "LINE_OVER_BILLED", "error",
                f"Line {line.line_number}: billed {line.completed_to_date_cents} "
                f"cents against a {line.budget_cents} cent budget "
                f"(over by {excess} cents).",
                "Cumulative billing exceeds the schedule-of-values line "
                "budget; the excess has no contract basis.",
                "Reduce the billed amount to the line budget, or raise the "
                "SOV line budget via an approved change order."))

    # TOTAL_MISMATCH — stated total vs sum of lines.
    if pay_app.stated_total_cents is not None and pay_app.stated_total_cents != total:
        findings.append(Finding(
            "TOTAL_MISMATCH", "error",
            f"Stated total {pay_app.stated_total_cents} cents does not equal "
            f"the sum of line amounts ({total} cents).",
            "The draw form's total must equal the sum of its lines; a "
            "mismatch means an arithmetic error or dropped rows.",
            "Recompute the total as the sum of the line amounts and "
            "resubmit the draw form."))

    # RETAINAGE_MISMATCH — stated retainage vs contract percentage.
    if pay_app.stated_retainage_cents is not None:
        if pay_app.stated_retainage_cents != expected_retainage:
            findings.append(Finding(
                "RETAINAGE_MISMATCH", "error",
                f"Stated retainage {pay_app.stated_retainage_cents} cents "
                f"does not equal {contract.retainage_pct}% of the billed "
                f"total ({expected_retainage} cents).",
                "Retainage is a fixed contract percentage of work billed; "
                "any deviation misstates the withheld amount.",
                f"Set retainage to {contract.retainage_pct}% of the billed "
                "total, per the contract."))

    # NET_DUE_MISMATCH — net due = total − retainage.
    if pay_app.stated_net_due_cents is not None:
        expected_net = total - expected_retainage
        if pay_app.stated_net_due_cents != expected_net:
            findings.append(Finding(
                "NET_DUE_MISMATCH", "error",
                f"Stated net due {pay_app.stated_net_due_cents} cents does "
                f"not equal total minus retainage ({expected_net} cents).",
                "Net due must equal total minus retainage; the draw form's "
                "arithmetic is inconsistent.",
                "Set net due to total minus retainage and recheck the draw "
                "form's arithmetic."))

    # CO_DOUBLE_COUNT — a change order counted more than once.
    seen_co: set[str] = set()
    for co in contract.change_orders:
        number = str(co.get("co_number", ""))
        if number and number in seen_co:
            findings.append(Finding(
                "CO_DOUBLE_COUNT", "error",
                f"Change order {number} appears more than once in the "
                "change-order ledger.",
                "Duplicate change order records double-count the amount "
                "against the contract value.",
                "Delete the duplicate ledger entry so each change order is "
                "counted exactly once."))
        seen_co.add(number)
    co_total = sum(int(co.get("amount_cents", 0))
                   for co in contract.change_orders if co.get("approved", True))
    for line in pay_app.lines:
        if line.includes_change_order:
            findings.append(Finding(
                "CO_DOUBLE_COUNT", "error",
                f"Line {line.line_number}: SOV budget already includes a "
                f"change order, and {co_total} cents of change orders are "
                "carried separately.",
                "Counting a change order in both the SOV budget and the "
                "change-order ledger inflates contract value and draw limits.",
                "Remove the change order from the SOV budget (or from the "
                "ledger) so it is counted exactly once."))

    # MATERIAL_DOUBLE_BILL — stored materials on a fully billed line.
    for line in pay_app.lines:
        if line.stored_materials_cents > 0 and line.completed_to_date_cents >= line.budget_cents:
            findings.append(Finding(
                "MATERIAL_DOUBLE_BILL", "warn",
                f"Line {line.line_number}: {line.stored_materials_cents} cents "
                "of stored materials billed on a line already completed to "
                "budget.",
                "Stored materials are billed before installation; billing "
                "them on a fully billed line double-bills the same value. "
                "Confirm the materials are not also billed as installed work.",
                "Defer the material billing until the line has remaining "
                "budget, or confirm the materials are not billed twice."))

    return findings

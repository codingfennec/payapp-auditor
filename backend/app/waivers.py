"""Lien waiver compliance rules — pure state logic, no database.

A waiver tracker has two jobs:

1. Track conditional/unconditional and partial/final waivers per payment and
   link them to pay apps (the routes layer does the persistence).
2. Flag missing waivers using **configurable per-state rules**.

State rules encoded here (override-able at runtime via ``apply_overrides``):

- ``conditional_waiver_required`` — every progress payment should be backed by
  a *conditional* waiver (received with the draw, before payment clears).
- ``unconditional_final_waiver_required`` — the *final* payment must carry a
  received *unconditional* waiver; paying the final draw without one leaves
  lien rights alive against the owner.
- ``preliminary_notice_required`` — informational flag for states whose lien
  law conditions subcontractor rights on a timely preliminary notice.

Rules are pure dataclasses; ``audit_waivers`` is a pure function returning
``Finding`` objects (same shape as the audit engine).

Severity convention: a missing unconditional waiver on the final payment is
an **error** (high severity) — it is the one gap that preserves lien rights
past final payment. Missing conditional waivers on progress payments are
**warn**: they are recoverable before the check clears.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .audit import Finding

CONDITIONAL = "conditional"
UNCONDITIONAL = "unconditional"


@dataclass(frozen=True)
class StateRule:
    """Configurable lien-waiver requirements for one state."""

    name: str
    conditional_waiver_required: bool = True
    unconditional_final_waiver_required: bool = True
    preliminary_notice_required: bool = False
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "conditional_waiver_required": self.conditional_waiver_required,
            "unconditional_final_waiver_required": self.unconditional_final_waiver_required,
            "preliminary_notice_required": self.preliminary_notice_required,
            "notes": self.notes,
        }


# Baseline rules for supported states. States not listed fall back to the
# conservative default (both waiver types required) via ``get_rule``.
BASE_RULES: dict[str, StateRule] = {
    "CA": StateRule(
        "California",
        conditional_waiver_required=True,
        unconditional_final_waiver_required=True,
        preliminary_notice_required=True,
        notes="CA Civil Code §8132 forms; preliminary notice per §8200–8206.",
    ),
    "TX": StateRule(
        "Texas",
        conditional_waiver_required=True,
        unconditional_final_waiver_required=True,
        preliminary_notice_required=False,
        notes="TX Property Code Ch. 53; statutory waiver forms.",
    ),
    "NV": StateRule(
        "Nevada",
        conditional_waiver_required=True,
        unconditional_final_waiver_required=True,
        preliminary_notice_required=True,
        notes="NV NRS 108; notice of double retention / preliminary notice duties.",
    ),
    "FL": StateRule(
        "Florida",
        conditional_waiver_required=True,
        unconditional_final_waiver_required=True,
        preliminary_notice_required=False,
        notes="FL Statute 713; notice to owner for construction liens.",
    ),
    "AZ": StateRule(
        "Arizona",
        conditional_waiver_required=True,
        unconditional_final_waiver_required=False,
        preliminary_notice_required=True,
        notes="AZ ARS §32-1605; preliminary 20-day notice required.",
    ),
}

DEFAULT_RULE = StateRule(
    "Default (conservative)",
    conditional_waiver_required=True,
    unconditional_final_waiver_required=True,
    notes="State not explicitly encoded: require both waiver types.",
)


def get_rule(state: str, overrides: dict[str, StateRule] | None = None) -> StateRule:
    """Resolve the rule for ``state``: override > base rule > conservative default."""
    key = (state or "").strip().upper()
    if overrides and key in overrides:
        return overrides[key]
    return BASE_RULES.get(key, DEFAULT_RULE)


def apply_overrides(raw: dict[str, dict] | None) -> dict[str, StateRule]:
    """Build a rule-override map from plain dicts (e.g. stored in app_meta JSON)."""
    rules: dict[str, StateRule] = {}
    for key, data in (raw or {}).items():
        if not isinstance(data, dict):
            continue
        rules[str(key).strip().upper()] = StateRule(
            name=str(data.get("name", key)),
            conditional_waiver_required=bool(data.get("conditional_waiver_required", True)),
            unconditional_final_waiver_required=bool(
                data.get("unconditional_final_waiver_required", True)),
            preliminary_notice_required=bool(data.get("preliminary_notice_required", False)),
            notes=str(data.get("notes", "")),
        )
    return rules


def all_rules(overrides: dict[str, StateRule] | None = None) -> dict[str, StateRule]:
    """Every known rule (base + overrides), for the UI rules reference."""
    merged = dict(BASE_RULES)
    merged.update(overrides or {})
    return merged


@dataclass
class PaymentSnapshot:
    """One payment (pay app) as seen by the waiver tracker."""

    pay_app_number: str
    is_final: bool = False
    amount_cents: int = 0
    waivers: list[dict] = field(default_factory=list)
    # each: {"waiver_type": "conditional"|"unconditional", "received": bool,
    #        "amount_cents": int}

    def has_received(self, waiver_type: str) -> bool:
        return any(w.get("waiver_type") == waiver_type and w.get("received")
                   for w in self.waivers)

    def amount_for(self, waiver_type: str) -> int | None:
        for w in self.waivers:
            if w.get("waiver_type") == waiver_type:
                return int(w.get("amount_cents", 0))
        return None


def audit_waivers(state: str, payments: list[PaymentSnapshot],
                 overrides: dict[str, StateRule] | None = None) -> list[Finding]:
    """Run waiver rules over a contract's payments. Pure: returns findings.

    A fully waived contract yields an empty list.
    """
    rule = get_rule(state, overrides)
    findings: list[Finding] = []

    for pay in payments:
        # Missing conditional waiver on progress (non-final) payments.
        if rule.conditional_waiver_required and not pay.is_final \
                and not pay.has_received(CONDITIONAL):
            findings.append(Finding(
                "WAIVER_MISSING_CONDITIONAL", "warn",
                f"{pay.pay_app_number}: no received conditional waiver.",
                "Conditional waivers accompany each progress payment and are "
                "effective only when payment clears; a gap means the sub may "
                "keep lien rights until the check clears."))

        # Missing unconditional waiver on the FINAL payment — high severity.
        if pay.is_final and rule.unconditional_final_waiver_required \
                and not pay.has_received(UNCONDITIONAL):
            findings.append(Finding(
                "WAIVER_MISSING_UNCONDITIONAL_FINAL", "error",
                f"{pay.pay_app_number}: final payment lacks a received "
                "unconditional waiver.",
                "Paying the final draw without an unconditional waiver leaves "
                "lien rights alive against the owner; obtain the waiver before "
                "or with final payment."))

        # Waiver amount should cover the payment it backs.
        for waiver_type in (CONDITIONAL, UNCONDITIONAL):
            amount = pay.amount_for(waiver_type)
            if amount is None or amount <= 0:
                continue
            if pay.amount_cents > 0 and amount < pay.amount_cents:
                findings.append(Finding(
                    "WAIVER_AMOUNT_SHORT", "warn",
                    f"{pay.pay_app_number}: {waiver_type} waiver for "
                    f"{amount} cents is short of the {pay.amount_cents} cent "
                    "payment.",
                    "A waiver covering less than the payment leaves the "
                    "difference exposed to lien claims."))

    return findings

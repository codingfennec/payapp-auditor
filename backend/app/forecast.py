"""Cost-to-complete / EAC forecasting — pure functions, no DB access.

Definitions (all integer cents):

- billed_to_date: cumulative billed across all pay apps (per-SOV-line max).
- committed: approved change orders — work the contract has committed to
  beyond the original amount.
- remaining_estimate: the estimator's "work remaining" figure stored on the
  contract (``remaining_estimate_cents``).
- EAC (estimate at completion) = billed + committed + remaining.
- contract value = original amount + approved change orders.
- variance = EAC - contract value. The forecast is *over budget* when the
  variance is positive, which is what the variance alert flags.

A negative change order (a credit) simply reduces committed, and therefore
the EAC and the variance.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Forecast:
    billed_to_date_cents: int
    committed_cents: int
    remaining_estimate_cents: int
    contract_value_cents: int
    eac_cents: int
    variance_cents: int
    over_budget: bool

    def to_dict(self) -> dict:
        return {
            "billed_to_date_cents": self.billed_to_date_cents,
            "committed_cents": self.committed_cents,
            "remaining_estimate_cents": self.remaining_estimate_cents,
            "contract_value_cents": self.contract_value_cents,
            "eac_cents": self.eac_cents,
            "variance_cents": self.variance_cents,
            "over_budget": self.over_budget,
        }


def forecast(billed_to_date_cents: int, committed_cents: int,
            remaining_estimate_cents: int, contract_value_cents: int) -> Forecast:
    """Compute the EAC forecast and its variance against contract value."""
    eac = billed_to_date_cents + committed_cents + remaining_estimate_cents
    variance = eac - contract_value_cents
    return Forecast(
        billed_to_date_cents=billed_to_date_cents,
        committed_cents=committed_cents,
        remaining_estimate_cents=remaining_estimate_cents,
        contract_value_cents=contract_value_cents,
        eac_cents=eac,
        variance_cents=variance,
        over_budget=variance > 0,
    )


def billed_to_date(pay_apps: list) -> int:
    """Cumulative billed: per SOV line take the latest (max) billed_to_date,
    then sum. Mirrors the dashboard's rule so forecasts and dashboards agree.
    """
    per_line: dict[int, int] = {}
    for pay_app in pay_apps:
        for line in pay_app.lines:
            if line.billed_to_date_cents > per_line.get(line.sov_line_id, 0):
                per_line[line.sov_line_id] = line.billed_to_date_cents
    return sum(per_line.values())


def co_totals(change_orders: list) -> dict:
    """Split change orders into approved (committed) and unapproved buckets."""
    committed = sum(co.amount_cents for co in change_orders if co.approved)
    pending = sum(co.amount_cents for co in change_orders if not co.approved)
    return {"committed_cents": committed, "unapproved_cents": pending}

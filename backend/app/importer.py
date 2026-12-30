"""Pay application intake: CSV/XLSX parsing, validation, and idempotent import.

The import file is a flat table; each data row is one SOV line of a pay
application. Rows are grouped by ``(pay_app_number, period_start, period_end)``
so that re-importing the same file updates the existing pay app instead of
duplicating it (idempotency key = contract + app number + period).

Expected columns (case-insensitive, extra columns ignored):
    pay_app_number, period_start, period_end,
    line, description, scheduled_value, completed_to_date,
    stored_materials, change_order

Money columns are dollar strings ("1234.56", "$1,234.56"); they are converted
to integer cents. Malformed rows are reported with their 1-based row number
and skipped — they never abort the batch.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable

REQUIRED_COLUMNS = ("pay_app_number", "period_start", "period_end",
                    "line", "description", "scheduled_value",
                    "completed_to_date", "stored_materials")
MONEY_COLUMNS = ("scheduled_value", "completed_to_date", "stored_materials",
                 "change_order")
_MONEY_RE = re.compile(r"^\$?\s*(-?[\d,]*\.?\d+)\s*$")


class ImportError_(ValueError):
    """Raised for file-level problems (bad format, missing columns)."""


def _cents(value: str) -> int:
    """Convert a dollar string to integer cents, half-up. Raises ValueError."""
    m = _MONEY_RE.match(value.strip())
    if not m:
        raise ValueError(f"not a dollar amount: {value!r}")
    d = Decimal(m.group(1).replace(",", ""))
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass
class Row:
    row_number: int                      # 1-based data row (header is row 1)
    pay_app_number: str
    period_start: str
    period_end: str
    line: int
    description: str
    scheduled_value_cents: int = 0
    completed_to_date_cents: int = 0
    stored_materials_cents: int = 0
    change_order: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class Preview:
    rows: list[Row] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(len(r.errors) for r in self.rows)

    def to_dict(self) -> dict:
        return {
            "rows": [
                {
                    "row_number": r.row_number,
                    "pay_app_number": r.pay_app_number,
                    "period_start": r.period_start,
                    "period_end": r.period_end,
                    "line": r.line,
                    "description": r.description,
                    "scheduled_value_cents": r.scheduled_value_cents,
                    "completed_to_date_cents": r.completed_to_date_cents,
                    "stored_materials_cents": r.stored_materials_cents,
                    "change_order": r.change_order,
                    "errors": r.errors,
                    "ok": r.ok,
                }
                for r in self.rows
            ],
            "error_count": self.error_count,
        }


def _normalize_header(header: Iterable[str]) -> dict[str, int]:
    """Map lowercase column names to their index; fail if required missing."""
    names = [str(h).strip().lower() for h in header]
    index = {name: i for i, name in enumerate(names)}
    missing = [c for c in REQUIRED_COLUMNS if c not in index]
    if missing:
        raise ImportError_(f"missing required columns: {', '.join(missing)}")
    return index


def _cell(row: list, index: dict, name: str) -> str:
    i = index.get(name)
    if i is None or i >= len(row) or row[i] is None:
        return ""
    return str(row[i]).strip()


def _parse_row(row_number: int, row: list, index: dict) -> Row:
    raw_line = _cell(row, index, "line")
    try:
        line = int(raw_line)
    except (ValueError, TypeError):
        line = 0
    r = Row(
        row_number=row_number,
        pay_app_number=_cell(row, index, "pay_app_number"),
        period_start=_cell(row, index, "period_start"),
        period_end=_cell(row, index, "period_end"),
        line=line,
        description=_cell(row, index, "description"),
    )
    # line number
    if r.line < 1:
        r.errors.append(f"invalid line number: {raw_line!r}")

    for name in MONEY_COLUMNS:
        raw = _cell(row, index, name)
        if name == "change_order":
            r.change_order = raw  # optional column
            continue
        if not raw:
            r.errors.append(f"missing {name}")
            continue
        try:
            value = _cents(raw)
        except ValueError as exc:
            r.errors.append(str(exc))
            continue
        if value < 0:
            r.errors.append(f"negative {name}: {raw}")
            continue
        if name == "scheduled_value":
            r.scheduled_value_cents = value
        elif name == "completed_to_date":
            r.completed_to_date_cents = value
        elif name == "stored_materials":
            r.stored_materials_cents = value
        else:
            r.change_order = raw

    if not r.pay_app_number:
        r.errors.append("missing pay_app_number")
    if not r.period_start or not r.period_end:
        r.errors.append("missing period_start/period_end")
    return r


def parse_csv(data: bytes) -> Preview:
    text = data.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ImportError_("file is empty")
    index = _normalize_header(header)
    preview = Preview()
    for offset, row in enumerate(reader):
        if not any(str(c).strip() for c in row):
            continue  # skip blank lines
        preview.rows.append(_parse_row(offset + 2, row, index))
    if not preview.rows:
        raise ImportError_("file contains no data rows")
    return preview


def parse_xlsx(data: bytes) -> Preview:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ImportError_("file is empty")
    header = ["" if c is None else str(c) for c in rows[0]]
    index = _normalize_header(header)
    preview = Preview()
    for offset, row in enumerate(rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        # openpyxl returns numbers as int/float; format money-ish cells.
        cells = []
        for c in row:
            if isinstance(c, float) and c.is_integer():
                cells.append(str(int(c)))
            elif c is None:
                cells.append("")
            else:
                cells.append(str(c))
        preview.rows.append(_parse_row(offset, cells, index))
    if not preview.rows:
        raise ImportError_("file contains no data rows")
    return preview


def parse_file(filename: str, data: bytes) -> Preview:
    """Dispatch on file extension (csv default); raises ImportError_."""
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        return parse_xlsx(data)
    if name.endswith(".csv"):
        return parse_csv(data)
    raise ImportError_("unsupported file type: expected .csv or .xlsx")
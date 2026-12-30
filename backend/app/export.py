"""Audit report export: CSV and PDF built from the same finding rows.

Both formats are generated from the exact rows the SPA renders
(``GET /api/pay-apps/{id}/findings``), so an exported report always matches
the on-screen findings. Money is rendered as dollars from integer cents.
"""
from __future__ import annotations

import csv
import io

FINDING_COLUMNS = ("rule", "severity", "message", "detail", "suggestion")


def dollars(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100}.{cents % 100:02d}"


def findings_csv(pay_app: dict, findings: list[dict]) -> str:
    """CSV export: comment header with draw context, then the findings table.

    The table columns are exactly the fields the UI shows per finding, so a
    parsed CSV compares 1:1 with ``/findings``.
    """
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([f"# PayApp Auditor audit report"])
    w.writerow([f"# Pay app {pay_app['pay_app_number']}",
                f"Period {pay_app['period_start']} to {pay_app['period_end']}"])
    w.writerow([f"# Company {pay_app['company']}",
                f"Billed to date {dollars(pay_app['billed_to_date_cents'])}",
                f"Retainage held {dollars(pay_app['retainage_held_cents'])}",
                f"Net due {dollars(pay_app['net_due_cents'])}"])
    w.writerow([f"# {len(findings)} finding(s)"])
    w.writerow(list(FINDING_COLUMNS))
    for f in findings:
        w.writerow([f.get(col, "") for col in FINDING_COLUMNS])
    return buf.getvalue()


def _latin(text: str) -> str:
    """Core PDF fonts are latin-1 only; fold anything else to ASCII."""
    replacements = {"→": "->", "✓": "OK", "·": "-", "—": "-", "…": "..."}
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", "replace").decode("latin-1")


def findings_pdf(pay_app: dict, findings: list[dict]) -> bytes:
    """PDF export: header block, draw stats, and one section per finding."""
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.set_margins(16, 16, 16)
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 9, "PayApp Auditor - Audit Report", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, f"Pay app {_latin(pay_app['pay_app_number'])} - period "
                   f"{pay_app['period_start'] or 'n/a'} to {pay_app['period_end'] or 'n/a'}",
             new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"Company: {_latin(pay_app['company'] or 'n/a')}",
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(60, 6, f"Billed to date: {dollars(pay_app['billed_to_date_cents'])}")
    pdf.cell(60, 6, f"Retainage held: {dollars(pay_app['retainage_held_cents'])}")
    pdf.cell(0, 6, f"Net due: {dollars(pay_app['net_due_cents'])}",
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, f"Findings ({len(findings)})", new_x="LMARGIN", new_y="NEXT")
    if not findings:
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 6, "Clean - no findings.", new_x="LMARGIN", new_y="NEXT")
        return pdf.output()

    for f in findings:
        severity = str(f.get("severity", "")).upper()
        if severity == "ERROR":
            pdf.set_text_color(178, 34, 34)
        elif severity == "WARN":
            pdf.set_text_color(160, 100, 0)
        else:
            pdf.set_text_color(30, 30, 30)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 7, f"{_latin(str(f.get('rule', '')))} [{severity}]",
                 new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(30, 30, 30)
        pdf.set_font("Helvetica", "", 10)
        for field, label in (("message", ""), ("detail", ""), ("suggestion", "Fix: ")):
            text = str(f.get(field, "") or "").strip()
            if not text:
                continue
            pdf.multi_cell(pdf.epw, 5, _latin(label + text),
                           new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
    return pdf.output()

"""Which invoices need a decision, by when, and what happens to the VAT if nobody decides.

Two deadlines from two laws meet here. The e-invoicing law gives a private buyer 15 days, then a reminder and 5 more
days, after which the invoice counts as rejected. The VAT law allows the deduction only for accepted invoices, and for
a given month only if they were accepted by the 10th of the next one. An invoice that waits for a check therefore
quietly moves its VAT to a later return, although the VAT itself is not lost.

The dates are plain arithmetic. The sentences of the law behind them are in rag/anchors.py and are checked by tests.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .agent import queries
from .models import Invoice, InvoiceStatus
from .rag import anchors

RESPONSE_DAYS = 15
REMINDER_DAYS = 5
VAT_CUTOFF_DAY = 10

DECIDED = {InvoiceStatus.APPROVED.value, InvoiceStatus.REJECTED.value}
# These should be rejected, not accepted, so their VAT is never counted as a deduction that is waiting.
TO_REJECT = queries.EXCLUDED_FROM_PAYABLES


def _month_end(d: date) -> date:
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def period_end(d: date, period: str = "month") -> date:
    if period == "quarter":
        d = d.replace(day=1, month=(d.month - 1) // 3 * 3 + 3)
    return _month_end(d)


def cutoff(end: date) -> date:
    """Last day to accept an invoice so that its VAT goes into the period that ends on `end`."""
    return (end + timedelta(days=1)).replace(day=VAT_CUTOFF_DAY)


def deduction_period(issued: date, accepted: date, period: str = "month") -> date:
    """End of the first tax period in which the VAT can be deducted."""
    end = period_end(issued, period)
    while cutoff(end) < accepted:
        end = period_end(end + timedelta(days=1), period)
    return end


def period_name(end: date, period: str = "month") -> str:
    return f"{end.year}-Q{end.month // 3}" if period == "quarter" else f"{end:%Y-%m}"


def report(session: Session, supplier_query: str | None = None, today: date | None = None,
           limit: int | None = None) -> dict:
    today = today or queries.as_of()
    period = os.environ.get("VAT_PERIOD", "month")
    stmt = select(Invoice).where(Invoice.status.not_in(DECIDED), Invoice.issue_date <= today)
    if supplier_query:
        ids = [s.id for s in queries.find_suppliers(session, supplier_query)]
        if not ids:
            return {"error": f"nema dobavljaca koji odgovara upitu '{supplier_query}'"}
        stmt = stmt.where(Invoice.supplier_id.in_(ids))
    rows, to_reject = [], 0
    totals: dict[str, Decimal] = {"moved": Decimal(0), "waiting": Decimal(0)}
    for inv in session.execute(stmt.order_by(Invoice.issue_date, Invoice.id)).scalars():
        types = sorted({f.type for f in inv.findings})
        respond_by = inv.issue_date + timedelta(days=RESPONSE_DAYS)
        lapses_on = respond_by + timedelta(days=REMINDER_DAYS)
        state = "U_ROKU" if today <= respond_by else "OPOMENA" if today <= lapses_on else "ISTEKAO"
        reject = bool(TO_REJECT & set(types))
        own, best = period_end(inv.issue_date, period), deduction_period(inv.issue_date, today, period)
        if reject:
            to_reject += 1
        else:
            totals["moved" if best > own else "waiting"] += inv.vat_amount
        rows.append({
            "number": inv.number, "sef_id": inv.sef_id, "id": inv.id, "supplier": inv.supplier_name,
            "issue_date": inv.issue_date.isoformat(), "vat": str(inv.vat_amount), "status": inv.status,
            "findings": types, "state": state, "respond_by": respond_by.isoformat(),
            "counts_as_rejected_after": lapses_on.isoformat(), "suggested": "ODBITI" if reject else
            "PRIHVATITI" if inv.status == InvoiceStatus.READY.value else "PROVERITI",
            "vat_period_if_accepted_today": None if reject else period_name(best, period),
            "accept_by_for_that_period": None if reject else cutoff(best).isoformat(),
            "vat_already_moved": not reject and best > own,
        })
    order = {"OPOMENA": 0, "U_ROKU": 1, "ISTEKAO": 2}
    rows.sort(key=lambda r: (order[r["state"]], r["respond_by"], -Decimal(r["vat"])))
    current = deduction_period(today, today, period)
    # Between the 1st and the 10th the previous period is still open for invoices issued in it.
    open_until = cutoff(min(deduction_period(date.fromisoformat(r["issue_date"]), today, period) for r in rows)
                        if rows else current)
    return {
        "as_of": today.isoformat(), "undecided": len(rows),
        "by_state": {s: sum(r["state"] == s for r in rows) for s in order},
        "to_reject": to_reject, "next_vat_cutoff": open_until.isoformat(),
        "vat_that_can_still_enter_its_own_period": str(totals["waiting"]),
        "vat_already_moved_to_a_later_period": str(totals["moved"]),
        "rows": rows[:limit] if limit else rows, "rows_total": len(rows),
        "assumptions": "Datum izdavanja je uzet kao datum prijema i kao mesec poreske obaveze. Opomena se racuna kao da "
                       "je poslata cim istekne prvi rok. Ako se PDV prijava preda pre 10, rok za prihvatanje je dan "
                       "pre predaje.",
        "rules": anchors.cite("respond", "lapse", "accept_later", "only_accepted", "vat_cutoff"),
    }

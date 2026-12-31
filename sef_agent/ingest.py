"""Pull incoming invoices from SEF into the database, and import bank payments."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .models import Invoice, InvoiceLine, Payment, Supplier, SyncIssue, utcnow
from .sef.client import SefClient
from .sef.ubl import parse_invoice_xml


MAX_SEF_FAILURES = 3  # this many failed downloads in a row mean that SEF is down, not that the invoices are bad


class SefUnavailable(RuntimeError):
    pass


def store_invoice(session: Session, sef_id: int, xml: str) -> Invoice:
    p = parse_invoice_xml(xml)
    supplier = session.execute(select(Supplier).where(Supplier.pib == p.supplier_pib)).scalar_one_or_none()
    inv = Invoice(
        sef_id=sef_id, number=p.number, supplier_pib=p.supplier_pib, supplier_name=p.supplier_name,
        supplier_id=supplier.id if supplier else None, bank_account=p.bank_account,
        issue_date=p.issue_date, due_date=p.due_date, order_reference=p.order_reference,
        currency=p.currency, net_amount=p.net_amount, vat_amount=p.vat_amount,
        total_amount=p.total_amount, raw_xml=xml,
    )
    for ln in p.lines:
        inv.lines.append(InvoiceLine(
            line_no=ln.line_no, item_code=ln.item_code, description=ln.description, qty=ln.qty,
            unit=ln.unit, unit_price=ln.unit_price, vat_rate=ln.vat_rate, net_amount=ln.net_amount,
        ))
    session.add(inv)
    session.flush()
    audit.log(session, "system:sef-sync", "invoice.received", "invoice", inv.id,
              {"sef_id": sef_id, "number": p.number, "supplier_pib": p.supplier_pib, "total": p.total_amount})
    return inv


def set_aside(session: Session, sef_id: int, stage: str, exc: Exception) -> None:
    """Undo the half-done work on one invoice, remember why it failed, and let the sync go on."""
    session.rollback()
    error = f"{type(exc).__name__}: {exc}"[:300]
    issue = session.get(SyncIssue, sef_id)
    known = issue is not None and issue.resolved_at is None and issue.stage == stage
    if issue is None:
        session.add(SyncIssue(sef_id=sef_id, stage=stage, error=error))
    else:
        issue.attempts = issue.attempts + 1 if issue.resolved_at is None else 1
        issue.first_seen = issue.first_seen if issue.resolved_at is None else utcnow()
        issue.stage, issue.error, issue.last_seen, issue.resolved_at = stage, error, utcnow(), None
    if not known:  # one audit event per problem, not one per retry
        audit.log(session, "system:sef-sync", "invoice.set_aside", "sef_invoice", sef_id, {"stage": stage})
    session.commit()


def pull_from_sef(session: Session, client: SefClient, date_from: date, date_to: date) -> list[Invoice]:
    """Receive new invoices. Each one is committed on its own, so a bad one cannot undo the others."""
    known = set(session.execute(select(Invoice.sef_id)).scalars())
    new: list[Invoice] = []
    failures = 0
    for sef_id in client.list_incoming_ids(date_from, date_to):
        if sef_id in known:
            continue
        try:
            xml = client.get_invoice_xml(sef_id)
            failures = 0
        except Exception as e:
            set_aside(session, sef_id, "download", e)
            failures += isinstance(e, httpx.HTTPError)
            if failures == MAX_SEF_FAILURES:
                raise SefUnavailable(f"{failures} downloads in a row failed") from e
            continue
        try:
            inv = store_invoice(session, sef_id, xml)
            session.commit()
        except Exception as e:
            session.rollback()
            if session.execute(select(Invoice.id).where(Invoice.sef_id == sef_id)).first():
                continue  # another sync received it in the meantime
            set_aside(session, sef_id, "read", e)
            continue
        new.append(inv)
    return new


def import_bank_statement(session: Session, path: Path) -> int:
    """Match payments to invoices by supplier PIB + invoice number (poziv na broj)."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    n = 0
    for r in rows:
        inv = session.execute(
            select(Invoice).where(Invoice.supplier_pib == r["payee_pib"], Invoice.number == r["reference"])
            .order_by(Invoice.sef_id)
        ).scalars().first()
        if inv is None:
            continue
        exists = session.execute(select(Payment).where(Payment.invoice_id == inv.id)).first()
        if exists:
            continue
        session.add(Payment(invoice_id=inv.id, paid_on=date.fromisoformat(r["date"]), amount=Decimal(r["amount"])))
        n += 1
    session.flush()
    audit.log(session, "system:bank-import", "payments.imported", "bank_statement", Path(path).name, {"count": n})
    return n

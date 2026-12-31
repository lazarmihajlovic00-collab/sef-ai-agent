"""One sync: receive new invoices from SEF and check them. Used by the scheduled job, the CLI and the dashboard.

A bad invoice is set aside and retried next time. If the AI service is down, booking falls back to rules.
Only an unreachable SEF or database makes the whole sync fail.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .ingest import pull_from_sef, set_aside
from .models import Invoice, InvoiceStatus, SyncIssue, SyncRun, utcnow
from .pipeline import default_classifier, process_invoice
from .sef.client import SefClient


@dataclass
class SyncResult:
    new: int = 0
    set_aside: int = 0
    ai_failures: int = 0


def open_issues(session: Session) -> list[SyncIssue]:
    return list(session.execute(select(SyncIssue).where(SyncIssue.resolved_at.is_(None))
                                .order_by(SyncIssue.sef_id)).scalars())


def run_sync(session: Session, client: SefClient, date_from: date, date_to: date, classifier=None,
             user: str | None = None) -> SyncResult:
    classifier = classifier or default_classifier(session)
    try:
        new = pull_from_sef(session, client, date_from, date_to)
        _check_new_invoices(session, classifier)
        _close_solved_issues(session)
    except Exception as e:
        session.rollback()
        session.add(SyncRun(ok=False, error=f"{type(e).__name__}: {e}"[:300]))
        session.commit()
        raise
    result = SyncResult(len(new), len(open_issues(session)), getattr(classifier, "failures", 0))
    session.add(SyncRun(ok=True, **asdict(result)))
    if user:
        audit.log(session, user, "sef.sync", "system", "sef", asdict(result))
    session.commit()
    return result


def _check_new_invoices(session: Session, classifier) -> None:
    # Every NEW invoice, not only those just received: an earlier sync may have stopped halfway.
    waiting = session.execute(select(Invoice.id, Invoice.sef_id).where(Invoice.status == InvoiceStatus.NEW.value)
                              .order_by(Invoice.sef_id)).all()
    for inv_id, sef_id in waiting:
        try:
            inv = session.execute(select(Invoice).where(Invoice.id == inv_id, Invoice.status == InvoiceStatus.NEW.value)
                                  .with_for_update(skip_locked=True)).scalar_one_or_none()
            if inv is not None:  # None: another sync is working on it
                process_invoice(session, inv, classifier)
            session.commit()
        except Exception as e:
            set_aside(session, sef_id, "check", e)


def _close_solved_issues(session: Session) -> None:
    done = set(session.execute(select(Invoice.sef_id).where(Invoice.status != InvoiceStatus.NEW.value)).scalars())
    for issue in open_issues(session):
        if issue.sef_id in done:
            issue.resolved_at = utcnow()
            audit.log(session, "system:sef-sync", "invoice.recovered", "sef_invoice", issue.sef_id,
                      {"attempts": issue.attempts})


def health(session: Session) -> dict:
    """What monitoring needs: when a sync last succeeded, and what is waiting for a person. No invoice data."""
    last = session.execute(select(SyncRun).order_by(SyncRun.id.desc()).limit(1)).scalar_one_or_none()
    good = session.execute(select(func.max(SyncRun.finished_at)).where(SyncRun.ok.is_(True))).scalar()
    age = None
    if good:
        good = good if good.tzinfo else good.replace(tzinfo=timezone.utc)
        age = int((utcnow() - good).total_seconds() // 60)
    return {"database": "ok", "last_sync_ok": last.ok if last else None, "minutes_since_good_sync": age,
            "set_aside": len(open_issues(session)), "ai_failures_last_sync": last.ai_failures if last else 0}

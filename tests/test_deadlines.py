"""Legal deadlines on invoices, and the link between the code and the sentences of the law."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from sef_agent import deadlines as dl
from sef_agent.models import Invoice
from sef_agent.rag import anchors
from sef_agent.rag.corpus import load_passages, split_document


@pytest.mark.parametrize("issued,accepted,period,expected", [
    ("2026-10-28", "2026-11-10", "month", "2026-10"),   # the 10th still counts
    ("2026-10-28", "2026-11-11", "month", "2026-11"),   # one day later moves the VAT by a month
    ("2026-12-31", "2027-01-05", "month", "2026-12"),
    ("2026-09-02", "2026-11-19", "month", "2026-11"),
    ("2026-10-28", "2026-11-11", "quarter", "2026-Q4"),
    ("2026-12-05", "2027-01-11", "quarter", "2027-Q1"),
])
def test_deduction_period(issued, accepted, period, expected):
    end = dl.deduction_period(date.fromisoformat(issued), date.fromisoformat(accepted), period)
    assert dl.period_name(end, period) == expected


def test_report_states_and_totals(seeded):
    r = dl.report(seeded, today=date(2026, 11, 19))
    by_no = {x["sef_id"]: x for x in r["rows"]}
    waiting = moved = Decimal(0)
    for inv in seeded.execute(select(Invoice)).scalars():
        x, age = by_no[inv.sef_id], (date(2026, 11, 19) - inv.issue_date).days
        assert x["state"] == ("U_ROKU" if age <= 15 else "OPOMENA" if age <= 20 else "ISTEKAO")
        if {f.type for f in inv.findings} & {"DUPLICATE", "UNKNOWN_SUPPLIER"}:
            assert x["suggested"] == "ODBITI" and x["vat_period_if_accepted_today"] is None
        elif inv.issue_date >= date(2026, 11, 1):
            waiting += inv.vat_amount
        else:
            moved += inv.vat_amount
    assert Decimal(r["vat_that_can_still_enter_its_own_period"]) == waiting > 0
    assert Decimal(r["vat_already_moved_to_a_later_period"]) == moved > 0
    assert r["next_vat_cutoff"] == "2026-12-10"


def test_decided_invoices_leave_the_report(seeded):
    inv = seeded.execute(select(Invoice)).scalars().first()
    n = dl.report(seeded)["undecided"]
    inv.status = "APPROVED"
    seeded.flush()
    assert dl.report(seeded)["undecided"] == n - 1


def test_the_law_still_says_what_the_code_assumes():
    assert anchors.broken() == []
    assert (dl.RESPONSE_DAYS, dl.REMINDER_DAYS, dl.VAT_CUTOFF_DAY) == (15, 5, 10)


def test_a_changed_deadline_names_the_affected_control():
    new = []
    from sef_agent.rag.corpus import CORPUS_DIR
    for f in CORPUS_DIR.glob("*.md"):
        text = f.read_text(encoding="utf-8")
        if f.stem == "zef":
            assert "odbija u roku od petnaest dana" in text
            text = text.replace("odbija u roku od petnaest dana", "odbija u roku od deset dana")
        new += split_document(f.stem, text)
    c = anchors.compare(load_passages(), new)
    assert c.changed == [("zef", "član 10")] and c.broken == ["respond"] and not c.added and not c.removed


def test_start_dates_travel_with_the_article():
    from sef_agent.rag.index import Index

    text = " ".join(p.text for p in Index(load_passages()).application_rules(["zef", "zeo"]))
    assert "1. jula 2027" in text and "1. oktobra 2027" in text

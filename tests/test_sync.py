"""One bad invoice or an AI outage must not stop the rest (docs/risk: R11, condition 5)."""

import json
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from sef_agent import pipeline
from sef_agent.audit import verify_chain
from sef_agent.booking.classifier import Classification, FallbackClassifier, RuleClassifier
from sef_agent.ingest import SefUnavailable
from sef_agent.models import AuditEvent, Invoice, SyncIssue, SyncRun
from sef_agent.sef.client import MockSefClient
from sef_agent.sync import health, open_issues, run_sync

PERIOD = (date(2026, 1, 1), date(2026, 11, 19))
BAD, GOOD = 90_000_001, 90_000_002  # the bad one comes first


@pytest.fixture()
def inbox(seeded):
    """A folder-backed SEF with one more good invoice (a service, so its booking needs a classifier)."""
    client = MockSefClient(seeded.data_dir / "sef_inbox")
    service = next(i for i in seeded.execute(select(Invoice).order_by(Invoice.sef_id)).scalars()
                   if i.status == "READY" and not i.lines[0].item_code)
    client.good_xml = service.raw_xml.replace(service.number, "NOVA-1")

    def put(sef_id, xml):
        (client.folder / f"{sef_id}.xml").write_text(xml, encoding="utf-8")
        idx = json.loads(client._index_path.read_text(encoding="utf-8"))
        idx[str(sef_id)] = {"sent": "2026-11-18"}
        client._save(idx)

    client.put = put
    return client


def get(s, sef_id):
    return s.execute(select(Invoice).where(Invoice.sef_id == sef_id)).scalar_one_or_none()


def events(s, name):
    return len(s.execute(select(AuditEvent).where(AuditEvent.event == name)).scalars().all())


@pytest.mark.parametrize("xml", ["<not xml", "<x/>", "qty"])
def test_bad_invoice_is_set_aside_then_recovers(seeded, inbox, xml):
    if xml == "qty":  # well-formed, but a number is not a number
        xml = inbox.good_xml.replace("<cbc:PriceAmount currencyID=\"RSD\">", "<cbc:PriceAmount currencyID=\"RSD\">x")
        assert xml != inbox.good_xml
    inbox.put(BAD, xml)
    inbox.put(GOOD, inbox.good_xml)
    r = run_sync(seeded, inbox, *PERIOD, RuleClassifier())
    assert (r.new, r.set_aside) == (1, 1)
    assert get(seeded, GOOD).status in ("READY", "EXCEPTION") and get(seeded, BAD) is None

    run_sync(seeded, inbox, *PERIOD, RuleClassifier())
    assert open_issues(seeded)[0].attempts == 2 and events(seeded, "invoice.set_aside") == 1

    inbox.put(BAD, inbox.good_xml.replace("NOVA-1", "NOVA-2"))  # the supplier sent it again, correct
    r = run_sync(seeded, inbox, *PERIOD, RuleClassifier())
    assert (r.new, r.set_aside) == (1, 0) and events(seeded, "invoice.recovered") == 1
    assert verify_chain(seeded) == (True, None)


def test_invoice_that_fails_during_the_check_is_retried(seeded, inbox, monkeypatch):
    inbox.put(BAD, inbox.good_xml)
    inbox.put(GOOD, inbox.good_xml.replace("NOVA-1", "NOVA-2"))
    real = pipeline.run_matching

    def broken(s, inv):
        if inv.sef_id == BAD:
            raise ZeroDivisionError
        return real(s, inv)

    monkeypatch.setattr(pipeline, "run_matching", broken)
    assert run_sync(seeded, inbox, *PERIOD, RuleClassifier()).set_aside == 1
    assert get(seeded, BAD).status == "NEW" and get(seeded, GOOD).status != "NEW"
    monkeypatch.undo()
    r = run_sync(seeded, inbox, *PERIOD, RuleClassifier())
    assert (r.new, r.set_aside) == (0, 0) and get(seeded, BAD).status != "NEW"


class FlakyAI:
    def __init__(self, fail):
        self.fail, self.calls = fail, 0

    def classify(self, line, invoice_id=None):
        self.calls += 1
        if self.fail(self.calls):
            raise ConnectionError("503")
        return Classification("5500", 0.9, "ai", "llm")


def test_ai_outage_falls_back_to_rules_and_says_so(seeded, inbox):
    for n in range(4):
        inbox.put(GOOD + n, inbox.good_xml.replace("NOVA-1", f"NOVA-{n}"))
    ai = FlakyAI(lambda n: True)
    r = run_sync(seeded, inbox, *PERIOD, FallbackClassifier(ai))
    assert (r.new, r.set_aside) == (4, 0) and r.ai_failures >= 4
    assert ai.calls == FallbackClassifier.MAX_FAILURES  # does not wait for a dead service on every line
    seeded.expire_all()
    p = get(seeded, GOOD).proposals[0]
    assert p.source == "rules" and "AI nije dostupan" in p.rationale
    assert health(seeded)["ai_failures_last_sync"] == r.ai_failures


def test_one_failed_ai_call_does_not_switch_ai_off():
    from sef_agent.booking.classifier import LineInput

    clf = FallbackClassifier(FlakyAI(lambda n: n % 2 == 1))
    line = LineInput("Mesecna naknada", "Firma", "services", "1")
    assert [clf.classify(line).source for _ in range(4)] == ["rules", "llm", "rules", "llm"] and clf.failures == 2


def test_unreachable_sef_fails_the_sync_and_health_shows_it(seeded, inbox, monkeypatch):
    run_sync(seeded, inbox, *PERIOD, RuleClassifier())
    for n in range(5):
        inbox.put(BAD + n, inbox.good_xml)
    asked = []

    def down(sef_id):
        asked.append(sef_id)
        raise httpx.ConnectTimeout("no answer")

    monkeypatch.setattr(inbox, "get_invoice_xml", down)
    with pytest.raises(SefUnavailable):
        run_sync(seeded, inbox, *PERIOD, RuleClassifier())
    assert len(asked) == 3
    h = health(seeded)
    assert h["last_sync_ok"] is False and h["minutes_since_good_sync"] == 0
    assert [r.ok for r in seeded.execute(select(SyncRun).order_by(SyncRun.id)).scalars()] == [True, False]


def test_health_before_the_first_sync(session):
    assert health(session)["minutes_since_good_sync"] is None
    assert not session.execute(select(SyncIssue)).first()

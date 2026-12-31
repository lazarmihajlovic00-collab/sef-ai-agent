"""The text of the law on a date, on the bundled laws (no network)."""

from datetime import date

from sef_agent.eval.rules import is_right
from sef_agent.rag import validity
from sef_agent.rag.answer import Citation, ModelAnswer, check_citations, prompt_for
from sef_agent.rag.corpus import load_passages
from sef_agent.rag.index import Hit
from sef_agent.rag.validity import NO_EARLIER, text_on

PASSAGES = load_passages()


def passage(doc, label, word=""):
    return next(p for p in PASSAGES if p.doc == doc and p.label == label and word in p.text)


def test_every_listed_change_is_in_the_bundled_text():
    assert validity.broken() == []


def test_wording_switches_on_the_day_the_change_starts():
    p = passage("zpdv", "član 33", "traje najmanje")
    old, later = text_on(p, date(2026, 12, 31))
    new, none = text_on(p, date(2027, 1, 1))
    assert "najmanje dve godine" in old and "tekućoj i narednoj" not in old
    assert later[0].applies_from == date(2027, 1, 1) and "tekućoj i narednoj" in later[0].text
    assert "tekućoj i narednoj" in new and none == []


def test_new_article_is_not_shown_as_valid_before_it_starts():
    p = passage("zef", "član 4b")
    text, later = text_on(p, date(2027, 6, 30))
    assert text == NO_EARLIER and later[0].applies_from == date(2027, 7, 1)
    assert text_on(p, date(2027, 7, 1)) == (p.text, [])
    assert '<vazi_od datum="01.07.2027">' in prompt_for("?", [Hit(p, 1.0, 1, 1)], date(2027, 6, 30))


def test_two_changes_in_one_passage_are_both_undone():
    text, later = text_on(passage("zef", "član 18", "4a i 4b"), date(2026, 12, 31))
    assert "(čl. 4. i 4a);" in text and "iz čl. 4. i 4a ovog zakona" in text and "4b" not in text and len(later) == 2


def test_quote_of_a_later_rule_carries_its_start_date():
    p = passage("zpdv", "član 33", "traje najmanje")
    hits = [Hit(p, 1.0, 1, 1)]
    quote = lambda q: ModelAnswer(found=True, answer="x", citations=[Citation(passage_id=p.id, quote=q)])  # noqa: E731
    now, _ = check_citations(quote("obaveza plaćanja PDV traje najmanje dve godine"), hits, date(2026, 11, 1))
    assert "applies_from" not in now[0]
    later, _ = check_citations(quote("traje najmanje u tekućoj i narednoj kalendarskoj godini"), hits, date(2026, 11, 1))
    assert later[0]["applies_from"] == "2027-01-01" and later[0]["basis"] == "zakon 80/2026, član 17"
    # after the change the old wording is no longer a valid quote
    assert check_citations(quote("obaveza plaćanja PDV traje najmanje dve godine"), hits, date(2027, 2, 1)) == ([], 1)


def test_scoring_of_an_answer():
    c = {"expected": ["zef/član 10"], "facts": [["15", "petnaest"]], "absent": ["jos ne"]}
    assert is_right(c, True, "Rok je 15 dana.", {"zef/član 10"})
    assert not is_right(c, True, "Rok je 15 dana.", {"zef/član 9"})
    assert not is_right(c, True, "Rok od 15 dana još ne važi.", {"zef/član 10"})
    assert not is_right(c, False, "", set()) and is_right(c | {"not_found_ok": True}, False, "", set())
    assert is_right({"expected": [], "facts": []}, False, "", set())

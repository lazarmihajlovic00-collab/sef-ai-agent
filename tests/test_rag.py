"""Document search and checked citations, on a small made-up corpus (no network)."""

from types import SimpleNamespace as NS

import numpy as np
import pytest

from sef_agent.rag import answer as ans
from sef_agent.rag.answer import Citation, ModelAnswer, answer_question, check_citations
from sef_agent.rag.corpus import MAX_CHARS, load_passages, split_document
from sef_agent.rag.index import Index
from sef_agent.rag.text import comparable, tokens

LAW = """---
title: Probni zakon
short: PZ
url: https://example.com/pz
version: test
---
## Rokovi

Član 1
Kupac je dužan da prihvati ili odbije fakturu u roku od 15 dana od dana prijema.

Član 2
Подаци о фактури чувају се десет година у систему.

## Izuzeci

Član 2a
Ovaj zakon se ne primenjuje na promet na malo.
"""


@pytest.fixture()
def index():
    return Index(split_document("pz", LAW))


def test_articles_become_labelled_passages(index):
    assert [(p.source, p.heading) for p in index.passages] == [
        ("PZ, član 1", "Rokovi"), ("PZ, član 2", "Rokovi"), ("PZ, član 2a", "Izuzeci")]
    assert "čuvaju se deset godina" in index.passages[1].text  # Cyrillic is stored as Latin


def test_long_article_is_split_and_ids_stay_unique():
    body = LAW + "\nČlan 3\n" + "\n".join(f"Stav {i} " + "reč " * 120 for i in range(12))
    ps = split_document("pz", body)
    long = [p for p in ps if p.label == "član 3"]
    assert len(long) > 1 and all(len(p.text) <= MAX_CHARS for p in long)
    assert len({p.id for p in ps}) == len(ps)


def test_header_is_required():
    with pytest.raises(ValueError):
        split_document("x", "Član 1\nTekst")


def test_script_diacritics_and_case_endings_do_not_matter():
    assert tokens("Чување фактура") == tokens("cuvanje fakturama") == tokens("ČUVANJE FAKTURE")


def test_keyword_search_finds_the_article_in_both_scripts(index):
    for q in ("Koliko dana kupac ima da odbije fakturu?", "Колико дана купац има да одбије фактуру?"):
        assert index.search(q)[0].passage.label == "član 1"


def test_vectors_contribute_when_words_differ(index):
    index.vectors = np.eye(3, dtype=np.float32)
    hits = index.search("nepoznato", query_vector=np.array([0, 0.1, 1], dtype=np.float32))
    assert hits[0].passage.label == "član 2a" and hits[0].keyword_rank is None


def test_outdated_vectors_are_ignored(tmp_path):
    (tmp_path / "pz.md").write_text(LAW, encoding="utf-8")
    np.savez(tmp_path / "vectors.npz", vectors=np.eye(3), keys=np.array(["old1", "old2", "old3"]))
    assert len(load_passages(tmp_path)) == 3 and Index.load(tmp_path).vectors is None


def test_after_a_change_only_the_changed_article_is_embedded(tmp_path, monkeypatch):
    sent = []

    def fake_embed(texts, task):
        sent.append(len(texts))
        return np.ones((len(texts), 4), dtype=np.float32) / 2

    monkeypatch.setattr("sef_agent.rag.index.embed", fake_embed)
    (tmp_path / "pz.md").write_text(LAW, encoding="utf-8")
    Index.load(tmp_path).build_vectors(tmp_path, batch=2)
    assert sent == [2, 1] and Index.load(tmp_path).vectors.shape == (3, 4)
    (tmp_path / "pz.md").write_text(LAW.replace("15 dana", "10 dana"), encoding="utf-8")
    assert Index.load(tmp_path).vectors is None
    assert Index.load(tmp_path).build_vectors(tmp_path) == 1


def _cite(index, *quotes):
    hits = index.search("kupac prihvati odbije fakturu rok promet na malo godina")
    return check_citations(ModelAnswer(found=True, answer="x",
                                       citations=[Citation(passage_id=i, quote=q) for i, q in quotes]), hits)


def test_only_word_for_word_quotes_from_the_right_passage_pass(index):
    good, rejected = _cite(
        index,
        ("pz:član-1", "prihvati ili odbije fakturu u roku od 15 dana"),
        ("pz:član-1", "prihvati ili odbije fakturu u roku od 30 dana"),   # changed number
        ("pz:član-2", "prihvati ili odbije fakturu u roku od 15 dana"),   # wrong passage
        ("pz:član-9", "prihvati ili odbije fakturu u roku od 15 dana"),   # no such passage
        ("pz:član-1", "15 dana"))                                          # too short to prove anything
    assert [g["source"] for g in good] == ["PZ, član 1"] and rejected == 4


def test_quote_check_ignores_only_punctuation_and_script():
    assert comparable("„U roku od 15 dana”") == comparable("у року од 15 дана,")


@pytest.fixture()
def llm_says(monkeypatch):
    monkeypatch.setattr(ans.llm, "llm_available", lambda: True)

    def install(model_answer):
        monkeypatch.setattr(ans, "_generate", lambda prompt, session: (model_answer, 0.0))
    return install


def test_answer_with_invented_quote_is_not_shown(index, llm_says):
    llm_says(ModelAnswer(found=True, answer="Rok je 30 dana.",
                         citations=[Citation(passage_id="pz:član-1", quote="u roku od 30 dana od dana prijema")]))
    r = answer_question("Koji je rok za odbijanje fakture?", index=index)
    assert not r.found and r.answer == ans.NOT_FOUND and r.rejected_quotes == 1


def test_not_found_and_no_hits(index, llm_says):
    llm_says(ModelAnswer(found=False, answer="nesto", citations=[]))
    assert answer_question("Koji je rok za fakturu?", index=index).answer == ans.NOT_FOUND
    assert answer_question("xyzzy", index=index).answer == ans.NOT_FOUND


def test_chat_agent_passes_checked_sources_to_the_caller(session, monkeypatch):
    from sef_agent.agent import runner

    src = {"passage_id": "p", "source": "PZ, član 1", "quote": "q", "url": "u", "version": "v"}
    monkeypatch.setattr(runner, "answer_question", lambda q, s, today=None: ans.RulesAnswer(True, "15 dana", [src], cost_usd=0.1))
    res = runner.AgentResult("")
    out = runner._execute(session, "ask_rules", {"question": "rok?"}, "ana", res)
    assert out["found"] and res.sources == [src] and res.cost_usd == 0.1


def test_shipped_corpus_is_well_formed():
    ps = load_passages()
    assert len({p.id for p in ps}) == len(ps)
    assert all(p.url.startswith("https://") and p.version for p in ps)

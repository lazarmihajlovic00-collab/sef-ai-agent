"""The sentences of the law that the code depends on.

A number such as "15 days" in the code is only right while one sentence in one article says so. Each such number is
registered here with that sentence. `broken()` is run by the tests and by `sef-agent rules-update`, so when the law
changes, the affected control is named instead of silently giving last year's deadline.
"""

from __future__ import annotations

from dataclasses import dataclass

from .corpus import Passage, load_passages
from .text import comparable


@dataclass(frozen=True)
class Anchor:
    doc: str
    article: str
    quote: str
    control: str  # what in the program relies on it


ANCHORS: dict[str, Anchor] = {
    "respond": Anchor(
        "zef", "član 10", "prihvata je ili odbija u roku od petnaest dana od dana prijema elektronske fakture",
        "deadlines.RESPONSE_DAYS = 15"),
    "lapse": Anchor(
        "zef", "član 10", "ne prihvati ili ne odbije elektronsku fakturu u roku od pet dana od dana dobijanja ponovnog "
        "obaveštenja da je elektronska faktura izdata, elektronska faktura, po isteku ovog roka, smatra se odbijenom",
        "deadlines.REMINDER_DAYS = 5"),
    "received": Anchor(
        "zef", "član 10", "Elektronska faktura smatra se dostavljenom u trenutku izdavanja u skladu sa ovim zakonom",
        "deadlines: rok se broji od datuma izdavanja"),
    "accept_later": Anchor(
        "zef", "član 10", "Elektronska faktura koja je odbijena može se naknadno prihvatiti",
        "deadlines: faktura sa isteklim rokom i dalje moze da se prihvati"),
    "only_accepted": Anchor(
        "zpdv", "član 28", "pravo na odbitak prethodnog poreza po osnovu tog prometa može da se ostvari isključivo na "
        "osnovu prihvaćene elektronske fakture",
        "deadlines: PDV neodlucenih faktura se ne racuna kao odbitak"),
    "vat_cutoff": Anchor(
        "zpdv", "član 28", "ako je elektronska faktura prihvaćena zaključno sa danom koji prethodi danu podnošenja "
        "poreske prijave za taj poreski period u skladu sa ovim zakonom, a najkasnije 10. dana kalendarskog meseca "
        "koji sledi tom poreskom periodu",
        "deadlines.VAT_CUTOFF_DAY = 10"),
}


def articles(passages: list[Passage]) -> dict[tuple[str, str], str]:
    """Whole articles, joined back from their passages."""
    out: dict[tuple[str, str], str] = {}
    for p in passages:
        out[p.doc, p.label] = (out[p.doc, p.label] + "\n" + p.text) if (p.doc, p.label) in out else p.text
    return out


def broken(passages: list[Passage] | None = None) -> list[str]:
    """Names of the anchors whose sentence is no longer in the article."""
    arts = articles(load_passages() if passages is None else passages)
    return [k for k, a in ANCHORS.items()
            if f" {comparable(a.quote)} " not in f" {comparable(arts.get((a.doc, a.article), ''))} "]


def cite(*keys: str) -> list[dict]:
    """Anchors in the same shape as the citations of an answer."""
    head = {p.doc: p for p in reversed(load_passages())}
    return [{"source": f"{head[a.doc].short}, {a.article}", "quote": a.quote, "url": head[a.doc].url,
             "version": head[a.doc].version} for a in (ANCHORS[k] for k in keys)]


@dataclass
class Changes:
    added: list[tuple[str, str]]
    removed: list[tuple[str, str]]
    changed: list[tuple[str, str]]
    broken: list[str]


def compare(old: list[Passage], new: list[Passage]) -> Changes:
    a, b = articles(old), articles(new)
    return Changes(sorted(b.keys() - a.keys()), sorted(a.keys() - b.keys()),
                   sorted(k for k in a.keys() & b.keys() if comparable(a[k]) != comparable(b[k])), broken(new))

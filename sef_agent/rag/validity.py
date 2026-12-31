"""Which wording of the law applied on a given date.

A consolidated text shows the newest wording at once, including provisions that start months later. An accountant who
asks in December 2026 would get the rule of July 2027. `corpus/changes.json` lists, for every change of 2026 and 2027,
the changed words, the date they apply from, the article that sets that date and, where the amending law quotes them,
the words they replaced. Code uses the list to rebuild the text for a date; the model never has to work it out.

Without `before`, the paragraph either did not exist or its earlier wording is not published in the amending law. It
is then removed from the text for earlier dates and shown only as a future rule.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from .corpus import CORPUS_DIR, Passage

NO_EARLIER = "[Ranija verzija ove odredbe nije u dokumentima.]"


@dataclass(frozen=True)
class Change:
    doc: str
    label: str
    applies_from: date
    basis: str  # the article that sets the date
    now: str  # changed words, the start of a new paragraph, or "*" for the whole article
    before: str | None = None

    def touches(self, p: Passage) -> bool:
        return p.doc == self.doc and p.label == self.label and (self.now == "*" or self.now in p.text)


@dataclass(frozen=True)
class Upcoming:
    text: str
    applies_from: date
    basis: str


@lru_cache(maxsize=1)
def _data(folder: Path = CORPUS_DIR) -> tuple[date, tuple[Change, ...]]:
    raw = json.loads((folder / "changes.json").read_text(encoding="utf-8"))
    return date.fromisoformat(raw["covers_from"]), tuple(
        Change(**{**c, "applies_from": date.fromisoformat(c["applies_from"])}) for c in raw["changes"])


def covers_from() -> date:
    """Earlier dates fall before the older amendments, whose previous wording the documents do not have."""
    return _data()[0]


def changes() -> tuple[Change, ...]:
    return _data()[1]


def text_on(p: Passage, day: date) -> tuple[str, list[Upcoming]]:
    """The passage as it applied on `day`, and the wording in it that starts later."""
    text, later = p.text, []
    for c in changes():
        if day >= c.applies_from or not c.touches(p):
            continue
        if c.now == "*":
            return NO_EARLIER, [Upcoming(p.text, c.applies_from, c.basis)]
        paragraph = next(x for x in text.split("\n") if c.now in x)
        later.append(Upcoming(paragraph, c.applies_from, c.basis))
        old = paragraph.replace(c.now, c.before) if c.before else NO_EARLIER
        text = text.replace(paragraph, old, 1)
    return text, later


def broken() -> list[Change]:
    """Changes whose words are no longer in the bundled text, for example after rules-update."""
    from .corpus import load_passages

    ps = load_passages()
    return [c for c in changes() if not any(c.touches(p) for p in ps)]

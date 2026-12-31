"""Documents on disk -> passages.

A document is a Markdown file with a short header (title, short name, source URL, version). Laws and rulebooks are cut
at every "Član N", because an article is what an accountant would cite; guides are cut at headings. Long pieces are
split at paragraph borders and keep the same label.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .text import to_latin

CORPUS_DIR = Path(__file__).parent / "corpus"
MAX_CHARS = 1500

_ARTICLE = re.compile(r"^Član\s+(\d+[a-zčćžšđ]{0,2})\.?\s*(\(izmene [^)]+\))?\s*$", re.I)
_HEADING = re.compile(r"^#{1,4}\s+(.+)$")


@dataclass(frozen=True)
class Passage:
    id: str
    doc: str
    short: str
    label: str
    heading: str
    url: str
    version: str
    text: str

    @property
    def source(self) -> str:
        return f"{self.short}, {self.label}"

    @property
    def search_text(self) -> str:
        return f"{self.short} {self.heading} {self.label}\n{self.text}"


def parse_header(raw: str) -> tuple[dict, str]:
    m = re.match(r"---\n(.*?)\n---\n(.*)", raw, re.S)
    if not m:
        raise ValueError("document has no header")
    meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    missing = {"title", "short", "url", "version"} - meta.keys()
    if missing:
        raise ValueError(f"document header is missing {sorted(missing)}")
    return meta, m.group(2)


def _pack(paragraphs: list[str]) -> list[str]:
    out: list[str] = []
    for p in paragraphs:
        if out and len(out[-1]) + len(p) + 1 <= MAX_CHARS:
            out[-1] += "\n" + p
        else:
            out.append(p)
    return out


def split_document(doc_id: str, raw: str) -> list[Passage]:
    meta, body = parse_header(raw)
    sections: list[tuple[str, str, list[str]]] = []  # label, heading, paragraphs
    heading, label, paras = "", "uvod", []

    def flush() -> None:
        if paras:
            sections.append((label, heading, list(paras)))
            paras.clear()

    for line in (to_latin(x).strip() for x in body.splitlines()):
        if not line:
            continue
        if m := _ARTICLE.match(line):
            flush()
            label = f"član {m.group(1)}" + (f" {m.group(2)}" if m.group(2) else "")
        elif m := _HEADING.match(line):
            flush()
            heading = m.group(1).strip()
            label = heading
        else:
            paras.append(line)
    flush()

    out, used = [], {}
    for label, heading, paras in sections:
        for text in _pack(paras):
            used[label] = used.get(label, 0) + 1
            n = used[label]
            slug = re.sub(r"\W+", "-", label.lower()).strip("-")[:40]
            out.append(Passage(f"{doc_id}:{slug}" + (f":{n}" if n > 1 else ""), doc_id, meta["short"], label,
                               heading if heading != label else "", meta["url"], meta["version"], text))
    return out


def load_passages(folder: Path = CORPUS_DIR) -> list[Passage]:
    out: list[Passage] = []
    for f in sorted(folder.glob("*.md")):
        out += split_document(f.stem, f.read_text(encoding="utf-8"))
    return out

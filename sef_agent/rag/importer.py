"""Download the consolidated regulations as Markdown documents (used by `sef-agent rules-update`).

Texts of laws and other official acts are not protected by copyright in Serbia (Copyright Act, article 6). The free
consolidated versions on paragraf.rs are used because they state which gazette issues they include. Only the text of
the act is kept.
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import httpx
from lxml import html

BASE = "https://www.paragraf.rs/propisi/"
DOCS = {
    "zef": ("ZEF", "zakon-o-elektronskom-fakturisanju"),
    "pef": ("Pravilnik o e-fakturisanju", "pravilnik-o-elektronskom-fakturisanju"),
    "zpdv": ("Zakon o PDV", "zakon-o-porezu-na-dodatu-vrednost"),
    "zeo": ("Zakon o e-otpremnicama", "zakon-o-elektronskim-otpremnicama"),
}


def clean(el) -> str:
    return re.sub(r"\[s\d+\]", "", " ".join(el.text_content().split())).strip()


def convert(page: bytes, short: str, url: str) -> str:
    root = html.fromstring(page, parser=html.HTMLParser(encoding="utf-8"))
    main = root.xpath("//main[.//p[contains(@class,'clan')]]")[0]
    title, version = re.match(r'(.+?)\s*\((.+)\)$', clean(main.xpath(".//table[contains(@class,'tabelanaslov')]")[0])).groups()
    lines, started, pending, amendment = [], False, "", ""
    for el in main.iterchildren():
        cls, text = el.get("class") or "", clean(el)
        if "tabelanaslov" in cls:
            started = True
            continue
        if not started or not text or el.tag in ("div", "script"):
            continue
        if "pododeljak" in cls:
            lines.append(f"\n# {text}")
        elif "naslov-clana" in cls:
            pending = text
        elif cls == "samostalni":
            amendment = "?"
            lines.append(f"\n# {text}")
        elif cls == "samostalni1":
            amendment = ", ".join(re.findall(r"\d+/\d{4}", text)) or "?"
        elif re.fullmatch(r"clan", cls):
            if pending:
                lines.append(f"\n## {pending}")
                pending = ""
            lines.append(f"\n{text.rstrip('*')}" + (f" (izmene {amendment})" if amendment else ""))
        elif cls.startswith("normal"):
            lines.append(text)
        elif el.tag == "blockquote":  # nested points of a list
            lines += [clean(p) for p in el.xpath(".//p") if clean(p)] or [text]
        else:
            print(f"  skipped <{el.tag} class={cls!r}>: {text[:90]}", file=sys.stderr)
    header = {"title": title.capitalize(), "short": short, "url": url, "version": version, "retrieved": date.today()}
    return "---\n" + "\n".join(f"{k}: {v}" for k, v in header.items()) + "\n---\n" + "\n".join(lines) + "\n"


def download(folder: Path) -> None:
    for doc, (short, slug) in DOCS.items():
        url = f"{BASE}{slug}.html"
        r = httpx.get(url, timeout=60, follow_redirects=True)
        r.raise_for_status()
        (folder / f"{doc}.md").write_text(convert(r.content, short, url), encoding="utf-8")

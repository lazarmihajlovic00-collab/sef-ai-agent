"""Serbian text handling for search: one script, no diacritics, light stemming."""

from __future__ import annotations

import re
import unicodedata

_CYR = dict(zip("абвгдђежзијклљмнњопрстћуфхцчџш",
                ["a", "b", "v", "g", "d", "đ", "e", "ž", "z", "i", "j", "k", "l", "lj", "m", "n", "nj", "o", "p", "r",
                 "s", "t", "ć", "u", "f", "h", "c", "č", "dž", "š"]))
_CYR |= {k.upper(): v.capitalize() for k, v in _CYR.items()}

# Longest first, so "-ovima" is tried before "-a".
_SUFFIXES = sorted(["ovima", "evima", "ama", "ima", "oga", "ega", "omu", "emu", "ome", "om", "em", "og", "eg", "oj",
                    "ih", "im", "ih", "a", "e", "i", "o", "u"], key=len, reverse=True)
STEM_MAX = 7

STOPWORDS = set("""a ako ali bi bih bio biti bila bilo cu ce da do ga gde i ih ili im iz ja je jer jos kad kada kako
kao ko koja koje koji kojeg kojem koju kroz li me mi mogu moze moram mora na nad nam nas ne nego neka ni nije o od
ona one oni ono osim po pod pre pri sa sam samo se smo sta sto su sve svi ta tada tako te ti to tog toga tom u uz
vec za znaci""".split())


def to_latin(s: str) -> str:
    return "".join(_CYR.get(c, c) for c in s)


def normalize(s: str) -> str:
    """Latin, lower case, no diacritics ("đ" becomes "dj"), single spaces."""
    s = to_latin(unicodedata.normalize("NFC", s)).lower().replace("đ", "dj")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip()


def stem(word: str) -> str:
    if word.isdigit():
        return word
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 4:
            word = word[: -len(suf)]
            break
    return word[:STEM_MAX]


def tokens(s: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", normalize(s)) if w not in STOPWORDS]


def comparable(s: str) -> str:
    """For checking that a quote really is in a passage: letters and digits only, so quotation marks, dashes and
    line breaks do not matter but every word does."""
    return " ".join(re.findall(r"[a-z0-9]+", normalize(s)))

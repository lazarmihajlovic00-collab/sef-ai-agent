"""Hybrid search: BM25 over stemmed words plus embeddings, merged with reciprocal rank fusion.

Vectors are stored per passage, so after a change of the law only the changed passages are embedded again. The free
Gemini tier counts every text as one request, which makes that the difference between five requests and four hundred.

There is no vector database. A few hundred passages fit in one small matrix, so an exact comparison with all of them
takes under a millisecond. Without an API key the search falls back to BM25 alone.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from .. import llm
from .corpus import CORPUS_DIR, Passage, load_passages
from .text import tokens

EMBED_MODEL = "gemini-embedding-001"
EMBED_DIM = 768
RRF_K = 20
VECTOR_WEIGHT = 2  # both chosen on the development questions
CANDIDATES = 20
_ISSUE = re.compile(r"(\d+)/(\d{4})")
_APPLIES = re.compile(r"primenj\w+|ne uzimaju se u obzir")


@dataclass(frozen=True)
class Hit:
    passage: Passage
    score: float
    keyword_rank: int | None
    vector_rank: int | None


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(len(docs), 1) or 1.0
        df = Counter(t for d in self.tf for t in d)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def rank(self, query: list[str]) -> list[int]:
        scores = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            for t in set(query):
                if t in tf:
                    norm = self.k1 * (1 - self.b + self.b * self.len[i] / self.avg)
                    s += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + norm)
            scores.append(s)
        order = sorted(range(len(scores)), key=lambda i: -scores[i])
        return [i for i in order if scores[i] > 0]


def embed(texts: list[str], task: str) -> np.ndarray:
    """task: RETRIEVAL_DOCUMENT or RETRIEVAL_QUERY. Returns unit vectors."""
    from google.genai import types

    out = []
    for i in range(0, len(texts), 50):
        r = llm.gemini_client().models.embed_content(
            model=EMBED_MODEL, contents=texts[i:i + 50],
            config=types.EmbedContentConfig(task_type=task, output_dimensionality=EMBED_DIM))
        out += [e.values for e in r.embeddings]
    m = np.asarray(out, dtype=np.float32)
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def text_key(p: Passage) -> str:
    return hashlib.sha256(p.search_text.encode()).hexdigest()[:24]


def _load_vectors(folder: Path) -> dict[str, np.ndarray]:
    f = folder / "vectors.npz"
    if not f.exists():
        return {}
    z = np.load(f)
    return dict(zip(z["keys"].tolist(), z["vectors"].astype(np.float32)))


class Index:
    def __init__(self, passages: list[Passage], vectors: np.ndarray | None = None):
        self.passages = passages
        self.vectors = vectors
        self.bm25 = BM25([tokens(p.search_text) for p in passages])
        self.by_id = {p.id: p for p in passages}

    @classmethod
    def load(cls, folder: Path = CORPUS_DIR) -> "Index":
        passages = load_passages(folder)
        known = _load_vectors(folder)
        keys = [text_key(p) for p in passages]
        # A vector belongs to one exact text. If any passage changed, search uses words only until the index is rebuilt.
        complete = bool(passages) and all(k in known for k in keys)
        return cls(passages, np.stack([known[k] for k in keys]) if complete else None)

    def build_vectors(self, folder: Path = CORPUS_DIR, batch: int = 20, progress=lambda done, total: None) -> int:
        """Embed the passages that have no vector yet. Saves after every batch, so an interrupted run continues."""
        known = _load_vectors(folder)
        keys = [text_key(p) for p in self.passages]
        todo = [i for i, k in enumerate(keys) if k not in known]
        for n in range(0, len(todo), batch):
            part = todo[n:n + batch]
            for i, v in zip(part, embed([self.passages[i].search_text for i in part], "RETRIEVAL_DOCUMENT")):
                known[keys[i]] = v
            np.savez_compressed(folder / "vectors.npz", keys=np.array(list(known)),
                                vectors=np.stack(list(known.values())).astype(np.float16))
            progress(n + len(part), len(todo))
        kept = {k: known[k] for k in keys}
        np.savez_compressed(folder / "vectors.npz", keys=np.array(list(kept)),
                            vectors=np.stack(list(kept.values())).astype(np.float16))
        self.vectors = np.stack([known[k] for k in keys]).astype(np.float32)
        return len(todo)

    def rankings(self, question: str, query_vector: np.ndarray | None = None) -> tuple[list[int], list[int]]:
        kw = self.bm25.rank(tokens(question))[:CANDIDATES]
        vec: list[int] = []
        if self.vectors is not None:
            if query_vector is None and llm._gemini_key() and llm.llm_available():
                query_vector = embed([question], "RETRIEVAL_QUERY")[0]
            if query_vector is not None:
                vec = [int(i) for i in np.argsort(-(self.vectors @ query_vector))[:CANDIDATES]]
        return kw, vec

    def search(self, question: str, k: int = 6, query_vector: np.ndarray | None = None,
               mode: str = "hybrid") -> list[Hit]:
        kw, vec = self.rankings(question, query_vector)
        if mode == "keyword":
            vec = []
        elif mode == "vector":
            kw = []
        # A passage found by only one of the two searches is ranked just below the end of the other list, not dropped.
        lists = [(ranking, w) for ranking, w in ((kw, 1), (vec, VECTOR_WEIGHT)) if ranking]
        score = {i: sum(w / (RRF_K + 1 + (r.index(i) if i in r else len(r))) for r, w in lists)
                 for i in {*kw, *vec}}
        best = sorted(score, key=lambda i: (-score[i], i))[:k]
        return [Hit(self.passages[i], score[i], kw.index(i) + 1 if i in kw else None,
                    vec.index(i) + 1 if i in vec else None) for i in best]

    def application_rules(self, docs: list[str]) -> list[Passage]:
        """Passages that say from which date the newest provisions of these documents apply.

        A consolidated text already contains provisions that start months later. The start date is not in the article
        itself but in the closing provisions, which a search for the article's topic does not find.
        """
        out = []
        for doc in dict.fromkeys(docs):
            ps = [p for p in self.passages if p.doc == doc]
            issues = sorted({m for p in ps for m in _ISSUE.findall(p.label)}, key=lambda m: (int(m[1]), int(m[0])))
            newest = {f"{n}/{y}" for n, y in issues[-2:]}
            out += [p for p in ps if (p.heading == "Početak primene" or any(n in p.label for n in newest))
                    and _APPLIES.search(p.text)]
        return out


@lru_cache(maxsize=1)
def default_index() -> Index:
    return Index.load()

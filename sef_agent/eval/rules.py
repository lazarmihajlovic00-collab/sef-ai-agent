"""Document search evaluation: does search find the right passage, and is the final answer right?

Retrieval is scored for keyword, vector and hybrid search. Answers are scored on questions the documents answer (the
required facts must be in the answer, and a checked source must come from an expected article) and on questions they
do not answer (the only correct reply is "not found"). Cases with "split": "dev" were used while tuning; the
headline numbers use "test" only.
"""

from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from .. import llm
from ..rag.answer import answer_question
from ..rag.index import Index, embed
from ..rag.text import comparable

CASES = Path(__file__).parent / "rules_set.json"
MODES = ("keyword", "vector", "hybrid")
K = 6
DEFAULT_DATE = "2026-12-31"  # for questions whose answer does not depend on the date
GROUPS = {"rules": "Ordinary questions", "wording": "Cyrillic, no diacritics, other word forms",
          "date": "Same question at two dates", "unanswerable": "Not in the documents (must say so)"}


def _is_expected(passage, expected: list[str]) -> bool:
    return f"{passage.doc}/{passage.label}" in expected


def retrieval(index: Index, cases: list[dict], qvecs) -> dict:
    out = {}
    for mode in MODES if qvecs is not None else ("keyword",):
        ranks = []
        for c, v in zip(cases, qvecs if qvecs is not None else [None] * len(cases)):
            hits = index.search(c["q"], 10, query_vector=v, mode=mode)
            ranks.append(next((i + 1 for i, h in enumerate(hits) if _is_expected(h.passage, c["expected"])), None))
        n = len(cases)
        out[mode] = {"recall@1": sum(r == 1 for r in ranks) / n, "recall@3": sum(bool(r and r <= 3) for r in ranks) / n,
                     f"recall@{K}": sum(bool(r and r <= K) for r in ranks) / n,
                     "mrr@10": sum(1 / r for r in ranks if r) / n,
                     "missed": [c["q"] for c, r in zip(cases, ranks) if not r or r > K]}
    return out


def facts_present(answer: str, facts: list[list[str]]) -> bool:
    """Every fact must appear; a fact is a list of accepted wordings."""
    text = f" {comparable(answer)} "
    return all(any(re.search(rf"(?<![a-z0-9]){re.escape(comparable(w))}", text) for w in alts) for alts in facts)


def is_right(c: dict, found: bool, answer: str, cited: set[str]) -> bool:
    if not c["expected"]:
        return not found
    if not found:
        return c.get("not_found_ok", False)  # the earlier wording is not in the documents, so silence is honest
    text = f" {comparable(answer)} "
    if any(f" {comparable(w)} " in text for w in c.get("absent", [])):
        return False
    return facts_present(answer, c["facts"]) and bool(cited & set(c["expected"]))


def ask(index: Index, cases: list[dict], qvecs, dated: bool, workers: int) -> list[dict]:
    def one(pair) -> dict:
        c, v = pair
        day = date.fromisoformat(c.get("date", DEFAULT_DATE))
        for attempt in range(6):
            try:
                r = answer_question(c["q"], index=index, hits=index.search(c["q"], K, query_vector=v), today=day,
                                    dated=dated)
                break
            except Exception as e:  # the free tier limits requests per minute
                if attempt == 5 or not re.search(r"429|503|RESOURCE_EXHAUSTED|UNAVAILABLE", str(e)):
                    raise
                time.sleep(20 * (attempt + 1))
        cited = {f'{index.by_id[s["passage_id"]].doc}/{index.by_id[s["passage_id"]].label}' for s in r.sources}
        return {"q": c["q"], "date": day.isoformat(), "split": c["split"], "group": c["group"],
                "answerable": bool(c["expected"]), "ok": is_right(c, r.found, r.answer, cited), "found": r.found,
                "answer": r.answer, "cited": sorted(cited), "expected": c["expected"],
                "rejected_quotes": r.rejected_quotes, "cost_usd": r.cost_usd, "latency_ms": r.latency_ms}

    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, zip(cases, qvecs)))


def summarize(rows: list[dict]) -> dict:
    groups = {g: [r for r in rows if r["group"] == g] for g in GROUPS}
    return {"correct": {g: [sum(r["ok"] for r in rs), len(rs)] for g, rs in groups.items() if rs},
            "said_not_found": sum(r["answerable"] and not r["found"] and not r["ok"] for r in rows),
            "wrong_or_unsupported": sum(r["answerable"] and r["found"] and not r["ok"] for r in rows),
            "quotes_rejected": sum(r["rejected_quotes"] for r in rows),
            "cost_per_question_usd": sum(r["cost_usd"] for r in rows) / max(len(rows), 1),
            "median_latency_ms": sorted(r["latency_ms"] for r in rows)[len(rows) // 2] if rows else 0}


def pairs_right(rows: list[dict]) -> list[int]:
    """Questions asked at two dates: both answers must be right."""
    by_q: dict[str, list[bool]] = {}
    for r in rows:
        if r["group"] == "date":
            by_q.setdefault(r["q"], []).append(r["ok"])
    return [sum(all(v) for v in by_q.values()), len(by_q)]


def run(out: Path, with_answers: bool = False, split: str = "all") -> dict:
    index = Index.load()
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    use_llm = llm.llm_available() and bool(llm._gemini_key())
    qvecs = embed([c["q"] for c in cases], "RETRIEVAL_QUERY") if use_llm and index.vectors is not None else None
    splits = ("dev", "test") if split == "all" else (split,)
    report: dict = {"date": time.strftime("%Y-%m-%d"), "passages": len(index.passages),
                    "documents": len({p.doc for p in index.passages}), "retrieval": {}}
    for sp in splits:
        seen: set[str] = set()  # a question asked at two dates is one search
        ids = [i for i, c in enumerate(cases)
               if c["split"] == sp and c["expected"] and not (c["q"] in seen or seen.add(c["q"]))]
        report["retrieval"][sp] = {"n": len(ids), **retrieval(
            index, [cases[i] for i in ids], None if qvecs is None else qvecs[ids])}
    if with_answers:
        if qvecs is None:
            raise SystemExit("--answers needs GEMINI_API_KEY and current vectors (sef-agent rules-index)")
        workers = int(os.environ.get("EVAL_WORKERS", "3"))
        ids = [i for i, c in enumerate(cases) if c["split"] in splits]
        rows = ask(index, [cases[i] for i in ids], qvecs[ids], True, workers)
        two = [i for i in ids if cases[i]["group"] == "date"]
        plain = ask(index, [cases[i] for i in two], qvecs[two], False, workers)
        report |= {"model": llm.chat_model(), "cases": rows, "cases_without_dates": plain, "answers": {}}
        for sp in splits:
            mine, base = [r for r in rows if r["split"] == sp], [r for r in plain if r["split"] == sp]
            report["answers"][sp] = {**summarize(mine), "pairs": pairs_right(mine),
                                     "without_dates": {**summarize(base), "pairs": pairs_right(base)}}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    text = render(report)
    out.write_text(text, encoding="utf-8")
    print(text)
    return report


def render(r: dict) -> str:
    L = ["# Document search evaluation", "",
         f"Measured {r['date']} on {r['documents']} documents cut into {r['passages']} passages. The test questions and "
         "expected articles were written by the builder of the project, not by a tax adviser.", ""]
    for split, title in (("test", "Test set"), ("dev", "Development set (used for tuning)")):
        t = r["retrieval"].get(split)
        if not t:
            continue
        L += [f"## {title}: search, {t['n']} questions", "",
              f"| Search | Right article first | In top 3 | In top {K} | MRR@10 |", "|---|---|---|---|---|"]
        for m in MODES:
            if m in t:
                v = t[m]
                L.append(f"| {m} | {v['recall@1']:.1%} | {v['recall@3']:.1%} | {v[f'recall@{K}']:.1%} | {v['mrr@10']:.3f} |")
        L.append("")
        if "answers" in r:
            a, b = r["answers"][split], r["answers"][split]["without_dates"]
            L += [f"Answers with `{r['model']}`. An answer counts as correct when the required facts are in it and a "
                  "checked quote comes from the right article:", "", "| Questions | Correct |", "|---|---|"]
            L += [f"| {GROUPS[g]} | {ok} of {n} |" for g, (ok, n) in a["correct"].items()]
            L += ["", "The date questions again, with and without the date handling:", "",
                  "| | Text rebuilt for the date | Newest text, date only in the question |", "|---|---|---|",
                  f"| Correct answers | {a['correct']['date'][0]} of {a['correct']['date'][1]} | "
                  f"{b['correct']['date'][0]} of {b['correct']['date'][1]} |",
                  f"| Right at both dates | {a['pairs'][0]} of {a['pairs'][1]} | {b['pairs'][0]} of {b['pairs'][1]} |", "",
                  "| All questions | |", "|---|---|",
                  f"| Said \"not in the documents\" although it was | {a['said_not_found']} |",
                  f"| Answered, but a fact or the right source was missing or wrong | {a['wrong_or_unsupported']} |",
                  f"| Quotes rejected by the word-for-word check | {a['quotes_rejected']} |",
                  f"| Cost per question at paid list price | ${a['cost_per_question_usd']:.5f} |",
                  f"| Median time | {a['median_latency_ms'] / 1000:.1f} s |", ""]
    for key, title in (("cases", "Misses"), ("cases_without_dates", "Misses without the date handling")):
        if key in r:
            L += [f"## {title}", ""]
            L += [f"- ({c['split']}, {c['date']}) {c['q']} Expected {c['expected'] or 'not found'}, cited "
                  f"{c['cited'] or 'nothing'}: {c['answer']}" for c in r[key] if not c["ok"]] + [""]
    return "\n".join(L).rstrip() + "\n"

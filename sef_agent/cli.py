"""Command line: sef-agent seed | sync | eval | ask "pitanje" | rules "pitanje" | deadlines | rules-update | rules-index | rules-eval | serve | mcp | mcp-config | verify-audit"""

from __future__ import annotations

import argparse
import os
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from .booking.classifier import RuleClassifier
from .config import settings
from .db import SessionLocal, init_db, reset_db, session_scope
from .domain.generator import TODAY, generate
from .ingest import import_bank_statement
from .models import ActionRequest, Invoice
from .pipeline import decide
from .sef.client import make_client
from .sync import open_issues, run_sync

DATA = Path("data")


def cmd_seed(args) -> None:
    if args.if_empty:
        init_db()
        with SessionLocal() as s:
            if s.execute(select(Invoice.id).limit(1)).first():
                print("database already has invoices, nothing changed")
                return
    reset_db()
    with session_scope() as s:
        summary = generate(s, DATA, seed=args.seed)
    print("generated:", json.dumps(summary, indent=1))
    cmd_sync(args)
    with session_scope() as s:
        n = import_bank_statement(s, DATA / "bank_statement.json")
    print(f"payments imported: {n}")
    if args.with_history:
        with session_scope() as s:
            print(f"accepted in time by a person: {_accept_old_clean_invoices(s)}")


def _accept_old_clean_invoices(s) -> int:
    """A company that works: clean invoices older than 12 days were accepted, the ones with a finding still wait."""
    sef, n = make_client(), 0
    for ar, inv in s.execute(select(ActionRequest, Invoice).join(Invoice, Invoice.id == ActionRequest.invoice_id).where(
            ActionRequest.action == "APPROVE_BOOKING", ActionRequest.status == "PENDING",
            Invoice.issue_date <= TODAY - timedelta(days=12))).all():
        decide(s, ar.id, True, "demo.knjigovodja", "istorija za demo", sef=sef)
        n += 1
    return n


def cmd_sync(args) -> None:
    init_db()
    client = make_client()
    with session_scope() as s:
        r = run_sync(s, client, date(2026, 1, 1), TODAY if settings.sef_mode == "mock" else date.today(),
                     RuleClassifier() if getattr(args, "rules_only", False) else None)
        issues = [(i.sef_id, i.stage, i.error, i.attempts) for i in open_issues(s)]
        statuses: dict[str, int] = {}
        for inv in s.execute(select(Invoice)).scalars():
            statuses[inv.status] = statuses.get(inv.status, 0) + 1
    print(f"pulled {r.new} new invoices from SEF ({settings.sef_mode}); status: {statuses}")
    for sef_id, stage, error, attempts in issues:
        print(f"SET ASIDE {sef_id} ({stage}, {attempts} attempts): {error}")
    if r.ai_failures:
        print(f"AI SERVICE FAILED: {r.ai_failures} lines were booked by rules")


def cmd_eval(args) -> None:
    from .eval.run import run_eval

    run_eval(DATA, classifiers=args.classifiers.split(","), with_qa=args.qa, out=Path(args.out))


def cmd_ask(args) -> None:
    from .agent.runner import ask

    with session_scope() as s:
        res = ask(s, args.question, user=args.user)
    print(res.answer)
    if res.findings:
        print("\nOtvoreni nalazi (iz baze, ne pise ih AI):" + "".join(f"\n- {f}" for f in res.findings))
    print(f"\n[tools: {', '.join(c['name'] for c in res.tool_calls)} | ${res.cost_usd:.4f}]")


def cmd_rules(args) -> None:
    from .rag.answer import answer_question

    r = answer_question(args.question, today=date.fromisoformat(args.date) if args.date else date.today())
    print(r.answer)
    for s in r.sources:
        print(f'  [{s["source"]}] "{s["quote"]}"' + (f' (od {s["applies_from"]}, {s["basis"]})' if "applies_from" in s else "")
              + f'\n    {s["url"]} ({s["version"]})')


def cmd_rules_update(args) -> None:
    """Compare today's text of the law with the bundled one and name the controls that a change breaks."""
    import shutil
    import tempfile

    from .rag import anchors, validity
    from .rag.corpus import CORPUS_DIR, load_passages
    from .rag.importer import download

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(args.folder or tmp)
        if not args.folder:
            download(folder)
        c = anchors.compare(load_passages(), load_passages(folder))
        for title, items in (("changed", c.changed), ("new", c.added), ("removed", c.removed)):
            print(f"{title}: {len(items)}" + "".join(f"\n  {doc}, {art}" for doc, art in items))
        for k in c.broken:
            a = anchors.ANCHORS[k]
            print(f'CONTROL AFFECTED: {a.control}\n  {a.doc}, {a.article} no longer says: "{a.quote}"')
        for doc, art in c.changed + c.removed:
            if any((x.doc, x.label) == (doc, art) for x in validity.changes()):
                print(f"CHECK DATES: {doc}, {art} is listed in rag/corpus/changes.json")
        if args.apply:
            for f in folder.glob("*.md"):
                shutil.copy(f, CORPUS_DIR / f.name)
            print("bundled documents replaced; now run rules-index, pytest and rules-eval")
    sys.exit(1 if c.broken else 0)


def cmd_deadlines(args) -> None:
    from .deadlines import report

    with SessionLocal() as s:
        r = report(s, args.supplier)
    if "error" in r:
        sys.exit(r["error"])
    print(f"{r['as_of']}: {r['undecided']} undecided {r['by_state']}, {r['to_reject']} to reject")
    print(f"VAT that can still enter its own period: {r['vat_that_can_still_enter_its_own_period']} "
          f"(accept by {r['next_vat_cutoff']}); already moved to a later one: {r['vat_already_moved_to_a_later_period']}")
    for x in r["rows"][:args.limit]:
        print(f"  {x['state']:8} {x['number']:18} {x['supplier'][:28]:28} VAT {x['vat']:>12}  respond by "
              f"{x['respond_by']}  {x['suggested']}")
    for x in r["rules"]:
        print(f'  [{x["source"]}] "{x["quote"]}"')


def cmd_rules_index(args) -> None:
    from .rag.index import Index

    idx = Index.load()
    if not args.check:
        n = idx.build_vectors(progress=lambda done, total: print(f"embedded {done} of {total}", flush=True))
        print(f"{n} passages were new or changed")
    print(f"{len(idx.passages)} passages, vectors {'current' if idx.vectors is not None else 'MISSING OR OUTDATED'}")
    if idx.vectors is None:
        sys.exit(1)


def cmd_rules_eval(args) -> None:
    from .eval.rules import run

    run(Path(args.out), args.answers, args.split)


def cmd_verify(args) -> None:
    from .audit import verify_chain

    with SessionLocal() as s:
        ok, bad = verify_chain(s)
    print("audit chain OK" if ok else f"audit chain BROKEN at event {bad}")


def cmd_serve(args) -> None:
    import uvicorn

    uvicorn.run("sef_agent.api.app:app", host=args.host, port=args.port, reload=False)


def cmd_mcp(args) -> None:
    from .mcp_server import build_server

    init_db()
    with SessionLocal() as s:
        if s.execute(select(Invoice.id).limit(1)).first() is None:
            sys.exit(f"no invoices in {settings.database_url}; run `sef-agent seed` first")
    build_server().run("stdio")


def cmd_mcp_config(args) -> None:
    """MCP hosts start the server from their own folder, so every path must be absolute."""
    url = settings.database_url
    if url.startswith("sqlite:///") and ":memory:" not in url:
        url = "sqlite:///" + Path(url.removeprefix("sqlite:///")).resolve().as_posix()
    server = {"command": sys.executable, "args": ["-m", "sef_agent.cli", "mcp"], "env": {"DATABASE_URL": url}}
    print(json.dumps({"mcpServers": {"sef-e-fakture": server}}, indent=2))


def main() -> None:
    p = argparse.ArgumentParser(prog="sef-agent")
    sub = p.add_subparsers(required=True)
    a = sub.add_parser("seed", help="reset DB, generate demo data, pull from mock SEF, process")
    a.add_argument("--seed", type=int, default=7)
    a.add_argument("--rules-only", action="store_true", help="do not call the LLM while processing")
    a.add_argument("--if-empty", action="store_true", help="do nothing if the database already has invoices")
    a.add_argument("--with-history", action="store_true", help="also accept the older clean invoices, as a person would")
    a.set_defaults(fn=cmd_seed)
    a = sub.add_parser("sync", help="pull new invoices from SEF and process them")
    a.add_argument("--rules-only", action="store_true")
    a.set_defaults(fn=cmd_sync)
    a = sub.add_parser("eval", help="run the evaluation set")
    a.add_argument("--classifiers", default="rules,llm")
    a.add_argument("--qa", action="store_true", help="also evaluate the Q&A agent")
    a.add_argument("--out", default="docs/eval_report.md")
    a.set_defaults(fn=cmd_eval)
    a = sub.add_parser("ask", help="ask the agent a question in Serbian")
    a.add_argument("question")
    a.add_argument("--user", default="demo.korisnik")
    a.set_defaults(fn=cmd_ask)
    a = sub.add_parser("rules", help="ask about e-invoicing and VAT rules; answers cite the source passage")
    a.add_argument("question")
    a.add_argument("--date", help="answer as of this date (YYYY-MM-DD); default today")
    a.set_defaults(fn=cmd_rules)
    a = sub.add_parser("deadlines", help="undecided invoices: legal deadlines and the VAT that waits for them")
    a.add_argument("--supplier")
    a.add_argument("--limit", type=int, default=15)
    a.set_defaults(fn=cmd_deadlines)
    a = sub.add_parser("rules-update", help="compare the bundled law with the current one; name affected controls")
    a.add_argument("--folder", help="compare with documents in this folder instead of downloading them")
    a.add_argument("--apply", action="store_true", help="replace the bundled documents")
    a.set_defaults(fn=cmd_rules_update)
    a = sub.add_parser("rules-index", help="rebuild the document vectors after the corpus changes")
    a.add_argument("--check", action="store_true", help="only check that the vectors match the corpus")
    a.set_defaults(fn=cmd_rules_index)
    a = sub.add_parser("rules-eval", help="measure document search and answers on the test set")
    a.add_argument("--answers", action="store_true", help="also ask the LLM (one request per question)")
    a.add_argument("--split", choices=["dev", "test", "all"], default="all")
    a.add_argument("--out", default="docs/rules_eval_report.md")
    a.set_defaults(fn=cmd_rules_eval)
    a = sub.add_parser("verify-audit")
    a.set_defaults(fn=cmd_verify)
    a = sub.add_parser("serve")
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8000)
    a.set_defaults(fn=cmd_serve)
    a = sub.add_parser("mcp", help="run the MCP server over stdio (started by Claude Desktop, not by hand)")
    a.set_defaults(fn=cmd_mcp)
    a = sub.add_parser("mcp-config", help="print the configuration block for Claude Desktop")
    a.set_defaults(fn=cmd_mcp_config)
    args = p.parse_args()
    if settings.sef_mode == "mock":
        os.environ.setdefault("AS_OF_DATE", TODAY.isoformat())  # demo data is anchored to this date
    args.fn(args)


if __name__ == "__main__":
    main()

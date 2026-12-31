"""The MCP server, called through a real MCP client (in memory and as a stdio subprocess)."""

import asyncio
import json
import os
import sys

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from sef_agent import audit
from sef_agent.agent import queries
from sef_agent.mcp_server import build_server
from sef_agent.models import ActionRequest, AuditEvent, FindingType, Invoice
from sef_agent.mcp_server import RULES


def run(session, *calls):
    """Call tools in parallel, the way a host does."""
    server = build_server(sessionmaker(bind=session.get_bind(), expire_on_commit=False))

    async def go():
        async with Client(server) as c:
            return await asyncio.gather(*(c.call_tool(n, a) for n, a in calls))

    res = asyncio.run(go())
    session.expire_all()
    return res


def data(result):
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


def test_exposes_no_tool_that_decides_or_runs_sql(session):
    async def go():
        async with Client(build_server()) as c:
            tools = (await c.list_tools()).tools
            return tools, (await c.list_resources()).resources, (await c.list_prompts()).prompts

    tools, resources, prompts = asyncio.run(go())
    writers = {t.name for t in tools if not t.annotations.read_only_hint}
    assert {t.name for t in tools} == {"payables", "spend_by_supplier", "list_exceptions", "get_invoice", "search_rules",
                                       "decision_deadlines",
                                       "request_invoice_rejection"}
    assert writers == {"request_invoice_rejection"}
    assert [str(r.uri) for r in resources] == ["sef://kontrole"]
    assert [p.name for p in prompts] == ["jutarnji_pregled"]


def test_rules_resource_covers_every_finding_type():
    assert [t.value for t in FindingType if t.value not in RULES] == []


def test_answers_match_sql_and_parallel_calls_keep_the_audit_chain(seeded):
    res = run(seeded, ("payables", {"due_until": "2026-11-30"}), ("list_exceptions", {}),
              *[("payables", {"overdue_only": True})] * 6)
    assert data(res[0]) == queries.payables(seeded, due_until="2026-11-30")
    assert data(res[1]) == queries.list_exceptions(seeded)
    logged = seeded.execute(select(AuditEvent).where(AuditEvent.event == "mcp.tool_called")).scalars().all()
    assert len(logged) == 8 and {e.actor for e in logged} == {"mcp"}
    assert audit.verify_chain(seeded) == (True, None)


def test_rejection_is_only_a_request_and_not_repeated(seeded):
    inv = next(i for i in seeded.execute(select(Invoice).where(Invoice.status == "EXCEPTION")).scalars()
               if {f.type for f in i.findings} == {"PRICE_MISMATCH"})
    call = ("request_invoice_rejection", {"sef_id": inv.sef_id, "reason": "cena nije po narudzbenici"})
    assert data(run(seeded, call)[0])["status"] == "PENDING"
    assert run(seeded, call)[0].is_error
    ars = seeded.execute(select(ActionRequest).where(ActionRequest.invoice_id == inv.id)).scalars().all()
    assert [(a.status, a.proposed_by, a.decided_by) for a in ars] == [("PENDING", "mcp", None)]
    assert seeded.get(Invoice, inv.id).status == "EXCEPTION"


@pytest.mark.parametrize("name,args", [
    ("payables", {"supplier": "Nepostojeci"}), ("payables", {"due_until": "kraj meseca"}),
    ("list_exceptions", {"finding_type": "NESTO"}), ("get_invoice", {"number": "X-1"}),
    ("request_invoice_rejection", {"sef_id": 1, "reason": "ne postoji"}),
])
def test_bad_input_is_an_error_the_model_can_read(seeded, name, args):
    res = run(seeded, (name, args))[0]
    assert res.is_error and res.content[0].text


def test_stdio_process_from_another_folder(seeded, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "sef_agent.cli", "mcp"], cwd=other,
        env={**os.environ, "DATABASE_URL": f"sqlite:///{(tmp_path / 't.db').as_posix()}"})

    async def go():
        async with Client(stdio_client(params)) as c:
            return await c.call_tool("payables", {})

    assert data(asyncio.run(go()))["total_open"] == queries.payables(seeded)["total_open"]

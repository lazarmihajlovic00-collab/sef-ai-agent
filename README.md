# SEF AI Agent: accounts payable automation for Serbian e-invoices

An AI agent that takes incoming e-invoices from **SEF (Sistem e-faktura)**, checks them against purchase orders and
goods receipts, catches duplicates and fraud patterns, proposes the journal entry, and answers questions in Serbian
such as *"Koliko dugujemo dobavljaču X do kraja meseca?"*. A person approves every action, and every step is written
to a tamper-evident audit log.

![Approval queue](docs/screenshots/01_queue.png)

## Why this problem

Since 2023 every B2B invoice in Serbia arrives through SEF as UBL 2.1 XML. Every company therefore has the same
structured input and the same manual work: open the invoice, compare it with the order and the receipt, look for
duplicates, pick the account, enter it in the ledger, accept it in SEF, and later answer "how much do we owe".
That work is repetitive, error-prone and the place where duplicate payments and fake-supplier invoices slip through.

## What it does

| Step | How | Who decides |
|---|---|---|
| Pull new invoices from SEF | `SefClient` (public API with `ApiKey`, or a mock with the same interface) | system |
| Parse UBL 2.1 (SRBDT profile) | `sef/ubl.py`, XXE-safe parser | system |
| Duplicate checks | same number (normalised: `ABC-2026-0018` = `ABC/2026/18`), and same amount within 45 days | rules |
| Supplier checks | PIB check digit (ISO 7064 MOD 11,10), unknown supplier, **bank account differs from master data** or is missing | rules |
| 3-way match | invoice vs purchase order (price, item) vs goods receipt (quantity, net of earlier invoices) | rules |
| Arithmetic | line = quantity x price, net = sum of lines, VAT per rate, total; foreign currency goes to a person | rules |
| Booking proposal | account per line: item master, or LLM classification with structured output for free-text lines (Claude or Gemini) | LLM + rules |
| Questions in Serbian | tool-using agent; every number comes from SQL tools; open findings are printed next to the answer by code | LLM + code |
| Same data inside Claude Desktop or another MCP host | MCP server with 6 read-only tools and 1 request tool | LLM |
| Rules questions | search in the law text **as it applied on the asked date**; quotes checked word for word by code | LLM + code |
| Deadlines and VAT period per invoice | last day to answer, day it counts as rejected, VAT return it goes into, with the article | rules |
| Accept / reject in SEF, booking | `ActionRequest` waiting for a named person | **person** |
| Audit | SHA-256 hash chain over every event | system |

## Architecture

```mermaid
flowchart LR
  SEF[(SEF API<br/>UBL 2.1 XML)] -->|pull| ING[Ingest + parser]
  ING --> DB[(SQLite / PostgreSQL)]
  DB --> RULES[Controls engine<br/>duplicates, PIB, bank account,<br/>3-way match, VAT]
  RULES -->|clean| BOOK[Booking proposer<br/>item master + LLM classifier]
  RULES -->|blocking finding| EXC[Exception with explanation]
  BOOK --> ACT[ActionRequest<br/>PENDING]
  EXC --> ACT
  ACT -->|approve / deny<br/>named person| UI[Dashboard]
  UI -->|accept / reject| SEF
  CHAT[Chat agent<br/>Claude or Gemini + tools] -->|read-only SQL tools| DB
  CHAT -->|request rejection only| ACT
  LAW[(Laws and rulebook<br/>373 passages)] -->|text on a date,<br/>checked quotes| CHAT
  LAW -->|passages with dates| MCP
  HOST[Claude Desktop, Claude Code<br/>or another MCP host] -->|MCP over stdio| MCP[MCP server]
  MCP -->|same read-only queries| DB
  MCP -->|request rejection only| ACT
  RULES & BOOK & ACT & CHAT & MCP --> AUD[(Hash-chained audit log)]
```

Design decisions and the reasons behind them are in [DECISIONS.md](DECISIONS.md).

## Results

Measured with `sef-agent eval` on 162 synthetic invoices (110 clean, the rest with injected problems). Full report:
[docs/eval_report.md](docs/eval_report.md).

| Metric | Result |
|---|---|
| Invoices routed correctly (to a person exactly when needed) | **98.8%** (2 false "possible duplicate" flags, 0 missed problems) |
| Recall on injected problems (duplicates, price, quantity, bank account, fake supplier, VAT) | **100%** |
| Booking accuracy, all lines, keyword baseline | 98.8% |
| Booking accuracy, hand-written hard set, keyword baseline | 43.6% |
| Booking accuracy, all lines, LLM (gemini-3.5-flash-lite) | 98.8% (free-text lines: 95.8%, same as keyword rules) |
| Booking accuracy, hand-written hard set, LLM (gemini-3.5-flash-lite) | **92.3%** (keyword rules: 43.6%) |
| LLM cost per booked line | ~$0.00027 at paid list price (~0.03 RSD), ~3.9 s per call |
| Q&A accuracy against SQL ground truth (9 questions in Serbian) | 9/9, ~$0.0015 per question |
| Estimated saving at 400 invoices/month | ~51 hours and ~60.000 RSD per month (assumptions in `roi.py`) |

LLM numbers were measured on 2026-11-20 with Gemini's free tier (`LLM_PROVIDER=gemini`); cost is computed at Google's
paid list price ($0.30 / $2.50 per 1M input / output tokens) so it reflects what a company would pay. The Q&A set is
small (9 questions, each answered with one tool call), so 9/9 shows the tool wiring works, not that every question will
be answered correctly. The Anthropic path (`claude-haiku-5-5` / `claude-opus-5-5`) has not been measured yet.

The detection numbers prove the controls work as specified. The same team wrote the data generator, so they are not
a real-world accuracy estimate; that needs a pilot on a company's own SEF data.

### Questions about the rules

Measured with `sef-agent rules-eval --answers` on 82 test questions in Serbian that were written and committed before the
first run on them. Nothing was tuned after that run. Full report with every miss:
[docs/rules_eval_report.md](docs/rules_eval_report.md).

| | Result (gemini-3.5-flash-lite, 2026-12-31) |
|---|---|
| All test questions answered correctly, with a checked quote from the right article | **78 of 82** |
| Same question asked at two dates, text rebuilt for the date | **25 of 26** (right at both dates: 12 of 13) |
| The same 26 questions on the newest text, with the date only in the question | 16 of 26 (right at both dates: 3 of 13) |
| Questions whose answer is not in the documents, correctly refused | 12 of 12 |
| Right article among the first 6 search results | 96.5% (keywords alone: 84.2%) |
| Cost per question | ~$0.0017 at paid list price |

What the misses and a reading of all answers by hand show:

- **Three times the agent said "not in the documents" although the article was there**, once for an important question:
  may VAT be deducted for an invoice that was not accepted in SEF. It never gave a wrong rule in this set. The
  deadlines table does show that rule (VAT Act, article 28) next to each invoice.
- **One answer marked wrong is right.** For purchases from farmers in August 2027 the agent correctly said "yes", but the
  test also required the 12th of the month, which the question did not ask for.
- **One answer marked right is weak.** Asked in February 2027 about mistakes in delivery notes, it quoted the grace period
  "until 1 January 2027" and did not say that the period is over.
- **Wording still matters.** In a manual trial the chat agent shortened the question before the search and twice got "not
  in the documents" for a question that works in full. It now passes the user's own words.
- In 3 of the 25 date answers the correct reply was "not in the documents", because the older wording is not included.

The embeddings alone put the right article first slightly more often than the combined search (82.5% and 78.9%). The
combination is kept because it also works without an API key and finds exact codes; with 57 questions the difference is
two of them.

## Law, dates and code

The published consolidated laws already contain rules that start on 1 January and 1 July 2027, without saying so in the
article. Three things follow from that:

- **The text is rebuilt for the date.** `rag/corpus/changes.json` holds each change of law 80/2026, its start date, the
  article that sets the date, and the old words where the amending law states them.
- **Every deadline in code points to its sentence.** `sef-agent rules-update` downloads the current law, compares it
  article by article, and names the control whose sentence changed.
- **Every undecided invoice shows what waiting costs.** `sef-agent deadlines` gives the last day to answer (15 days, then 5
  more after the reminder), and the VAT return the invoice goes into. Accepting after the 10th moves the VAT to a later
  return; it is not lost.

```bash
sef-agent rules "Mala firma dobrovoljno ulazi u PDV. Koliko najmanje ostaje?" --date 2026-11-15   # two years
sef-agent rules "Mala firma dobrovoljno ulazi u PDV. Koliko najmanje ostaje?" --date 2027-02-01   # this and next year
sef-agent seed --with-history && sef-agent deadlines
```

![Deadlines and VAT](docs/screenshots/05_deadlines.png)
![The assistant answers with the article and the date](docs/screenshots/06_rules.png)

This shows the text of the law; it is not tax advice.

## Quick start

```bash
pip install -e ".[dev]"
sef-agent seed            # generate demo company, pull 162 invoices from the mock SEF, process them
sef-agent eval            # evaluation report -> docs/eval_report.md
cd web && npm install && npm run build && cd ..
sef-agent serve           # http://127.0.0.1:8000
```

With an LLM API key the booking classifier and the Serbian chat agent switch on. Two providers are supported,
Anthropic Claude and Google Gemini (`LLM_PROVIDER`, see `.env.example`):

```bash
export ANTHROPIC_API_KEY=...      # or: export GEMINI_API_KEY=...
sef-agent ask "Koliko dugujemo dobavljaču Agro Lux do kraja meseca?"
sef-agent eval --qa
```

Docker (app + PostgreSQL): `docker compose up --build`, then open http://localhost:8000.

Running it as a service on one server (HTTPS, nightly backup, tested restore, monitoring): [ops/](ops/README.md).

Against the real SEF demo environment: set `SEF_MODE=http`, `SEF_BASE_URL=https://demoefaktura.mfin.gov.rs` and
`SEF_API_KEY` (generated in the SEF web app). Check the endpoint names in `sef/client.py` against the Swagger page
of your environment first.

## Use it from Claude Desktop (MCP)

`sef-agent mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server over the same data, so an
accountant can ask about invoices in the AI app they already use.

1. `sef-agent seed` (once, creates the demo data), then `sef-agent mcp-config`.
2. In Claude Desktop open Settings > Developer > Edit Config, paste the printed block (merge it if `mcpServers`
   already exists), save, and restart the app completely.
3. Ask *"Koje fakture imaju promenjen tekući račun?"* or pick the prompt *Jutarnji pregled faktura*.

Any other stdio MCP host works with the same command, arguments and environment.

| Exposed | What it is |
|---|---|
| `payables`, `spend_by_supplier`, `list_exceptions`, `get_invoice` | read-only tools, same SQL as the dashboard agent |
| `decision_deadlines` | undecided invoices: deadline, VAT period, sentences of the law behind them |
| `search_rules` | passages of the law as they applied on a date, later rules listed separately |
| `request_invoice_rejection` | creates a request that a person approves or denies in the dashboard |
| `sef://kontrole` | resource: what each control finding means |
| `jutarnji_pregled` | prompt: a ready-made morning review |

There is no tool that approves, books, pays or runs free SQL. Successful calls are written to the audit log. The server runs
locally for one user; a shared one needs HTTP transport, login and per-user permissions. The tool results do go to
the AI provider behind the host, so real invoices need a plan with suitable data terms.

## Project layout

```
sef_agent/
  sef/          UBL builder/parser, SEF clients (HTTP + mock), PIB and bank-account validators
  matching/     controls engine and severity table
  booking/      account classification (rules, LLM) and journal-entry proposal
  agent/        chat agent loop and read-only query tools
  domain/       chart of accounts excerpt, synthetic data generator
  rag/          laws, search, text on a date, checked quotes, link between law and code
  eval/         evaluation runners, hand-written hard set, 99 rules questions
  api/          FastAPI app (REST + dashboard)
  mcp_server.py MCP server (tools, resource, prompt)
  deadlines.py  answer deadline and VAT period of each undecided invoice
  pipeline.py   processing and the human approval step
  audit.py      hash-chained audit log
  roi.py        business-case calculator
web/            React + TypeScript dashboard (Vite)
tests/          76 tests, including the law text on a date, both agent loops (Claude, Gemini) with scripted fake models and the MCP server
                through a real MCP client
```

## Limitations and next steps

- Not ready for real invoices. A [risk self-assessment](docs/risk/README.md) ran 41 control tests, fixed the findings behind three risks and
  repeated the tests. Login, a second approver, backup and a stronger audit log are still open.
- Line discounts, prepayments and other currencies are not calculated; such invoices go to a person.
- Demo authentication is a user name in a header; production needs SSO/OIDC and roles (who may approve what amount).
- Booking export to a specific ERP (Pantheon, Minimax, SAP B1) is not built; proposals are stored as JSON entries.
- The chart of accounts is a simplified excerpt; account labels in the hard set were not reviewed by a certified
  accountant.
- The documents are 4 consolidated texts from paragraf.rs, retrieved on 2026-12-30: e-invoicing law and rulebook, VAT law,
  delivery-note law. The Ministry's own guides are not included, because its site refused the download. Older versions
  are not included, so answers are complete only for dates from 1 April 2026.
- Start dates in `changes.json` are entered by hand after each amendment. The rules questions were written by the builder
  and not reviewed by a tax adviser.
- `run_sql` is guarded (single SELECT, keyword block, savepoint rollback); in production it should also connect with a
  read-only database role.

## Credits

Project owner and orchestration: **Lazar Mihajlović** (problem, scope and goals, accepting the design, directing
the build). Implementation: built with **Claude** (Anthropic) as the AI builder. Demo data is fictional.

License: MIT.

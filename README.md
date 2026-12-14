# Finance AI Agent Suite (ECC first, Joule ready) - prototype

Three read-only finance agents on a shared platform: GL and Reconciliation Intelligence, Financial Close
Intelligence, and Cash Flow and Working Capital Intelligence. Finance developer/owner: Sampada.

**Everything runs on synthetic data.** No Eaton system, data, chart of accounts or policy is used or assumed.
The ECC and S/4HANA adapters are empty placeholders until Eaton's SAP team confirms the permitted interfaces.

## Run it

Backend (Python 3.12+):

    cd backend
    pip install -r requirements.txt
    uvicorn app.main:app --reload            # http://localhost:8000/docs
    python -m pytest -q                      # 159 tests

Frontend (Node 22+):

    cd frontend
    npm install
    npm run dev                              # http://localhost:5173, proxies /api to the backend

Or the whole stack with PostgreSQL: `cp .env.example .env`, set `POSTGRES_PASSWORD`, then `docker compose up --build`.
(The compose file was written but not run in the build environment, which has no Docker.)

Clickable demo with no backend: open `demo/finance-workspace-demo.html` in a browser. Rebuild it with
`python backend/scripts/build_snapshot.py` then `npm run build:demo-inline` in `frontend`.

## Deploy on Render

One Docker web service serves the workspace and the API from the same address (`Dockerfile` and `render.yaml` in the
repository root). It uses the mock SAP adapter and synthetic data; nothing connects to an SAP system.

1. Push this folder to a GitHub repository (private is fine). `.gitignore` excludes `.env`, databases and build output.
2. In Render: **New > Blueprint**, pick the repository. `render.yaml` defines the service.
3. Enter a value for `FINANCE_SITE_PASSWORD` when asked, then deploy.
4. Open the `onrender.com` URL and sign in with user `demo` and that password.

`FINANCE_SITE_PASSWORD` switches on one shared sign-in (HTTP Basic) in front of the whole site; `/health` stays open for
Render's health check. Without it anyone with the URL can use every role, including Platform Administrator. The
container keeps its database in `/tmp`, so the audit log, reviews and changed exchange rates reset on every restart or
redeploy. The Docker image was not built in the development environment (no Docker daemon); the same build steps and
start command were run directly and checked in a browser.

## Demo page

The workspace uses the same theme and layout as the P2P suite demo: blue utility bar with a global ask box and role
switcher, header with a client logo slot, section navigation (Dashboard, GL & Reconciliation, Financial Close, Cash Flow,
Governance, Platform), KPI cards, detail drawers and an ask-the-agent panel. The logo slot is empty by default; click it
to load an image, which is kept in that browser only. Reviews recorded in the standalone demo are also kept in the
browser; with the backend running they are stored and audited through `/api/v1/reviews`.

## Reporting currency (INR) and drill-down

Every amount column in another currency has an INR column beside it. Rates are maintained per fiscal period with two
rate types (`/api/v1/exchange-rates`, seeded from `backend/app/rules/exchange_rates.json`):

- **Closing rate** of the period: balance sheet balances, open items, clearing items, cash estimates, working capital.
- **Average rate** of the period: P&L activity, period debits and credits, postings and cost centre movements.

Prior-period figures use the prior period's rate, so a change shown in INR includes the rate effect. If a period has no
rate, the latest earlier rate is used and marked as carried forward. Finance Manager and Platform Administrator can
change or add rates in Platform > Administration; changes are audited. Ledger amounts are never altered, and INR values
are a reporting view calculated in the UI, not a group-currency ledger.

The executive dashboard is a fixed grid of eight bar charts plus the high-severity exceptions table. Selecting a bar or
row highlights it and opens the right-hand side panel (title, summary, records, CSV download), the same pattern as the
P2P and O2C suites; no chart moves. Selecting a record in the panel opens it with a "Back to" link to the list.

## Ask the agent: free-form questions

The question box is rule-based. No language model chooses the answer, so it recognises topics and named objects, not
open conversation. Routing order (`resolve` in `backend/app/agents/core.py`):

1. Requests to post, reverse, clear, pay, approve, release, sign off, open or close a period, or change master data,
   rules or rates are refused and audited. So is text telling the agent to ignore its instructions.
2. "What can you answer" (or "help") returns the topic list.
3. A named object returns its standard view: accounting document (ten digits), customer or supplier (number or
   name), close task (for example GL02), GL account number.
4. Topic keywords: 23 topics, including six added for free-form questions (GL balances, intercompany, subledger to GL,
   what customers owe, customer payment behaviour, exchange rates to INR).
5. A GL account named by its description ("purchase price variance", "salaries"). If several accounts match, the agent
   lists them and asks which one.
6. Otherwise the agent says it could not map the question and offers up to three closest topics. It never guesses.

A role only has objects recognised that its tools could show it. The standalone demo applies the same routing table
(`frontend/src/route.ts`); check with:

    python backend/scripts/route_cases.py > cases.json
    cd frontend && node scripts/route-parity.mjs ../cases.json

Open-ended conversation would need an approved language model to choose the tool; figures would still come from the tools.

## Layout

    backend/app/sap/        read-only SAP port, mock adapter + synthetic data generator, ECC/S4 placeholders
    backend/app/calc/       deterministic calculations (Decimal): GL, reconciliation, cash, close
    backend/app/rules/      configurable business rules (JSON), resolved per company code
    backend/app/tools.py    15 tool contracts with validation, authorisation and audit
    backend/app/agents/     the three agents: routing, facts, tables, recommendations
    backend/app/llm.py      model provider abstraction, mock provider, narrative number guard
    backend/contracts/      frozen tool contracts (input and result schemas)
    backend/tests/          hand-checked calculation tests and platform tests
    frontend/src/           React + TypeScript finance workspace

## Design rules the code enforces

- No write path: the SAP port has no posting, clearing, payment or master-data method.
- Every number comes from the calculation service. The model provider only words computed facts, and a
  narrative containing a number that is not in the facts is rejected.
- Thresholds live in `backend/app/rules/default_rules.json`. The values there are placeholders.
- Amounts in different currencies are never added. Cross-currency comparison needs a named rate set.
- Every tool call is authorised by role and company code and written to the audit table.

## Known gaps

- Authentication is a demo header. Identity provider integration is not built.
- Only the mock model provider is tested. The OpenAI-compatible provider is written but has never been called.
- Orchestration is a plain deterministic pipeline, not LangGraph. Agents need no multi-step planning yet;
  LangGraph remains an option when approvals and write-back workflows arrive.
- No ECC connectivity of any kind has been attempted.

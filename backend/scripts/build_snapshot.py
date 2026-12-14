"""Build the offline snapshot used by the clickable demo page.

The demo page has no backend. This script runs every tool and every agent
intent through the real executor (authorisation, audit, rules) for each
company code and period, and stores the results. The demo therefore shows
exactly what the API returns for the synthetic data set.

Usage: python scripts/build_snapshot.py [output.json]
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from app.agents.core import AGENTS, INTENTS, ask, routing_table, sample_questions
from app.domain import to_plain
from app.sap.mock import PLANTED_SCENARIOS
from app.security import ROLE_TOOLS, User, demo_users
from app.tools import TOOLS, Services, execute, manifest, reference_index

svc = Services.from_env()
ccs = svc.port.company_codes()
user = User("analyst.demo", "Demo Finance Analyst", "Finance Analyst", frozenset(c.code for c in ccs))
SKIP = {"get_gl_line_items", "get_accounting_document"}       # derived in the browser from the compact line store

tools, answers, directory = {}, {}, {}
for cc in ccs:
    for fy, p in svc.port.available_periods(cc.code):
        base = {"company_code": cc.code, "fiscal_year": fy, "period": p}
        for name in TOOLS:
            if name in SKIP:
                continue
            res = execute(svc, user, name, base)
            tools[f"{name}|{cc.code}|{p}"] = res["result"]
            if name in ("get_receivables_summary", "get_payables_summary"):
                for c in res["result"]["by_document_currency"]:
                    tools[f"{name}|{cc.code}|{p}|{c['currency']}"] = execute(svc, user, name, {**base, "document_currency": c["currency"]})["result"]
        for intent, spec in INTENTS.items():
            answers[f"{intent}|{cc.code}|{p}"] = ask(svc, user, spec[2], cc.code, fy, p, intent=intent)
        # Named objects a free-form question can refer to. Documents are answered in the browser from the line store.
        idx = directory[f"{cc.code}|{p}"] = reference_index(svc, user, cc.code, fy, p)
        for no, name in idx["accounts"]:
            answers[f"account_detail:{no}|{cc.code}|{p}"] = ask(svc, user, f"account {no}", cc.code, fy, p, intent="account_detail", arg=no)
        for pid, name, kind in idx["partners"]:
            answers[f"partner_items:{kind}:{pid}|{cc.code}|{p}"] = ask(svc, user, pid, cc.code, fy, p, intent="partner_items", arg=f"{kind}:{pid}")
        for key in idx["tasks"]:
            answers[f"close_task:{key}|{cc.code}|{p}"] = ask(svc, user, key, cc.code, fy, p, intent="close_task", arg=key)

# Keep the demo file small: named-object answers keep only the fields their tables show, and the exchange-rate
# answer is built in the browser from the rates maintained there.
KEEP = {"name", "ref", "fiscal_year"}
for k, ans in answers.items():
    if k.split("|")[0].split(":")[0] in ("account_detail", "partner_items", "close_task"):
        for t in ans["tables"]:
            cols = {c["key"] for c in t["columns"]} | KEEP
            t["rows"] = [{f: v for f, v in row.items() if f in cols} for row in t["rows"]]
answers = {k: v for k, v in answers.items() if not k.startswith("exchange_rates|")}

ds = svc.port.ds
headers, lines = {c.code: {} for c in ccs}, {c.code: [] for c in ccs}
for (cc, fy, doc), h in ds.headers.items():
    headers[cc][doc] = [h.doc_type, h.posting_date.isoformat(), h.document_date.isoformat(), h.period, h.reference, h.header_text, h.user, h.source, h.doc_currency]
for l in ds.lines:
    if (l.company_code, l.fiscal_year, l.doc_no, l.line_no) in ds.extract_missing:
        continue
    lines[l.company_code].append([l.doc_no, l.line_no, l.gl_account, str(l.signed_local), str(l.signed_doc), l.cost_centre, l.profit_centre,
                                  l.customer or l.vendor or l.trading_partner, l.text if l.text != ds.headers[(l.company_code, l.fiscal_year, l.doc_no)].header_text else None,
                                  l.clearing_doc, l.clearing_date.isoformat() if l.clearing_date else None])

snapshot = {
    "meta": {"user": {"id": user.user_id, "name": user.name, "role": user.role}, "data_label": svc.data_label,
             "source_system": svc.port.source_system, "today": svc.port.today().isoformat(),
             "rules_version": svc.rules.version, "rules_status": svc.rules.config.get("status"),
             "company_codes": [{"code": c.code, "name": c.name, "currency": c.currency, "country": c.country,
                                "periods": [{"fiscal_year": fy, "period": p} for fy, p in svc.port.available_periods(c.code)]} for c in ccs],
             "agents": AGENTS, "sample_questions": sample_questions(), "model_provider": svc.llm.name},
    "routing": routing_table(), "directory": directory,
    "manifest": manifest(),
    "roles": {r: sorted(t) for r, t in ROLE_TOOLS.items()},
    "users": {k: v for k, v in demo_users().items() if k != "analyst.eu"},
    "rules": {c.code: svc.rules.resolve(company_code=c.code, currency=c.currency) for c in ccs},
    "planted_scenarios": PLANTED_SCENARIOS,
    "exchange_rates": svc.audit.exchange_rates(),
    "accounts": [[a.account, a.name] for a in svc.port.gl_accounts(ccs[0].code)],
    "tools": tools, "answers": answers, "headers": headers, "lines": lines,
    "audit_sample": svc.audit.recent(12),
}
out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "frontend" / "public" / "snapshot.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(to_plain(snapshot), separators=(",", ":")))
print(f"wrote {out}: {out.stat().st_size / 1024:.0f} KB, {len(tools)} tool results, {len(answers)} agent answers")

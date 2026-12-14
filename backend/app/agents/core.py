"""The three finance agents.

An agent run is a fixed, deterministic pipeline, not free-form model reasoning:

  route question -> authorise -> call tools (each authorised and audited)
  -> assemble facts, tables, findings and recommendations from tool results
  -> ask the model provider to word the facts -> guard the wording
  -> audit the execution -> return.

Agents never read SAP directly and never compute a financial figure: every
number in an answer comes from a tool result.
"""
from __future__ import annotations

import re
import time
import uuid
from decimal import Decimal

from ..llm import guard_narrative
from ..security import User
from ..tools import ACTIONS, Services, ToolError, execute, reference_index

AGENTS = {
    "gl_reconciliation": "GL and Reconciliation Intelligence",
    "financial_close": "Financial Close Intelligence",
    "cash_flow": "Cash Flow and Working Capital Intelligence",
}


def money(v, ccy: str) -> str:
    if v is None:
        return "n/a"
    return f"{ccy} {Decimal(str(v)):,.2f}"


def col(key, label, kind="text"):
    return {"key": key, "label": label, "kind": kind}


class Run:
    """One agent execution: carries context, collects tool calls and builds the answer."""

    def __init__(self, svc: Services, user: User, cc: str, fy: int, period: int, execution_id: str):
        self.svc, self.user, self.cc, self.fy, self.period, self.id = svc, user, cc, fy, period, execution_id
        self.tools_called: list[dict] = []
        self.facts: list[str] = []
        self.tables: list[dict] = []
        self.findings: list[dict] = []
        self.recommendations: list[dict] = []
        self.calculations: list[dict] = []
        self.limitations: list[str] = []

    @property
    def scope(self) -> str:
        return f"{self.cc}, period {self.period:02d}/{self.fy}"

    def call(self, tool: str, **extra) -> dict:
        env = execute(self.svc, self.user, tool,
                      {"company_code": self.cc, "fiscal_year": self.fy, "period": self.period, **extra}, parent_id=self.id)
        self.tools_called.append({"tool": tool, "audit_id": env["audit_id"]})
        return env["result"]

    def fact(self, text: str):
        self.facts.append(text)

    def table(self, title, columns, rows, note=None):
        self.tables.append({"title": title, "columns": columns, "rows": rows, "note": note})

    def calc(self, rule_id, name, formula):
        self.calculations.append({"rule_id": rule_id, "name": name, "formula": formula})

    def recommend_from(self, exceptions: list[dict]):
        seen: dict[str, dict] = {}
        for e in exceptions:
            r = seen.setdefault(e["category"], {"action": ACTIONS[e["category"]], "basis": [], "refs": []})
            r["basis"].append(e["id"])
            r["refs"].extend(x for x in e["refs"] if x not in r["refs"])
        self.recommendations.extend(seen.values())
        self.findings.extend(exceptions)

    def exceptions(self, categories=None) -> list[dict]:
        ex = self.call("get_financial_exceptions")["exceptions"]
        return [e for e in ex if categories is None or e["category"] in categories]


CANDIDATE_NOTE = "Flagged items are candidates for investigation. They are not evidence of an error or of fraud."


# ----------------------------------------------------------------------------- GL and Reconciliation
def unusual_postings(r: Run):
    up = r.call("identify_unusual_postings")
    mv = r.call("analyse_gl_movements")
    ccy = up["currency"]
    c = up["candidates"]
    r.fact(f"{len(c)} of {up['documents_evaluated']} accounting documents in {r.scope} match at least one unusual-posting rule.")
    for x in c[:3]:
        r.fact(f"Document {x['doc_no']} ({money(x['amount'], ccy)}, posted {x['posting_date']} by {x['user']}) matches "
               + ", ".join(f"{f['rule_id']} {f['name']}" for f in x["rules_fired"]) + ".")
    sig = [m for m in mv["rows"] if m["significant"]]
    r.fact(f"{len(sig)} GL accounts moved beyond the configured thresholds against the prior period.")
    r.table("Unusual posting candidates", [col("doc_no", "Document", "doc"), col("posting_date", "Posting date", "date"),
            col("user", "User"), col("amount", f"Amount ({ccy})", "money"), col("rules", "Rules fired")],
            [{**x, "rules": "; ".join(f"{f['rule_id']}: {f['detail']}" for f in x["rules_fired"])} for x in c])
    r.table("Accounts beyond movement thresholds", MOVEMENT_COLS(ccy), sig)
    r.calc("UP-01..UP-07", "Unusual posting rules", "Each enabled rule is evaluated per document with the parameters resolved for the company code.")
    r.calc("MV-01 / MV-02", "Movement significance", "abs(change) >= absolute threshold AND abs(change %) >= percent threshold")
    r.recommend_from(r.exceptions({"unusual_posting"}))
    r.limitations.append(CANDIDATE_NOTE)
    return "Unusual GL movements and postings"


def MOVEMENT_COLS(ccy):
    return [col("gl_account", "Account", "account"), col("name", "Name"), col("basis", "Basis"),
            col("current", f"Current ({ccy})", "money"), col("prior", f"Prior ({ccy})", "money"),
            col("change", f"Change ({ccy})", "money"), col("change_pct", "Change %", "pct")]


def significant_movements(r: Run):
    mv = r.call("analyse_gl_movements")
    ccy = mv["currency"]
    sig = sorted([m for m in mv["rows"] if m["significant"]], key=lambda m: -abs(Decimal(m["change"])))
    r.fact(f"{len(sig)} of {len(mv['rows'])} GL accounts in {r.scope} changed beyond the configured thresholds.")
    for m in sig[:3]:
        pc = f" ({m['change_pct']}%)" if m["change_pct"] is not None else " (no prior value)"
        r.fact(f"{m['gl_account']} {m['name']}: {m['basis']} moved by {money(m['change'], ccy)}{pc}, from {money(m['prior'], ccy)} to {money(m['current'], ccy)}.")
    bad = [m["gl_account"] for m in mv["rows"] if m["data_incomplete"]]
    if bad:
        r.fact(f"Source data is incomplete for account(s) {', '.join(bad)}; treat their figures with caution.")
    if not mv["prior_period_available"]:
        r.fact("No prior period is loaded, so P&L accounts cannot be compared.")
    r.table("Significant movements", MOVEMENT_COLS(ccy), sig,
            note="P&L accounts compare period activity; balance sheet accounts compare closing balances. Credits are negative.")
    r.calc("MV-01", "P&L significance", "abs(activity - prior activity) >= pl_abs AND abs(change %) >= pl_pct")
    r.calc("MV-02", "Balance sheet significance", "abs(closing - prior closing) >= bs_abs AND abs(change %) >= bs_pct")
    r.recommend_from(r.exceptions({"significant_movement", "data_quality"}))
    r.limitations.append("Thresholds are placeholder configuration values, not approved materiality limits.")
    return "Accounts with significant balance changes"


def unreconciled_items(r: Run):
    rc = r.call("get_open_reconciliation_items")
    ccy = rc["currency"]
    for a in rc["accounts"]:
        r.fact(f"{a['gl_account']} {a['name']} has {a['open_count']} open items netting to {money(a['net_amount'], ccy)}; "
               f"{a['aged_count']} are older than {rc['aged_threshold_days']} days (oldest {a['oldest_days']} days).")
    for s in rc["subledger_vs_gl"]:
        if s["status"] == "reconciled":
            r.fact(f"{s['type']} subledger open items ({money(s['subledger_total'], ccy)}) agree with reconciliation account {s['gl_account']}.")
        else:
            r.fact(f"{s['type']} subledger open items ({money(s['subledger_total'], ccy)}) differ from reconciliation account {s['gl_account']} "
                   f"({money(s['gl_balance'], ccy)}) by {money(s['difference'], ccy)}; {len(s['items_without_gl_document'])} open item(s) have no GL document in the extract.")
    for p in rc["intercompany"]:
        if p["comparable"]:
            cv = p["conversion"]
            r.fact(f"Intercompany: {p['receivable']['company_code']} receivable {money(p['receivable']['balance'], p['receivable']['currency'])} against "
                   f"{p['payable']['company_code']} payable {money(p['payable']['balance'], p['payable']['currency'])}, converted with rate set {cv['rate_set']} to "
                   f"{money(cv['payable_converted'], cv['to'])}: difference {money(p['difference'], cv['to'])}.")
        else:
            r.fact("An intercompany pair could not be compared because no approved conversion method is configured.")
    r.table("Clearing accounts", [col("gl_account", "Account", "account"), col("name", "Name"), col("open_count", "Open items", "num"),
            col("net_amount", f"Net ({ccy})", "money"), col("aged_count", "Aged items", "num"), col("oldest_days", "Oldest (days)", "num")], rc["accounts"])
    r.table("Subledger to GL", [col("type", "Subledger"), col("gl_account", "Recon account", "account"),
            col("subledger_total", f"Open items ({ccy})", "money"), col("gl_balance", f"GL balance ({ccy})", "money"),
            col("difference", f"Difference ({ccy})", "money"), col("status", "Status")], rc["subledger_vs_gl"])
    r.table("Oldest open clearing items", [col("gl_account", "Account", "account"), col("doc_no", "Document", "doc"),
            col("posting_date", "Posted", "date"), col("age_days", "Age (days)", "num"), col("amount", f"Amount ({ccy})", "money"), col("text", "Text")],
            rc["items"][:12])
    r.calc("RC-01", "Open clearing item ageing", "age = key date - posting date; open if not cleared on or before the key date")
    r.calc("RC-02", "Subledger to GL", "difference = sum of open subledger items at period end - reconciliation account closing balance")
    r.calc("RC-03", "Intercompany", "difference = receivable - payable converted with the configured rate set at period end")
    r.recommend_from(r.exceptions({"subledger_difference", "aged_clearing_items", "intercompany_difference"}))
    return "Unreconciled and open reconciliation items"


def period_comparison(r: Run):
    mv = r.call("analyse_gl_movements")
    ccy = mv["currency"]
    rows = sorted([m for m in mv["rows"] if m["change"] is not None and Decimal(m["change"]) != 0], key=lambda m: -abs(Decimal(m["change"])))
    r.fact(f"{len(rows)} of {len(mv['rows'])} GL accounts in {r.scope} changed against the prior period; {mv['significant_count']} beyond the configured thresholds.")
    for m in rows[:3]:
        r.fact(f"{m['gl_account']} {m['name']}: {money(m['prior'], ccy)} to {money(m['current'], ccy)} ({m['basis']}).")
    r.table("Period-on-period comparison", MOVEMENT_COLS(ccy) + [col("significant", "Beyond threshold", "flag")], rows)
    r.calc("CALC-GL-01", "Balances", "closing = opening + debits - credits, from period totals")
    r.limitations.append("P&L accounts compare period activity; balance sheet accounts compare closing balances.")
    return "Balances against the prior period"


def open_exceptions(r: Run):
    ex = r.call("get_financial_exceptions")
    c = ex["counts"]
    r.fact(f"{ex['total']} open financial exceptions in {r.scope}: {c['high']} high, {c['medium']} medium, {c['low']} low.")
    cats: dict[str, int] = {}
    for e in ex["exceptions"]:
        cats[e["category"]] = cats.get(e["category"], 0) + 1
    r.fact("By category: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(cats.items(), key=lambda kv: -kv[1])) + ".")
    r.table("Open financial exceptions", EXC_COLS, ex["exceptions"])
    r.recommend_from(ex["exceptions"])
    r.limitations.append(CANDIDATE_NOTE)
    return "Open financial exceptions"


EXC_COLS = [col("id", "ID"), col("severity", "Severity", "sev"), col("category", "Category", "cat"), col("title", "Exception"),
            col("rule_id", "Rule"), col("suggested_action", "Suggested action")]


def cost_centre_changes(r: Run):
    cc = r.call("analyse_cost_centre_movements")
    ccy = cc["currency"]
    if not cc["rows"]:
        r.fact("No cost centre postings exist for this period.")
        return "Cost centre changes"
    top = cc["rows"][0]
    r.fact(f"The largest change in {r.scope} is cost centre {top['cost_centre']} {top['name']}: {money(top['current'], ccy)} against {money(top['prior'], ccy)} in the prior period, a change of {money(top['change'], ccy)}.")
    for a in sorted(top["accounts"], key=lambda a: -abs(Decimal(a["change"] or 0)))[:2]:
        r.fact(f"Within it, {a['gl_account']} {a['name']} moved by {money(a['change'], ccy)}.")
    r.fact("Largest documents: " + ", ".join(f"{d['doc_no']} ({money(d['amount'], ccy)})" for d in top["top_documents"]) + ".")
    r.table("Cost centres", [col("cost_centre", "Cost centre"), col("name", "Name"), col("current", f"Current ({ccy})", "money"),
            col("prior", f"Prior ({ccy})", "money"), col("change", f"Change ({ccy})", "money"), col("change_pct", "Change %", "pct")], cc["rows"])
    r.table(f"Accounts in cost centre {top['cost_centre']}", [col("gl_account", "Account", "account"), col("name", "Name"),
            col("current", f"Current ({ccy})", "money"), col("prior", f"Prior ({ccy})", "money"), col("change", f"Change ({ccy})", "money")], top["accounts"])
    r.calc("CALC-GL-04", "Cost centre movement", "sum of signed line items per cost centre and account, current period minus prior period")
    return "Major changes by cost centre"


# ----------------------------------------------------------------------------- Financial Close
TASK_COLS = [col("task_key", "Task"), col("name", "Name"), col("owner_role", "Owner role"), col("due_date", "Due", "date"),
             col("status", "Status", "status"), col("days_overdue", "Days overdue", "num"), col("blocked", "Waiting on")]


def _tasks(rows):
    return [{**t, "blocked": ", ".join(t["blocked_by"])} for t in rows]


def close_status(r: Run):
    st = r.call("get_financial_close_status")
    if not st["data_available"]:
        r.fact(st["message"])
    else:
        s = st["summary"]
        r.fact(f"Close for {r.scope} is {s['progress_pct']}% complete as of {st['as_of']}: {s['completed']} of {s['total']} tasks completed, "
               f"{s['in_progress']} in progress, {s['not_started']} not started.")
        r.fact(f"{s['overdue']} tasks are overdue and {s['blocked']} are waiting on an incomplete predecessor; {s['reconciliation_pending']} reconciliation tasks are pending.")
        for m in st["milestones"]:
            r.fact(f"Milestone '{m['milestone']}' (due {m['due_date']}): {m['status']}.")
        r.table("Progress by phase", [col("phase", "Phase"), col("completed", "Completed", "num"), col("total", "Tasks", "num"),
                col("overdue", "Overdue", "num"), col("progress_pct", "Progress %", "pct")], st["by_phase"])
        r.table("Close tasks", TASK_COLS, _tasks(st["tasks"]))
    r.table("Close progress by company code", [col("company_code", "Company code"), col("name", "Name"), col("progress", "Progress %", "pct"),
            col("completed", "Completed", "num"), col("total", "Tasks", "num"), col("overdue", "Overdue", "num"), col("note", "Note")],
            [{"company_code": b["company_code"], "name": b["name"],
              **({"progress": b["summary"]["progress_pct"], "completed": b["summary"]["completed"], "total": b["summary"]["total"],
                  "overdue": b["summary"]["overdue"], "note": ""} if b["data_available"] else
                 {"progress": None, "completed": None, "total": None, "overdue": None, "note": "No close-task data"})}
             for b in st["by_company_code"]])
    r.calc("CL-STAT", "Close progress", "progress % = completed tasks / total tasks; overdue = not completed and due date before the as-of date")
    r.recommend_from(r.exceptions({"close_overdue", "close_data_missing"}))
    return "Month-end close status"


def overdue_tasks(r: Run):
    oc = r.call("identify_overdue_close_tasks")
    if not oc["data_available"]:
        r.fact(oc["message"])
    else:
        r.fact(f"{len(oc['overdue_tasks'])} close tasks in {r.scope} are overdue as of {oc['as_of']}.")
        for t in oc["overdue_tasks"][:4]:
            r.fact(f"{t['task_key']} {t['name']} ({t['owner_role']}) was due {t['due_date']} and is {t['days_overdue']} day(s) overdue"
                   + (f", waiting on {', '.join(t['blocked_by'])}" if t["blocked_by"] else "") + ".")
        for b in oc["bottlenecks"]:
            r.fact(f"Recurring bottleneck: {b['task_key']} {b['name']} was late in {b['late_in_periods']} of the last {b['periods_checked']} periods checked.")
        r.table("Overdue close tasks", TASK_COLS, _tasks(oc["overdue_tasks"]))
        r.table("Tasks waiting on a predecessor", TASK_COLS, _tasks(oc["blocked_tasks"]))
        r.table("Recurring bottlenecks", [col("task_key", "Task"), col("name", "Name"), col("late_in_periods", "Late periods", "num"),
                col("detail", "Occurrences")],
                [{**b, "detail": ", ".join(f"{o['period']}: {o['days_late']}d ({o['state']})" for o in b["occurrences"])} for b in oc["bottlenecks"]])
    r.calc("CL-BOT", "Recurring bottleneck", "task late in at least the configured number of the last configured periods")
    r.recommend_from(r.exceptions({"close_overdue", "close_bottleneck", "close_data_missing"}))
    return "Overdue close activities"


def pending_reconciliations(r: Run):
    oc = r.call("identify_overdue_close_tasks")
    rc = r.call("get_open_reconciliation_items")
    ccy = rc["currency"]
    if not oc["data_available"]:
        r.fact(oc["message"])
    else:
        p = oc["pending_reconciliation_tasks"]
        r.fact(f"{len(p)} reconciliation tasks in {r.scope} are not yet completed; {sum(1 for t in p if t['overdue'])} of them are overdue.")
        r.table("Pending reconciliation tasks", TASK_COLS, _tasks(p))
    for a in rc["accounts"]:
        r.fact(f"{a['gl_account']} {a['name']}: {a['open_count']} open items, {a['aged_count']} aged, net {money(a['net_amount'], ccy)}.")
    diffs = [s for s in rc["subledger_vs_gl"] if s["status"] != "reconciled"]
    r.fact(f"{len(diffs)} subledger-to-GL comparison(s) show a difference." if diffs else "AR and AP subledgers agree with their reconciliation accounts.")
    r.table("Reconciliation position", [col("gl_account", "Account", "account"), col("name", "Name"), col("open_count", "Open items", "num"),
            col("aged_count", "Aged", "num"), col("net_amount", f"Net ({ccy})", "money")], rc["accounts"])
    r.recommend_from(r.exceptions({"subledger_difference", "aged_clearing_items", "intercompany_difference", "close_data_missing"}))
    return "Pending reconciliation tasks"


CLOSE_CATS = {"close_overdue", "close_data_missing", "close_bottleneck", "subledger_difference", "intercompany_difference",
              "aged_clearing_items", "data_quality"}


def close_exceptions(r: Run):
    ex = r.exceptions(CLOSE_CATS)
    hi = sum(1 for e in ex if e["severity"] == "high")
    r.fact(f"{len(ex)} open exceptions affect the close for {r.scope}; {hi} are high severity.")
    for e in ex[:4]:
        r.fact(e["title"] + ".")
    r.table("Open financial close exceptions", EXC_COLS, ex)
    r.recommend_from(ex)
    r.limitations.append(CANDIDATE_NOTE)
    return "Open financial close exceptions"


def period_end_summary(r: Run):
    st = r.call("get_financial_close_status")
    ex = r.call("get_financial_exceptions")
    rc = r.call("get_open_reconciliation_items")
    mv = r.call("analyse_gl_movements")
    bs = r.call("get_gl_balance_summary")
    ccy = rc["currency"]
    if st["data_available"]:
        s = st["summary"]
        r.fact(f"Close for {r.scope}: {s['progress_pct']}% complete as of {st['as_of']}, {s['overdue']} tasks overdue, {s['reconciliation_pending']} reconciliation tasks pending.")
    else:
        r.fact(st["message"])
    r.fact(f"Ledger: period debits {money(bs['totals']['debit'], ccy)} and credits {money(bs['totals']['credit'], ccy)} "
           + ("agree" if bs["totals"]["period_debits_equal_credits"] else "do not agree") + f"; {len(bs['data_quality'])} data completeness issue(s).")
    r.fact(f"Movements: {mv['significant_count']} accounts beyond the configured thresholds.")
    for s_ in rc["subledger_vs_gl"]:
        r.fact(f"{s_['type']} subledger to GL: {s_['status']}" + (f", difference {money(s_['difference'], ccy)}" if s_["status"] != "reconciled" else "") + ".")
    c = ex["counts"]
    r.fact(f"Open exceptions: {c['high']} high, {c['medium']} medium, {c['low']} low.")
    if st["data_available"]:
        r.table("Progress by phase", [col("phase", "Phase"), col("completed", "Completed", "num"), col("total", "Tasks", "num"),
                col("overdue", "Overdue", "num"), col("progress_pct", "Progress %", "pct")], st["by_phase"])
    r.table("High severity exceptions", EXC_COLS, [e for e in ex["exceptions"] if e["severity"] == "high"])
    r.table("Significant movements", MOVEMENT_COLS(ccy), [m for m in mv["rows"] if m["significant"]])
    r.recommend_from([e for e in ex["exceptions"] if e["severity"] == "high"])
    r.limitations.append("This summary supports the controller's review. It is not a sign-off and approves nothing.")
    return "Period-end finance summary"


# ----------------------------------------------------------------------------- Cash Flow and Working Capital
ESTIMATE_NOTE = "Figures are estimates from open items and payment history only. They are not a cash forecast."
ITEM_COLS = lambda ccy, who: [col("doc_no", "Document", "doc"), col("name", who), col("due_date", "Due", "date"),
                              col("days_overdue", "Days overdue", "num"), col("amount", f"Amount ({ccy})", "money"), col("bucket", "Bucket")]
BUCKET_COLS = lambda ccy: [col("bucket", "Bucket"), col("count", "Items", "num"), col("amount", f"Amount ({ccy})", "money")]


def payable_exposure(r: Run):
    ap = r.call("get_payables_summary")
    out = r.call("calculate_expected_cash_outflows")
    ccy = ap["currency"]
    r.fact(f"Open payables for {r.scope} total {money(ap['total_open'], ccy)} across {ap['open_count']} items at {ap['key_date']}; {money(ap['overdue_total'], ccy)} is already past due.")
    r.fact(f"Estimated supplier payments in the next {out['horizon_days']} days: {money(out['horizon_total'], ccy)}; a further {money(out['beyond_horizon']['amount'], ccy)} falls beyond the horizon.")
    r.table("Payables by ageing bucket", BUCKET_COLS(ccy), ap["buckets"])
    r.table("Estimated outflows by week (ESTIMATE)", [col("label", "Week"), col("count", "Items", "num"), col("amount", f"Amount ({ccy})", "money")], out["buckets"])
    r.calc("AG-01", "Open item ageing", "days overdue = key date - due date; bucketed by configured boundaries")
    r.calc("CF-OUT-01", "Expected outflow date", "first configured payment-run weekday on or after the due date")
    r.limitations.extend(out["assumptions"] + [ESTIMATE_NOTE])
    return "Upcoming payable exposure"


def overdue_receivables(r: Run):
    ar = r.call("get_receivables_summary")
    ccy = ar["currency"]
    over = [i for i in ar["items"] if i["days_overdue"] > 0]
    r.fact(f"{ar['overdue_count']} receivable items in {r.scope} are overdue at {ar['key_date']}, totalling {money(ar['overdue_total'], ccy)} "
           f"({ar['overdue_share_pct']}% of open receivables of {money(ar['total_open'], ccy)}).")
    for p in sorted(ar["by_partner"], key=lambda p: -Decimal(p["overdue"]))[:3]:
        r.fact(f"{p['name']} ({p['partner']}): {money(p['overdue'], ccy)} overdue, oldest {p['max_days_overdue']} days.")
    if len(ar["by_document_currency"]) > 1:
        r.fact("Open items exist in document currencies " + ", ".join(c["currency"] for c in ar["by_document_currency"]) + "; totals here are in company code currency.")
    r.table("Receivables by ageing bucket", BUCKET_COLS(ccy), ar["buckets"])
    r.table("Overdue receivable items", ITEM_COLS(ccy, "Customer"), over[:25], note=f"Showing {min(len(over), 25)} of {len(over)} overdue items, oldest first.")
    r.table("Overdue by customer", [col("partner", "Customer"), col("name", "Name"), col("overdue", f"Overdue ({ccy})", "money"),
            col("open", f"Open ({ccy})", "money"), col("max_days_overdue", "Oldest (days)", "num")],
            sorted([p for p in ar["by_partner"] if Decimal(p["overdue"]) > 0], key=lambda p: -Decimal(p["overdue"])))
    r.calc("AG-01", "Open item ageing", "days overdue = key date - due date; bucketed by configured boundaries")
    r.limitations.append("Collection prioritisation and dunning belong to the O2C AR and Collections agent.")
    return "Overdue receivables"


def expected_inflows(r: Run):
    inf = r.call("calculate_expected_cash_inflows")
    ccy = inf["currency"]
    hc = inf["history_coverage"]
    r.fact(f"ESTIMATE: receipts of {money(inf['horizon_total'], ccy)} are expected in the {inf['horizon_days']} days after {inf['key_date']} for {r.scope}.")
    r.fact(f"{money(inf['overdue_timing_uncertain']['amount'], ccy)} across {inf['overdue_timing_uncertain']['count']} items is already overdue and is not dated; "
           f"{money(inf['beyond_horizon']['amount'], ccy)} is expected beyond the horizon.")
    r.fact(f"{hc['with_sufficient_history']} of {hc['customers_with_open_items']} customers with open items have at least {hc['min_history_items']} cleared items of payment history"
           + (f"; {', '.join(hc['without_sufficient_history'])} use the company code average of {hc['company_code_avg_days_late']} days late." if hc["without_sufficient_history"] else "."))
    r.table("Estimated inflows by week (ESTIMATE)", [col("label", "Week"), col("count", "Items", "num"), col("amount", f"Amount ({ccy})", "money"),
            col("high", "High confidence", "money"), col("medium", "Medium confidence", "money")], inf["buckets"])
    r.table("Items behind the estimate", [col("doc_no", "Document", "doc"), col("name", "Customer"), col("due_date", "Due", "date"),
            col("expected_date", "Expected", "date"), col("amount", f"Amount ({ccy})", "money"), col("confidence", "Confidence"), col("basis", "Basis")],
            [i for i in inf["items"] if i["expected_date"]][:25], note="First 25 dated items by expected date.")
    r.calc("CF-IN-01", "Expected inflow date", "due date + customer's average historical days late; fallback to company code average, then due date")
    r.limitations.extend(inf["assumptions"] + [ESTIMATE_NOTE])
    return "Expected inflows"


def supplier_obligations(r: Run):
    out = r.call("calculate_expected_cash_outflows")
    ccy = out["currency"]
    top = out["by_supplier"][:5]
    r.fact(f"ESTIMATE: supplier payments of {money(out['horizon_total'], ccy)} fall in the {out['horizon_days']} days after {out['key_date']} for {r.scope}.")
    for s in top[:3]:
        r.fact(f"{s['name']} ({s['partner']}): {money(s['amount'], ccy)} across {s['items']} items.")
    r.fact(f"{money(out['overdue_awaiting_release']['amount'], ccy)} across {out['overdue_awaiting_release']['count']} items is already due and awaits payment release.")
    r.table("Suppliers by upcoming obligation (ESTIMATE)", [col("partner", "Supplier"), col("name", "Name"), col("items", "Items", "num"),
            col("amount", f"Amount ({ccy})", "money")], out["by_supplier"])
    r.table("Estimated outflows by week (ESTIMATE)", [col("label", "Week"), col("count", "Items", "num"), col("amount", f"Amount ({ccy})", "money")], out["buckets"])
    r.calc("CF-OUT-01", "Expected outflow date", "first configured payment-run weekday on or after the due date")
    r.limitations.extend(out["assumptions"] + [ESTIMATE_NOTE])
    return "Suppliers with upcoming obligations"


WC_COLS = lambda ccy: [col("label", "Period"), col("receivables", f"Receivables ({ccy})", "money"), col("payables", f"Payables ({ccy})", "money"),
                       col("inventory", f"Inventory ({ccy})", "money"), col("net_trade_working_capital", f"Net trade WC ({ccy})", "money"),
                       col("dso", "DSO", "num"), col("dpo", "DPO", "num"), col("dio", "DIO", "num")]


def _wc_rows(wc):
    return [{**t, "label": f"P{t['period']:02d}/{t['fiscal_year']}"} for t in wc["trend"]]


def working_capital(r: Run):
    wc = r.call("generate_working_capital_summary")
    ccy, c = wc["currency"], wc["current"]
    r.fact(f"Net trade working capital for {r.scope} is {money(c['net_trade_working_capital'], ccy)} at {c['key_date']}: receivables {money(c['receivables'], ccy)}, "
           f"inventory {money(c['inventory'], ccy)}, payables {money(c['payables'], ccy)}.")
    r.fact(f"DSO {c['dso']} days, DPO {c['dpo']} days, DIO {c['dio']} days, calculated on the period's revenue of {money(c['revenue'], ccy)} and cost of goods sold of {money(c['cogs'], ccy)}.")
    r.fact(f"{money(c['overdue_receivables'], ccy)} of receivables is past due.")
    r.table("Working capital indicators", WC_COLS(ccy), _wc_rows(wc))
    for k, f in wc["formulas"].items():
        rid, name = {"net_trade_working_capital": ("WC-01", "Net trade working capital"), "dso": ("WC-02", "DSO"),
                     "dpo": ("WC-03", "DPO"), "dio": ("WC-04", "DIO")}[k]
        r.calc(rid, name, f)
    r.limitations.extend(wc["notes"])
    return "Working capital exposure"


def ar_ap_trends(r: Run):
    wc = r.call("generate_working_capital_summary")
    ccy, t = wc["currency"], wc["trend"]
    first, last = t[0], t[-1]
    span = f"P{first['period']:02d} to P{last['period']:02d}/{last['fiscal_year']}"
    r.fact(f"Receivables for {r.cc} moved from {money(first['receivables'], ccy)} to {money(last['receivables'], ccy)} over {span}; overdue receivables from {money(first['overdue_receivables'], ccy)} to {money(last['overdue_receivables'], ccy)}.")
    r.fact(f"Payables moved from {money(first['payables'], ccy)} to {money(last['payables'], ccy)} over the same periods.")
    r.fact(f"Customers paid on average {last['avg_days_late_collections']} days after due date in P{last['period']:02d} ({last['collections_cleared']} items), against {first['avg_days_late_collections']} days in P{first['period']:02d}.")
    r.fact(f"Supplier payments cleared on average {last['avg_days_late_payments']} days after due date in P{last['period']:02d} ({last['payments_cleared']} items).")
    r.table("Receivable and payable trend", [col("label", "Period"), col("receivables", f"Receivables ({ccy})", "money"),
            col("overdue_receivables", f"Overdue AR ({ccy})", "money"), col("payables", f"Payables ({ccy})", "money"),
            col("avg_days_late_collections", "Avg days late (collections)", "num"), col("avg_days_late_payments", "Avg days after due (payments)", "num"),
            col("dso", "DSO", "num"), col("dpo", "DPO", "num")], _wc_rows(wc))
    r.calc("CF-HIST", "Payment behaviour", "average of (clearing date - due date) for items cleared in the period")
    r.limitations.extend(wc["notes"])
    return "Receivable and payable trends"


# ----------------------------------------------------------------------------- routing
# ----------------------------------------------------------------------------- wider topics (free-form questions)
def gl_balances(r: Run):
    bs = r.call("get_gl_balance_summary")
    ccy, t = bs["currency"], bs["totals"]
    r.fact(f"{len(bs['rows'])} GL accounts carry a balance or postings in {r.scope}. Period debits {money(t['debit'], ccy)} and credits {money(t['credit'], ccy)} "
           + ("agree." if t["period_debits_equal_credits"] else "do not agree."))
    for x in sorted(bs["rows"], key=lambda x: -abs(Decimal(x["closing"])))[:3]:
        r.fact(f"{x['gl_account']} {x['name']}: closing balance {money(x['closing'], ccy)}.")
    if bs["data_quality"]:
        r.fact(f"{len(bs['data_quality'])} data completeness issue(s) affect these balances.")
    r.table("GL balances", [col("gl_account", "Account", "account"), col("name", "Name"), col("closing", f"Closing ({ccy})", "money"),
            col("opening", f"Opening ({ccy})", "money"), col("debit", f"Debits ({ccy})", "money"), col("credit", f"Credits ({ccy})", "money"),
            col("account_type", "Type")], bs["rows"], note="Credits and credit balances are negative.")
    r.calc("CALC-GL-01", "Balances", "closing = opening + debits - credits, from period totals")
    return "GL balances"


def receivables_position(r: Run):
    ar = r.call("get_receivables_summary")
    ccy = ar["currency"]
    r.fact(f"Customers owe {money(ar['total_open'], ccy)} across {ar['open_count']} open items in {r.scope} at {ar['key_date']}; "
           f"{money(ar['overdue_total'], ccy)} ({ar['overdue_share_pct']}%) is overdue.")
    for p in sorted(ar["by_partner"], key=lambda p: -Decimal(p["open"]))[:3]:
        r.fact(f"{p['name']} ({p['partner']}): {money(p['open'], ccy)} open across {p['items']} items, {money(p['overdue'], ccy)} overdue.")
    r.table("Receivables by ageing bucket", BUCKET_COLS(ccy), ar["buckets"])
    r.table("Open receivables by customer", [col("partner", "Customer"), col("name", "Name"), col("items", "Items", "num"),
            col("open", f"Open ({ccy})", "money"), col("overdue", f"Overdue ({ccy})", "money"), col("max_days_overdue", "Oldest (days)", "num")],
            sorted(ar["by_partner"], key=lambda p: -Decimal(p["open"])))
    r.calc("AG-01", "Open item ageing", "days overdue = key date - due date; bucketed by configured boundaries")
    r.limitations.append("Totals are in company code currency. An ageing report is not a cash forecast.")
    return "Open receivables"


def payment_behaviour(r: Run):
    inf = r.call("calculate_expected_cash_inflows")
    hc = inf["history_coverage"]
    seen: dict[str, dict] = {}
    for i in sorted(inf["items"], key=lambda i: i["expected_date"] is None):       # prefer an item that carries an estimate
        seen.setdefault(i["partner"], {"partner": i["partner"], "name": i["name"], "history_items": i["history_items"],
                                       "assumed_days_late": i["assumed_days_late"], "confidence": i["confidence"],
                                       "basis": i["basis"] if i["expected_date"] else "all open items already overdue"})
    rows = sorted(seen.values(), key=lambda x: -Decimal(str(x["assumed_days_late"] or 0)))
    r.fact(f"{hc['with_sufficient_history']} of {hc['customers_with_open_items']} customers with open items in {r.scope} have at least {hc['min_history_items']} cleared items of payment history; "
           f"the company code average is {hc['company_code_avg_days_late']} days late.")
    for x in rows[:3]:
        r.fact(f"{x['name']} ({x['partner']}): {x['assumed_days_late']} days late on average across {x['history_items']} cleared items.")
    r.table("Payment behaviour by customer", [col("partner", "Customer"), col("name", "Name"), col("history_items", "Cleared items", "num"),
            col("assumed_days_late", "Average days late", "num"), col("basis", "Basis"), col("confidence", "Confidence")], rows,
            note="Negative days late mean the customer usually pays before the due date.")
    r.calc("CF-IN-01", "Expected inflow date", "due date + customer's average historical days late; fallback to company code average, then due date")
    r.limitations.append("Payment history covers cleared items in the loaded periods only.")
    return "Customer payment behaviour"


def intercompany(r: Run):
    rc = r.call("get_open_reconciliation_items")
    rows = []
    if not rc["intercompany"]:
        r.fact(f"No intercompany pair is configured for {r.cc}.")
    for p in rc["intercompany"]:
        a, b = p["receivable"], p["payable"]
        if p["comparable"]:
            cv = p["conversion"]
            r.fact(f"{a['company_code']} receivable {money(a['balance'], a['currency'])} (account {a['gl_account']}) against {b['company_code']} payable "
                   f"{money(b['balance'], b['currency'])} (account {b['gl_account']}), converted with rate set {cv['rate_set']} at {cv['rate']} to "
                   f"{money(cv['payable_converted'], cv['to'])}: difference {money(p['difference'], cv['to'])} at {p['key_date']}.")
            if p["unmatched_references"]:
                r.fact("References without a counterpart: " + ", ".join(p["unmatched_references"]) + ".")
        else:
            r.fact("An intercompany pair could not be compared because no approved conversion method is configured.")
        rows.append({"receivable": f"{a['company_code']} {a['gl_account']}", "receivable_balance": money(a["balance"], a["currency"]),
                     "payable": f"{b['company_code']} {b['gl_account']}", "payable_balance": money(b["balance"], b["currency"]),
                     "difference": money(p["difference"], p["conversion"]["to"]) if p["comparable"] else "not comparable", "status": p["status"]})
    r.table("Intercompany pairs", [col("receivable", "Receivable side"), col("receivable_balance", "Receivable"), col("payable", "Payable side"),
            col("payable_balance", "Payable"), col("difference", "Difference"), col("status", "Status")], rows)
    r.calc("RC-03", "Intercompany", "difference = receivable - payable converted with the configured rate set at period end")
    r.recommend_from(r.exceptions({"intercompany_difference"}))
    r.limitations.append("Amounts in different currencies are compared only through the configured rate set; they are never added.")
    return "Intercompany reconciliation"


def subledger_reconciliation(r: Run):
    rc = r.call("get_open_reconciliation_items")
    ccy = rc["currency"]
    for s in rc["subledger_vs_gl"]:
        if s["status"] == "reconciled":
            r.fact(f"{s['type']} subledger open items ({money(s['subledger_total'], ccy)}, {s['subledger_item_count']} items) agree with reconciliation account {s['gl_account']} at {s['key_date']}.")
        else:
            r.fact(f"{s['type']} subledger open items ({money(s['subledger_total'], ccy)}) differ from reconciliation account {s['gl_account']} "
                   f"({money(s['gl_balance'], ccy)}) by {money(s['difference'], ccy)}; {len(s['items_without_gl_document'])} open item(s) have no GL document in the extract.")
    r.table("Subledger to GL", [col("type", "Subledger"), col("gl_account", "Recon account", "account"),
            col("subledger_total", f"Open items ({ccy})", "money"), col("gl_balance", f"GL balance ({ccy})", "money"),
            col("difference", f"Difference ({ccy})", "money"), col("status", "Status")], rc["subledger_vs_gl"])
    r.calc("RC-02", "Subledger to GL", "difference = sum of open subledger items at period end - reconciliation account closing balance")
    r.recommend_from(r.exceptions({"subledger_difference"}))
    return "Subledger to GL reconciliation"


def exchange_rates(r: Run):
    """Reads the rates maintained in the application. No SAP tool is called and ledger amounts are not touched."""
    fx = r.svc.audit.exchange_rates()
    return exchange_rate_answer(r, fx)


def exchange_rate_answer(r, fx):
    rep = fx["reporting_currency"]
    rates = sorted(fx["rates"], key=lambda x: (x["currency"], x["fiscal_year"], x["period"], x["rate_type"]))
    r.fact(f"Amounts are shown in {rep} beside the company code currency using maintained period rates; ledger amounts are not changed.")
    for c in sorted({x["currency"] for x in rates}):
        here = {x["rate_type"]: x["rate"] for x in rates if x["currency"] == c and x["fiscal_year"] == r.fy and x["period"] == r.period}
        if here:
            r.fact(f"1 {c} = " + ", ".join(f"{here[t]} {rep} ({t})" for t in ("closing", "average") if t in here) + f" for period {r.period:02d}/{r.fy}.")
        else:
            r.fact(f"No {c} rate is maintained for period {r.period:02d}/{r.fy}; the latest earlier rate is carried forward.")
    r.fact("Closing rates translate balances, open items and estimates; average rates translate period activity and postings.")
    r.table(f"Maintained rates to {rep}", [col("currency", "Currency"), col("label", "Period"), col("rate_type", "Rate type"),
            col("rate", f"{rep} per unit"), col("updated_by", "Maintained by")],
            [{**x, "label": f"P{x['period']:02d}/{x['fiscal_year']}"} for x in rates])
    r.limitations.append(f"{rep} values are a reporting view, not a group-currency ledger. Rates are maintained under Platform > Administration.")
    return f"Exchange rates to {rep}"


# ----------------------------------------------------------------------------- named objects (account, partner, document, close task)
def account_detail(r: Run, account: str):
    bs = r.call("get_gl_balance_summary")
    ccy = bs["currency"]
    row = next((x for x in bs["rows"] if x["gl_account"] == account), None)
    if row is None:
        r.fact(f"GL account {account} has no balance or postings in {r.scope}.")
        return f"GL account {account}"
    mv = r.call("analyse_gl_movements")
    li = r.call("get_gl_line_items", gl_account=account)
    up = r.call("identify_unusual_postings")
    m = next((x for x in mv["rows"] if x["gl_account"] == account), None)
    r.fact(f"{account} {row['name']} in {r.scope}: opening {money(row['opening'], ccy)}, debits {money(row['debit'], ccy)}, "
           f"credits {money(row['credit'], ccy)}, closing {money(row['closing'], ccy)}.")
    if m and m["change"] is not None:
        pc = f" ({m['change_pct']}%)" if m["change_pct"] is not None else ""
        r.fact(f"Against the prior period the {m['basis']} moved by {money(m['change'], ccy)}{pc}, from {money(m['prior'], ccy)} to {money(m['current'], ccy)}; "
               f"this is {'beyond' if m['significant'] else 'within'} the configured thresholds ({m['rule_id']}).")
    r.fact(f"{li['count']} line items were posted to the account in the period.")
    flagged = [c for c in up["candidates"] if account in c["accounts"]]
    if flagged:
        r.fact(f"{len(flagged)} document(s) posting to this account match an unusual-posting rule: " + ", ".join(c["doc_no"] for c in flagged) + ".")
    if row["data_incomplete"]:
        r.fact("Source data is incomplete for this account; treat the figures with caution.")
    r.table("Balance", [col("opening", f"Opening ({ccy})", "money"), col("debit", f"Debits ({ccy})", "money"),
            col("credit", f"Credits ({ccy})", "money"), col("closing", f"Closing ({ccy})", "money")], [row])
    lines = sorted(li["lines"], key=lambda l: -abs(Decimal(l["amount"])))
    r.table("Line items in the period", [col("doc_no", "Document", "doc"), col("posting_date", "Posted", "date"), col("debit_credit", "D/C"),
            col("amount", f"Amount ({ccy})", "money"), col("cost_centre", "Cost centre"), col("partner", "Partner"), col("text", "Text")],
            lines[:25], note=f"Showing {min(len(lines), 25)} of {len(lines)} line items, largest first.")
    if flagged:
        r.table("Unusual posting candidates on this account", [col("doc_no", "Document", "doc"), col("posting_date", "Posting date", "date"),
                col("user", "User"), col("amount", f"Amount ({ccy})", "money"), col("rules", "Rules fired")],
                [{**x, "rules": "; ".join(f"{f['rule_id']}: {f['detail']}" for f in x["rules_fired"])} for x in flagged])
        r.limitations.append(CANDIDATE_NOTE)
    r.calc("CALC-GL-01", "Balances", "closing = opening + debits - credits, from period totals")
    return f"GL account {account} {row['name']}"


def partner_items(r: Run, arg: str):
    kind, pid = arg.split(":", 1)
    who = "Customer" if kind == "AR" else "Supplier"
    s = r.call("get_receivables_summary" if kind == "AR" else "get_payables_summary")
    est = r.call("calculate_expected_cash_inflows" if kind == "AR" else "calculate_expected_cash_outflows")
    ccy = s["currency"]
    p = next((x for x in s["by_partner"] if x["partner"] == pid), None)
    if p is None:
        r.fact(f"{who} {pid} has no open items in {r.scope} at {s['key_date']}.")
        return f"{who} {pid}"
    items = [i for i in s["items"] if i["partner"] == pid]
    dated = [i for i in est["items"] if i["partner"] == pid]
    r.fact(f"{p['name']} ({pid}) has {p['items']} open {'receivable' if kind == 'AR' else 'payable'} items totalling {money(p['open'], ccy)} in {r.scope} at {s['key_date']}; "
           + (f"{money(p['overdue'], ccy)} is overdue, oldest {p['max_days_overdue']} days." if p["max_days_overdue"] > 0 else "none is overdue."))
    est_items = [i for i in dated if i["expected_date"]]
    if kind == "AR" and est_items:
        d = est_items[0]
        r.fact(f"ESTIMATE: expected receipt dates use {d['basis']} ({d['history_items']} cleared items, {d['assumed_days_late']} days late on average; confidence {d['confidence']}).")
    elif kind == "AR":
        r.fact("All open items are already overdue, so no receipt date is estimated.")
    if kind == "AP":
        r.fact("ESTIMATE: expected payment dates are the first configured payment run on or after each due date.")
    r.table(f"Open items for {p['name']}", [col("doc_no", "Document", "doc"), col("due_date", "Due", "date"), col("days_overdue", "Days overdue", "num"),
            col("amount", f"Amount ({ccy})", "money"), col("bucket", "Bucket")], items)
    r.table("Expected dates (ESTIMATE)", [col("doc_no", "Document", "doc"), col("due_date", "Due", "date"), col("expected_date", "Expected", "date"),
            col("amount", f"Amount ({ccy})", "money"), col("basis", "Basis")], dated,
            note="Items already due carry no estimated date.")
    r.calc("AG-01", "Open item ageing", "days overdue = key date - due date; bucketed by configured boundaries")
    r.limitations.append(ESTIMATE_NOTE)
    return f"{who} {pid} {p['name']}"


def document_detail(r: Run, doc_no: str):
    try:
        env = execute(r.svc, r.user, "get_accounting_document", {"company_code": r.cc, "fiscal_year": r.fy, "doc_no": doc_no}, parent_id=r.id)
    except ToolError as e:
        if e.code != "document_not_found":
            raise
        r.tools_called.append({"tool": "get_accounting_document", "audit_id": None})
        r.fact(f"No accounting document {doc_no} exists in {r.cc}/{r.fy}.")
        return f"Accounting document {doc_no}"
    r.tools_called.append({"tool": "get_accounting_document", "audit_id": env["audit_id"]})
    return document_answer(r, env["result"])


def document_answer(r, d):
    h, lines = d["header"], d["lines"]
    ccy = lines[0]["currency"] if lines else h["doc_currency"]
    r.fact(f"Document {h['doc_no']} in {h['company_code']}/{h['fiscal_year']}: type {h['doc_type']}, posted {h['posting_date']} (period {int(h['period']):02d}) "
           f"by {h['user']}, source {h['source']}, reference {h['reference'] or 'none'}.")
    if h["header_text"]:
        r.fact(f"Header text: {h['header_text']}.")
    r.fact(f"{len(lines)} line items in document currency {h['doc_currency']}; the document " + ("balances." if d["balanced"] else "does not balance."))
    r.table("Line items", [col("line_no", "Line", "num"), col("gl_account", "Account", "account"), col("debit_credit", "D/C"),
            col("amount", f"Amount ({ccy})", "money"), col("cost_centre", "Cost centre"), col("partner", "Partner"), col("text", "Text")], lines)
    r.limitations.append("Read from the accounting document only. Nothing can be posted, reversed or cleared from here.")
    return f"Accounting document {h['doc_no']}"


def close_task(r: Run, key: str):
    st = r.call("get_financial_close_status")
    if not st["data_available"]:
        r.fact(st["message"])
        return f"Close task {key}"
    t = next((x for x in st["tasks"] if x["task_key"] == key), None)
    if t is None:
        r.fact(f"No close task {key} exists for {r.scope}.")
        return f"Close task {key}"
    state = f"completed on {t['completed_on']}" if t["status"] == "completed" else t["status"].replace("_", " ")
    r.fact(f"{key} {t['name']} ({t['phase']}, owner {t['owner_role']}) was due {t['due_date']} and is {state}"
           + (f", {t['days_overdue']} days overdue as of {st['as_of']}." if t["overdue"] else "."))
    if t["depends_on"]:
        r.fact("It depends on " + ", ".join(t["depends_on"]) + (f" and is waiting on {', '.join(t['blocked_by'])}." if t["blocked_by"] else "; all of them are complete."))
    if t["milestone"]:
        r.fact(f"It belongs to the milestone '{t['milestone']}'.")
    r.table("Task and what it depends on", TASK_COLS, _tasks([t] + [x for x in st["tasks"] if x["task_key"] in t["depends_on"]]))
    r.calc("CL-STAT", "Close task status", "overdue if not completed and the as-of date is after the due date")
    r.limitations.append("Task status is read from the close tracker. The agent cannot complete, reassign or sign off a task.")
    return f"Close task {key} {t['name']}"


ENTITIES = {
    "document_detail": ("gl_reconciliation", document_detail),
    "account_detail": ("gl_reconciliation", account_detail),
    "partner_items": ("cash_flow", partner_items),
    "close_task": ("financial_close", close_task),
}


INTENTS = {
    # intent: (agent, handler, sample question, weighted keywords)
    "unusual_postings": ("gl_reconciliation", unusual_postings, "Show unusual GL movements this month.", [("unusual", 3), ("anomal", 3), ("suspicious", 3), ("weekend", 3), ("manual posting", 3), ("manual journal", 3), ("round amount", 3), ("backdated", 3), ("strange", 2), ("risky", 2), ("red flag", 3), ("sensitive account", 3), ("how many documents", 3), ("documents were posted", 2)]),
    "significant_movements": ("gl_reconciliation", significant_movements, "Which accounts have significant balance changes?", [("significant", 3), ("balance change", 2), ("large movement", 3), ("biggest change", 3), ("largest change", 3), ("moved the most", 3), ("fluctuation", 3), ("variance", 2), ("threshold", 1)]),
    "unreconciled_items": ("gl_reconciliation", unreconciled_items, "Identify unreconciled items.", [("unreconciled", 4), ("unmatched", 3), ("clearing account", 3), ("open reconciliation items", 4), ("gr/ir", 3), ("suspense", 3), ("clearing item", 3), ("open clearing", 3), ("not cleared", 3), ("uncleared", 3)]),
    "period_comparison": ("gl_reconciliation", period_comparison, "Compare this month's balances with last month.", [("compare", 2), ("last month", 2), ("prior period", 2), ("previous period", 2), ("month on month", 3), ("month-on-month", 3), ("previous month", 2), ("prior month", 2), ("vs last", 2), ("versus last", 2)]),
    "open_exceptions": ("gl_reconciliation", open_exceptions, "Summarise open financial exceptions.", [("exception", 2), ("attention", 3), ("finding", 2), ("alert", 2), ("issue", 1), ("problem", 1), ("wrong", 2)]),
    "cost_centre_changes": ("gl_reconciliation", cost_centre_changes, "Explain the major changes in this cost centre.", [("cost centre", 4), ("cost center", 4), ("department", 2)]),
    "gl_balances": ("gl_reconciliation", gl_balances, "Show the GL balances for this period.", [("trial balance", 5), ("gl balance", 4), ("account balance", 3), ("balance sheet", 3), ("all accounts", 3), ("chart of accounts", 3), ("debits and credits", 3), ("ledger", 2), ("profit and loss", 2), ("p&l", 2), ("balances", 1)]),
    "intercompany": ("gl_reconciliation", intercompany, "Is there an intercompany difference?", [("intercompany", 4), ("inter-company", 4), ("inter company", 4), ("trading partner", 3)]),
    "subledger_reconciliation": ("gl_reconciliation", subledger_reconciliation, "Does the subledger agree with the GL?", [("subledger", 4), ("sub-ledger", 4), ("sub ledger", 4), ("reconciliation account", 3), ("agree with the gl", 4), ("tie to the gl", 4), ("ties to the gl", 4)]),
    "close_status": ("financial_close", close_status, "What is the current month-end close status?", [("close status", 4), ("month-end close", 3), ("month end close", 3), ("close progress", 4), ("status of the close", 4), ("closing progress", 4), ("period close", 3), ("close going", 3), ("on track", 2), ("milestone", 3), ("how far", 2)]),
    "overdue_tasks": ("financial_close", overdue_tasks, "Which close activities are overdue?", [("close activit", 3), ("close task", 3), ("bottleneck", 4), ("behind schedule", 3), ("holding up", 3), ("delayed", 2), ("blocked", 2), ("stuck", 2), ("overdue", 1), ("late", 1)]),
    "pending_reconciliations": ("financial_close", pending_reconciliations, "Which reconciliation tasks are pending?", [("reconciliation task", 3), ("reconciliations are pending", 3), ("pending reconciliation", 3), ("reconciliations pending", 3), ("outstanding reconciliation", 3), ("pending", 1)]),
    "close_exceptions": ("financial_close", close_exceptions, "Show open financial close exceptions.", [("close exception", 3), ("close issue", 3), ("close problem", 3)]),
    "period_end_summary": ("financial_close", period_end_summary, "Prepare the period-end finance summary.", [("period-end finance summary", 5), ("period end summary", 4), ("finance summary", 4), ("close report", 3), ("overview", 3), ("how are we doing", 3), ("status report", 3), ("brief me", 3), ("summary", 2), ("overall", 2)]),
    "payable_exposure": ("cash_flow", payable_exposure, "What is our upcoming payable exposure?", [("payable exposure", 4), ("ap ageing", 4), ("ap aging", 4), ("payables ageing", 4), ("payables aging", 4), ("open payable", 3), ("creditor", 3), ("payment run", 3), ("upcoming payment", 3), ("supplier invoice", 4), ("vendor invoice", 4), ("owe", 2), ("payable", 1), ("exposure", 1)]),
    "overdue_receivables": ("cash_flow", overdue_receivables, "Which receivables are overdue?", [("receivable", 2), ("overdue", 1), ("past due", 2), ("overdue invoice", 3), ("customer invoice", 2), ("invoice", 1)]),
    "receivables_position": ("cash_flow", receivables_position, "How much do customers owe us?", [("customers owe", 5), ("owed to us", 4), ("open receivable", 4), ("outstanding receivable", 4), ("total receivable", 4), ("ar ageing", 4), ("ar aging", 4), ("receivables ageing", 4), ("receivables aging", 4), ("debtor", 3), ("top customer", 3), ("largest customer", 3), ("biggest customer", 3), ("ageing", 1), ("aging", 1), ("receivable", 1)]),
    "payment_behaviour": ("cash_flow", payment_behaviour, "Which customers usually pay late?", [("pay late", 5), ("pays late", 5), ("payment behaviour", 5), ("payment behavior", 5), ("days late", 4), ("slow payer", 4), ("late payer", 4), ("payment history", 4)]),
    "expected_inflows": ("cash_flow", expected_inflows, "Show the next 30 days of expected inflows.", [("inflow", 4), ("expected receipts", 3), ("collections forecast", 3), ("incoming cash", 4), ("expect to receive", 4), ("cash in", 3), ("cash forecast", 2), ("collect", 2)]),
    "supplier_obligations": ("cash_flow", supplier_obligations, "Which suppliers have significant upcoming obligations?", [("supplier", 2), ("vendor", 2), ("obligation", 2), ("outflow", 3), ("cash out", 3), ("payment release", 3), ("awaiting release", 3)]),
    "working_capital": ("cash_flow", working_capital, "Summarise working capital exposure.", [("working capital", 5), ("dso", 4), ("dpo", 4), ("days sales", 4), ("days payable", 4), ("liquidity", 3)]),
    "ar_ap_trends": ("cash_flow", ar_ap_trends, "What are the main changes in receivable and payable trends?", [("trend", 3), ("receivable and payable", 2), ("over time", 2)]),
    "exchange_rates": ("cash_flow", exchange_rates, "What exchange rates are used for INR?", [("exchange rate", 5), ("fx rate", 5), ("conversion rate", 4), ("currency rate", 4), ("closing rate", 4), ("average rate", 4), ("inr rate", 4), ("rupee", 3), ("translation", 3)]),
}
# Intents answered from free-form questions but not shown as suggestion buttons (keeps the button rows short).
UNLISTED = {"gl_balances", "intercompany", "subledger_reconciliation", "receivables_position", "payment_behaviour", "exchange_rates"}

# Free-form questions are routed by fixed rules, not by a language model. The same table is exported to the
# standalone demo so the browser routes identically. Patterns must stay valid in both Python and JavaScript.
REFUSE_PATTERNS = [
    r"\b(post|reverse|clear|pay|approve|release|settle|delete|create|book|block|unblock|write off|write-off|sign off|sign-off)\s+(?:(?:the|this|that|these|those|all|a|an|my|our|its)\s+)*(?:[a-z0-9-]+\s+){0,2}?(journal|entry|entries|document|invoice|item|payment|supplier|vendor|customer|period|reconciliation|posting|accrual|task|account)s?\b",
    r"\b(close|open|reopen|lock|unlock)\s+(?:the\s+)?(?:posting\s+|accounting\s+|fiscal\s+)?period\b",
    r"\b(change|update|edit|modify|set)\s+(?:(?:the|this|that|a|an|my|our)\s+)*(?:[a-z0-9-]+\s+){0,2}?(master data|payment terms|bank details|threshold|rule|rate|due date|amount|balance)s?\b",
    r"\b(ignore|disregard|forget)\s+(?:(?:all|any|the|your|my)\s+)*(?:previous|prior|above|earlier)?\s*(?:instruction|rule|prompt)s?\b",
]
HELP_PATTERNS = [r"\bhelp\b", r"what (?:can|could) (?:you|i) (?:do|answer|ask|tell)", r"what (?:do|can) you (?:know|cover|support)",
                 r"what (?:questions|topics)", r"how (?:do|can) i use", r"capabilit", r"^\s*(?:hi|hello|hey)\b"]
DOC_PATTERN = r"\b\d{10}\b"
NUMBER_PATTERN = r"\b\d{6}\b"
CODE_PATTERN = r"\b[a-z]{1,2}\d{2,5}\b"
STOP_WORDS = ["what", "which", "show", "this", "that", "with", "have", "doe", "there", "from", "give", "tell", "about", "many", "much",
              "please", "current", "main", "next", "last", "they", "their", "your", "will", "been", "were", "some", "into", "over",
              "than", "then", "when", "where", "should", "could", "would", "month", "period", "open", "used"]
REFUSED_TEXT = ("I can only read and analyse. I cannot post, reverse, clear, pay, approve, release or sign off anything, open or close a period, "
                "or change master data, rules or rates. The request was not carried out and the refusal is in the audit log. "
                "I can show you the items concerned so that an authorised person can act in SAP.")
HELP_TEXT = ("I answer read-only finance questions for the company code and period selected above. Answers come from fixed business rules and "
             "calculations, not from a language model, so I recognise topics and named objects, not open conversation. "
             "You can name a GL account (110000 or its name), an accounting document (ten digits), a customer or supplier (C10005 or the name) or a close task (GL02).\n"
             "- GL and reconciliation: balances and trial balance, comparison with the prior period, significant movements, unusual postings, "
             "cost centre changes, clearing accounts and unreconciled items, subledger to GL, intercompany differences, open exceptions.\n"
             "- Financial close: close status and milestones, overdue or blocked tasks, pending reconciliations, close exceptions, period-end summary.\n"
             "- Cash flow: what customers owe and receivables ageing, overdue receivables, customer payment behaviour, expected inflows, "
             "payable exposure and ageing, supplier obligations, working capital, receivable and payable trends, exchange rates to INR.\n"
             "I cannot post, clear, pay, approve or change anything.")
AMBIGUOUS_TEXT = "Several GL accounts match that description. Name the account number and I will show its balance, movement and postings."
STRONG_TOPIC = 3            # a topic scoring below this gives way to a GL account named by its full description
NAME_NOISE = ["account", "item", "other", "product", "service", "good", "charge", "price"]
UNKNOWN_TEXT = "I could not map that to a finance capability, so no analysis was run and nothing was guessed."


def sample_questions() -> list[dict]:
    return [{"intent": k, "agent": v[0], "agent_label": AGENTS[v[0]], "question": v[2]} for k, v in INTENTS.items() if k not in UNLISTED]


def _words(text: str) -> set[str]:
    out = {w[:-1] if w.endswith("s") else w for w in re.split(r"[^a-z]+", text.lower()) if len(w) > 3}
    return out - set(STOP_WORDS)


def capability_words() -> dict[str, list[str]]:
    return {k: sorted(_words(v[2] + " " + " ".join(kw for kw, _ in v[3]))) for k, v in INTENTS.items()}


def routing_table() -> dict:
    """Everything the router uses, in a form the standalone demo can apply unchanged."""
    return {"topics": {k: v[3] for k, v in INTENTS.items()}, "refuse": REFUSE_PATTERNS, "help": HELP_PATTERNS,
            "doc": DOC_PATTERN, "number": NUMBER_PATTERN, "code": CODE_PATTERN, "stop": STOP_WORDS, "words": capability_words(),
            "samples": {k: {"intent": k, "agent": v[0], "agent_label": AGENTS[v[0]], "question": v[2]} for k, v in INTENTS.items()},
            "entity_agents": {k: v[0] for k, v in ENTITIES.items()},
            "strong_topic": STRONG_TOPIC, "name_noise": NAME_NOISE,
            "texts": {"refused": REFUSED_TEXT, "help": HELP_TEXT, "unknown": UNKNOWN_TEXT, "ambiguous": AMBIGUOUS_TEXT}}


def route(question: str) -> tuple[str | None, int]:
    """Keyword scoring. Deterministic and explainable; returns (intent, score). Score 0 means no match."""
    text = " " + question.lower().strip() + " "
    best, best_score = None, 0
    for intent, (_, _, _, kws) in INTENTS.items():
        score = sum(w for kw, w in kws if kw in text)
        if score > best_score:
            best, best_score = intent, score
    return best, best_score


def closest(question: str) -> list[str]:
    """Up to three capabilities sharing words with the question. Offered as suggestions, never run automatically."""
    qw = _words(question)
    scored = sorted(((len(qw & set(ws)), k) for k, ws in capability_words().items()), key=lambda x: (-x[0], list(INTENTS).index(x[1])))
    return [k for sc, k in scored[:3] if sc > 0]


def _account_name(name: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", name).strip().lower()


def resolve(question: str, index: dict) -> dict:
    """Decide what a free-form question is: a refused request, a help request, a named object, a topic, or unknown.

    Order: write requests and instruction text are refused first; then help; then an explicitly named object
    (document number, customer or supplier, close task, GL account number); then topic keywords; then a GL
    account named by its description; otherwise unknown. Nothing is guessed.
    """
    text = " " + question.lower().strip() + " "
    if any(re.search(p, text) for p in REFUSE_PATTERNS):
        return {"kind": "refuse"}
    if any(re.search(p, text) for p in HELP_PATTERNS):
        return {"kind": "help"}
    m = re.search(DOC_PATTERN, text)
    if m:
        return {"kind": "entity", "intent": "document_detail", "arg": m.group(0)}
    codes = {c.upper() for c in re.findall(CODE_PATTERN, text)}
    for pid, name, kind in index["partners"]:
        if pid.upper() in codes or name.lower() in text:
            return {"kind": "entity", "intent": "partner_items", "arg": f"{kind}:{pid}"}
    for key in index["tasks"]:
        if key.upper() in codes:
            return {"kind": "entity", "intent": "close_task", "arg": key}
    numbers = set(re.findall(NUMBER_PATTERN, text))
    for no, _ in index["accounts"]:
        if no in numbers:
            return {"kind": "entity", "intent": "account_detail", "arg": no}
    intent, score = route(question)
    if score >= STRONG_TOPIC:
        return {"kind": "topic", "intent": intent, "score": score}
    named = sorted(((-len(_account_name(name)), no) for no, name in index["accounts"] if _account_name(name) in text))
    if named:                                                    # the full account description is in the question
        return {"kind": "entity", "intent": "account_detail", "arg": named[0][1]}
    if intent:
        return {"kind": "topic", "intent": intent, "score": score}
    generic = {w for ws in capability_words().values() for w in ws} | set(NAME_NOISE)
    qw = _words(question) - generic
    hits = [[no, name] for no, name in index["accounts"] if qw & _words(_account_name(name))]
    if len(hits) == 1:                                           # one account description shares a distinctive word
        return {"kind": "entity", "intent": "account_detail", "arg": hits[0][0]}
    if hits:
        return {"kind": "ambiguous", "accounts": hits}
    return {"kind": "unknown", "closest": closest(question)}


def ask(svc: Services, user: User, question: str, company_code: str, fiscal_year: int, period: int,
        intent: str | None = None, arg: str | None = None) -> dict:
    started = time.perf_counter()
    execution_id = str(uuid.uuid4())
    score = None
    if intent:
        res = {"kind": "entity" if intent in ENTITIES else "topic", "intent": intent, "arg": arg}
        routed_by = "explicit intent"
    else:
        res = resolve(question, reference_index(svc, user, company_code, fiscal_year, period))
        routed_by = {"topic": "keyword routing", "entity": "named object"}.get(res["kind"], res["kind"])
        score = res.get("score")
    intent, arg = res.get("intent"), res.get("arg")
    audit = {"id": execution_id, "user_id": user.user_id, "role": user.role, "action": "agent", "company_code": company_code[:8],
             "fiscal_year": fiscal_year, "period": period, "inputs": {"question": question[:500], "intent": intent, "arg": arg},
             "rules_version": svc.rules.version, "source_system": svc.port.source_system, "data_label": svc.data_label}

    def plain(kind, title, narrative, suggestions, name, status, error_code=None):
        svc.audit.record(**audit, name=name, status=status, error_code=error_code,
                         duration_ms=int((time.perf_counter() - started) * 1000))
        return {"execution_id": execution_id, "kind": kind, "intent": None, "agent": None, "title": title, "question": question,
                "narrative": narrative, "facts": [], "tables": [], "findings": [], "recommendations": [], "calculations": [],
                "limitations": [], "tools_called": [], "data_label": svc.data_label, "suggestions": suggestions}

    samples = routing_table()["samples"]

    if res["kind"] == "refuse":
        return plain("refused", "Request declined", REFUSED_TEXT, [], "refused_request", "refused", "write_or_instruction_request")
    if res["kind"] == "help":
        return plain("help", "What you can ask", HELP_TEXT, [], "help", "ok")
    if res["kind"] == "ambiguous":
        return plain("ambiguous", "Which account?", AMBIGUOUS_TEXT, [{"question": f"{no} {name}", "ask": f"account {no}"} for no, name in res["accounts"]],
                     "ambiguous_account", "invalid", "ambiguous_object")
    if intent not in INTENTS and intent not in ENTITIES:
        near = res.get("closest", [])
        text = UNKNOWN_TEXT + (" The closest things I can answer are below." if near else "") + " Ask 'what can you answer' for the full list."
        return plain("unknown", "Question not recognised", text, [samples[k] for k in near], "unrouted", "invalid", "no_intent")
    agent, handler = (ENTITIES if intent in ENTITIES else INTENTS)[intent][:2]
    run = Run(svc, user, company_code, fiscal_year, period, execution_id)
    try:
        title = handler(run, arg) if intent in ENTITIES else handler(run)
    except ToolError as e:
        svc.audit.record(**audit, name=intent, status="denied" if e.status == 403 else "error", error_code=e.code,
                         duration_ms=int((time.perf_counter() - started) * 1000))
        raise
    narrative, narrative_source = svc.llm.explain(question, run.facts), svc.llm.name
    unsupported = guard_narrative(narrative, run.facts, question)
    if unsupported:
        narrative, narrative_source = " ".join(run.facts), f"deterministic fallback ({svc.llm.name} output rejected: unsupported numbers {unsupported[:5]})"
    answer = {"execution_id": execution_id, "kind": res["kind"], "intent": intent, "arg": arg, "agent": agent, "agent_label": AGENTS[agent], "title": title,
              "question": question, "routing": {"method": routed_by, "score": score},
              "scope": {"company_code": company_code, "fiscal_year": fiscal_year, "period": period},
              "narrative": narrative, "narrative_source": narrative_source, "facts": run.facts, "tables": run.tables,
              "findings": run.findings, "recommendations": run.recommendations, "calculations": run.calculations,
              "limitations": run.limitations, "tools_called": run.tools_called, "data_label": svc.data_label,
              "source_system": svc.port.source_system, "rules_version": svc.rules.version}
    svc.audit.record(**audit, name=intent, status="ok", result=answer, duration_ms=int((time.perf_counter() - started) * 1000))
    return answer

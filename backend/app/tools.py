"""Reusable finance capabilities ("tools").

Each tool is a stable, documented contract: name, description, input schema,
required permission, and an output envelope. Tools hold no UI or model logic,
so the same functions serve the React workspace, the agents, and any future
Joule skill or MCP server. Every call is authorised and audited by `execute`.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Callable, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .audit import AuditStore
from .calc import cash, close, gl, recon
from .domain import period_bounds, to_plain
from .llm import ModelProvider, provider_from_env
from .rules import RuleSet
from .sap.base import FinanceReadPort
from .security import AuthError, User, authorise


class Services:
    def __init__(self, port: FinanceReadPort, rules: RuleSet, audit: AuditStore, llm: ModelProvider):
        self.port, self.rules, self.audit, self.llm = port, rules, audit, llm

    @classmethod
    def from_env(cls) -> "Services":
        kind = os.environ.get("SAP_ADAPTER", "mock")
        if kind == "mock":
            from .sap.mock import MockFinanceAdapter
            port = MockFinanceAdapter()
        elif kind == "ecc":
            from .sap.stubs import EccFinanceAdapter
            port = EccFinanceAdapter()
        elif kind == "s4":
            from .sap.stubs import S4RiseFinanceAdapter
            port = S4RiseFinanceAdapter()
        else:
            raise ValueError(f"Unknown SAP_ADAPTER '{kind}'")
        return cls(port, RuleSet.load(), AuditStore(), provider_from_env())

    @property
    def data_label(self) -> str:
        return "SYNTHETIC" if self.port.synthetic else "SAP"


def reference_index(svc: "Services", user: User, company_code: str, fiscal_year: int, period: int) -> dict:
    """Names and numbers used only to recognise what a question refers to (an account, a customer or supplier,
    a close task). No amounts. A role sees only the kinds of object its tools could show it."""
    out = {"accounts": [], "partners": [], "tasks": []}
    if company_code not in user.company_codes:
        return out
    if user.can("get_gl_balance_summary"):
        out["accounts"] = [[a.account, a.name] for a in svc.port.gl_accounts(company_code)]
    for kind, tool in (("AR", "get_receivables_summary"), ("AP", "get_payables_summary")):
        if user.can(tool):
            seen = {}
            for i in svc.port.subledger_items(company_code, kind):
                seen.setdefault(i.partner, i.partner_name)
            out["partners"] += [[pid, name, kind] for pid, name in sorted(seen.items())]
    if user.can("get_financial_close_status"):
        out["tasks"] = [t.task_key for t in (svc.port.close_tasks(company_code, fiscal_year, period) or [])]
    return out


class ToolError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ----------------------------------------------------------------------------- input schemas
class PeriodInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_code: str = Field(min_length=1, max_length=8, description="Company code")
    fiscal_year: int = Field(ge=1990, le=2100)
    period: int = Field(ge=1, le=16, description="Posting period")


class OpenItemInput(PeriodInput):
    document_currency: Optional[str] = Field(None, min_length=3, max_length=3,
                                             description="Restrict to one document currency and report in it")


class HorizonInput(PeriodInput):
    horizon_days: Optional[int] = Field(None, ge=1, le=180, description="Overrides the configured horizon")


class LineItemInput(PeriodInput):
    gl_account: Optional[str] = None
    cost_centre: Optional[str] = None


class DocumentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_code: str
    fiscal_year: int
    doc_no: str = Field(min_length=1, max_length=20)


# ----------------------------------------------------------------------------- tool implementations
def _key_date(i):
    return period_bounds(i.fiscal_year, i.period)[1]


def _incomplete_accounts(issues: list[dict]) -> set[str]:
    return {a for i in issues for a in i["accounts"]}


def t_gl_balance_summary(svc, user, i):
    out = gl.balances(svc.port, i.company_code, i.fiscal_year, i.period)
    out["data_quality"] = gl.completeness(svc.port, i.company_code, i.fiscal_year, i.period)
    bad = _incomplete_accounts(out["data_quality"])
    for r in out["rows"]:
        r["data_incomplete"] = r["gl_account"] in bad
    return out


def t_gl_movements(svc, user, i):
    out = gl.movements(svc.port, svc.rules, i.company_code, i.fiscal_year, i.period)
    out["data_quality"] = gl.completeness(svc.port, i.company_code, i.fiscal_year, i.period)
    bad = _incomplete_accounts(out["data_quality"])
    for r in out["rows"]:
        r["data_incomplete"] = r["gl_account"] in bad
    return out


def t_unusual_postings(svc, user, i):
    return gl.unusual_postings(svc.port, svc.rules, i.company_code, i.fiscal_year, i.period)


def t_open_recon_items(svc, user, i):
    out = recon.clearing_items(svc.port, svc.rules, i.company_code, _key_date(i))
    out["subledger_vs_gl"] = recon.subledger_vs_gl(svc.port, svc.rules, i.company_code, i.fiscal_year, i.period)
    pairs = recon.intercompany(svc.port, svc.rules, i.fiscal_year, i.period, set(user.company_codes))
    out["intercompany"] = [p for p in pairs if i.company_code in (p["receivable"]["company_code"], p["payable"]["company_code"])]
    return out


def t_close_status(svc, user, i):
    out = close.status(svc.port, i.company_code, i.fiscal_year, i.period)
    out["by_company_code"] = []
    for cc in svc.port.company_codes():
        if cc.code in user.company_codes:
            st = close.status(svc.port, cc.code, i.fiscal_year, i.period)
            out["by_company_code"].append({"company_code": cc.code, "name": cc.name, "data_available": st["data_available"],
                                           "summary": st["summary"]})
    return out


def t_overdue_close_tasks(svc, user, i):
    st = close.status(svc.port, i.company_code, i.fiscal_year, i.period)
    out = {"as_of": st["as_of"], "data_available": st["data_available"], "message": st["message"],
           "overdue_tasks": sorted([t for t in st["tasks"] if t["overdue"]], key=lambda t: -t["days_overdue"]),
           "blocked_tasks": [t for t in st["tasks"] if t["blocked_by"]],
           "pending_reconciliation_tasks": [t for t in st["tasks"] if t["is_reconciliation"] and t["status"] != "completed"]}
    out.update(close.bottlenecks(svc.port, svc.rules, i.company_code, i.fiscal_year, i.period))
    return out


def t_receivables(svc, user, i):
    return cash.open_item_summary(svc.port, svc.rules, i.company_code, "AR", _key_date(i), i.document_currency)


def t_payables(svc, user, i):
    return cash.open_item_summary(svc.port, svc.rules, i.company_code, "AP", _key_date(i), i.document_currency)


def t_inflows(svc, user, i):
    return cash.expected_inflows(svc.port, svc.rules, i.company_code, _key_date(i), i.horizon_days)


def t_outflows(svc, user, i):
    return cash.expected_outflows(svc.port, svc.rules, i.company_code, _key_date(i), i.horizon_days)


def t_working_capital(svc, user, i):
    return cash.working_capital(svc.port, svc.rules, i.company_code, i.fiscal_year, i.period)


def _line(l, h):
    return {"doc_no": l.doc_no, "line_no": l.line_no, "fiscal_year": l.fiscal_year, "period": l.period,
            "posting_date": l.posting_date, "doc_type": h.doc_type if h else None, "gl_account": l.gl_account,
            "debit_credit": "debit" if l.dc == "S" else "credit", "amount": l.signed_local, "currency": l.local_currency,
            "amount_doc": l.signed_doc, "doc_currency": l.doc_currency, "cost_centre": l.cost_centre,
            "profit_centre": l.profit_centre, "partner": l.customer or l.vendor or l.trading_partner, "text": l.text,
            "reference": h.reference if h else None, "user": h.user if h else None, "source": h.source if h else None,
            "clearing_doc": l.clearing_doc, "clearing_date": l.clearing_date, "ref": l.ref()}


def t_line_items(svc, user, i):
    hs = {h.doc_no: h for h in svc.port.doc_headers(i.company_code, i.fiscal_year, i.period)}
    lines = [l for l in svc.port.line_items(i.company_code, i.fiscal_year, i.period)
             if i.gl_account in (None, l.gl_account) and i.cost_centre in (None, l.cost_centre)]
    return {"currency": gl.currency_of(svc.port, i.company_code), "count": len(lines),
            "lines": [_line(l, hs.get(l.doc_no)) for l in lines]}


def t_document(svc, user, i):
    h, lines = svc.port.document(i.company_code, i.fiscal_year, i.doc_no)
    if h is None:
        raise ToolError(404, "document_not_found", f"No accounting document {i.doc_no} in {i.company_code}/{i.fiscal_year}.")
    net = sum((l.signed_local for l in lines), Decimal(0))
    return {"header": h, "lines": [_line(l, h) for l in lines], "balanced": net == 0, "net": net}


def t_cost_centres(svc, user, i):
    return gl.cost_centre_analysis(svc.port, i.company_code, i.fiscal_year, i.period)


ACTIONS = {
    "data_quality": "Confirm the extract is complete for the listed documents or accounts before relying on these balances.",
    "unusual_posting": "Review the document with its preparer and supporting evidence; confirm the business reason and approval.",
    "significant_movement": "Review the largest documents behind the movement and record the explanation in the close file.",
    "subledger_difference": "Trace the difference between the subledger open items and the reconciliation account, starting with items that have no GL document.",
    "aged_clearing_items": "Assign the aged open items to their owners and clear or explain each before close sign-off.",
    "intercompany_difference": "Agree the unmatched references with the counterpart company code and book or correct the missing side.",
    "close_overdue": "Confirm a completion time with the task owner and release dependent tasks once done.",
    "close_data_missing": "Obtain the close task list for this company code or connect its task source.",
    "close_bottleneck": "Review why this task runs late in consecutive closes and whether it can start earlier.",
}


def t_exceptions(svc, user, i):
    """Consolidated open financial exceptions with a suggested investigation action for each."""
    p, r, cc, fy, per = svc.port, svc.rules, i.company_code, i.fiscal_year, i.period
    ccy = gl.currency_of(p, cc)
    out = []

    def add(category, severity, title, detail, refs, rule_id, amount=None):
        out.append({"id": f"EX-{cc}-{fy}{per:02d}-{len(out) + 1:03d}", "category": category, "severity": severity,
                    "title": title, "detail": detail, "refs": refs, "rule_id": rule_id, "amount": amount, "currency": ccy,
                    "suggested_action": ACTIONS[category], "status": "open - for investigation"})

    for q_ in gl.completeness(p, cc, fy, per):
        add("data_quality", "high", q_["title"], q_["detail"], q_["refs"], q_["code"], q_["amount"])
    for c in gl.unusual_postings(p, r, cc, fy, per)["candidates"]:
        n = len(c["rules_fired"])
        add("unusual_posting", "high" if n >= 3 else "medium",
            f"Document {c['doc_no']} matches {n} unusual-posting rule{'s' if n > 1 else ''}",
            "; ".join(f"{f['rule_id']} {f['name']}: {f['detail']}" for f in c["rules_fired"]),
            [c["ref"]], ",".join(f["rule_id"] for f in c["rules_fired"]), c["amount"])
    for m in gl.movements(p, r, cc, fy, per)["rows"]:
        if m["significant"]:
            add("significant_movement", "medium", f"{m['gl_account']} {m['name']}: {m['basis']} changed by {m['change']} {ccy}",
                f"Current {m['current']}, prior {m['prior']}" + (f", {m['change_pct']}%" if m["change_pct"] is not None else "") +
                f". Thresholds: {m['threshold_abs']} {ccy} and {m['threshold_pct']}%.",
                [d["ref"] for d in m["top_documents"]], m["rule_id"], m["change"])
    for s in recon.subledger_vs_gl(p, r, cc, fy, per):
        if s["status"] == "difference":
            add("subledger_difference", "high", f"{s['type']} subledger differs from reconciliation account {s['gl_account']} by {s['difference']} {ccy}",
                f"Subledger open items {s['subledger_total']}, GL balance {s['gl_balance']}. "
                f"{len(s['items_without_gl_document'])} open item(s) have no GL document in the extract.",
                [o["ref"] for o in s["items_without_gl_document"]], "RC-02", s["difference"])
    for a in recon.clearing_items(p, r, cc, period_bounds(fy, per)[1])["accounts"]:
        if a["aged_count"]:
            add("aged_clearing_items", "medium", f"{a['aged_count']} aged open item(s) on {a['gl_account']} {a['name']}",
                f"Net {a['aged_amount']} {ccy} older than the configured age; oldest {a['oldest_days']} days.",
                [f"{cc}/{fy}/{a['gl_account']}"], "RC-01", a["aged_amount"])
    for pair in recon.intercompany(p, r, fy, per, set(user.company_codes)):
        if cc in (pair["receivable"]["company_code"], pair["payable"]["company_code"]) and pair["status"] == "difference":
            cv = pair["conversion"]
            add("intercompany_difference", "high",
                f"Intercompany {pair['receivable']['company_code']} receivable and {pair['payable']['company_code']} payable differ",
                f"Receivable {pair['receivable']['balance']} {pair['receivable']['currency']}; payable {pair['payable']['balance']} "
                f"{pair['payable']['currency']} = {cv['payable_converted']} {cv['to']} at rate set {cv['rate_set']} ({cv['rate']}). "
                f"Difference {pair['difference']} {cv['to']}. Unmatched references: {', '.join(pair['unmatched_references']) or 'none'}.",
                pair["unmatched_references"], "RC-03", None)
    st = close.status(p, cc, fy, per)
    if not st["data_available"]:
        add("close_data_missing", "high", "No close-task data for this company code and period", st["message"],
            [f"{cc}/{fy}/P{per:02d}"], "CL-DATA")
    for t in st["tasks"]:
        if t["overdue"]:
            blocks = [o["task_key"] for o in st["tasks"] if t["task_key"] in o["blocked_by"]]
            add("close_overdue", "high" if blocks else "medium", f"Close task {t['task_key']} overdue by {t['days_overdue']} day(s): {t['name']}",
                f"Owner role {t['owner_role']}, due {t['due_date'].isoformat()}, status {t['status']}." +
                (f" Blocks {', '.join(blocks)}." if blocks else "") +
                (f" Waiting on {', '.join(t['blocked_by'])}." if t["blocked_by"] else ""),
                [t["ref"]], "CL-STAT")
    for b in close.bottlenecks(p, r, cc, fy, per)["bottlenecks"]:
        add("close_bottleneck", "low", f"Recurring bottleneck: {b['task_key']} {b['name']}",
            f"Late in {b['late_in_periods']} of the last {b['periods_checked']} periods checked: " +
            ", ".join(f"{o['period']} ({o['days_late']}d, {o['state']})" for o in b["occurrences"]) + ".",
            [f"{cc}/{b['task_key']}"], "CL-BOT")
    order = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda e: order[e["severity"]])
    counts = {s: sum(1 for e in out if e["severity"] == s) for s in order}
    return {"currency": ccy, "exceptions": out, "counts": counts, "total": len(out),
            "note": "Each exception is a candidate for investigation, not a confirmed error."}


# ----------------------------------------------------------------------------- registry
@dataclass(frozen=True)
class ToolSpec:
    name: str
    agent: str
    description: str
    input_model: type[BaseModel]
    fn: Callable


_T = ToolSpec
TOOLS: dict[str, ToolSpec] = {t.name: t for t in [
    _T("get_gl_balance_summary", "gl_reconciliation", "Opening balance, debits, credits, movement and closing balance per GL account for a company code and period, with data completeness checks.", PeriodInput, t_gl_balance_summary),
    _T("analyse_gl_movements", "gl_reconciliation", "Period-on-period comparison per GL account with configurable significance thresholds and the largest documents behind each significant movement.", PeriodInput, t_gl_movements),
    _T("identify_unusual_postings", "gl_reconciliation", "Accounting documents matching configurable unusual-posting rules. Results are investigation candidates.", PeriodInput, t_unusual_postings),
    _T("get_open_reconciliation_items", "gl_reconciliation", "Open items on clearing accounts with ageing, subledger-to-GL comparison for AR and AP, and intercompany pair comparison.", PeriodInput, t_open_recon_items),
    _T("get_financial_close_status", "financial_close", "Close progress, phases, milestones and task list for a company code and period, plus a summary per authorised company code.", PeriodInput, t_close_status),
    _T("identify_overdue_close_tasks", "financial_close", "Overdue and blocked close tasks, pending reconciliation tasks and recurring bottlenecks.", PeriodInput, t_overdue_close_tasks),
    _T("get_receivables_summary", "cash_flow", "Open receivables at period end by ageing bucket and customer, with overdue items.", OpenItemInput, t_receivables),
    _T("get_payables_summary", "cash_flow", "Open payables at period end by ageing bucket and supplier, with overdue items.", OpenItemInput, t_payables),
    _T("calculate_expected_cash_inflows", "cash_flow", "ESTIMATE of receipts from open receivables over a horizon, using due dates and customer payment history, with confidence per item.", HorizonInput, t_inflows),
    _T("calculate_expected_cash_outflows", "cash_flow", "ESTIMATE of supplier payments from open payables over a horizon, using due dates and the configured payment run.", HorizonInput, t_outflows),
    _T("generate_working_capital_summary", "cash_flow", "Receivables, payables, inventory, net trade working capital, DSO, DPO and DIO with formulas, inputs and a three-period trend.", PeriodInput, t_working_capital),
    _T("get_gl_line_items", "gl_reconciliation", "Accounting line items for a company code and period, optionally filtered by GL account or cost centre.", LineItemInput, t_line_items),
    _T("get_accounting_document", "gl_reconciliation", "Header and line items of one accounting document.", DocumentInput, t_document),
    _T("analyse_cost_centre_movements", "gl_reconciliation", "Cost centre totals by account against the prior period with the largest documents.", PeriodInput, t_cost_centres),
    _T("get_financial_exceptions", "gl_reconciliation", "Consolidated open financial exceptions across GL, reconciliation and close, each with rule, evidence references and a suggested action.", PeriodInput, t_exceptions),
]}

ERROR_RESPONSES = {
    "400 invalid_input": "Input failed schema validation or the period is not available.",
    "401 unauthenticated": "Caller identity missing or unknown.",
    "403 forbidden_tool": "Caller's role does not include this tool.",
    "403 forbidden_company_code": "Caller is not assigned the company code.",
    "404 document_not_found": "Requested object does not exist in the source.",
    "503 source_unavailable": "The SAP adapter is not configured or the source cannot be reached.",
}


def manifest() -> list[dict]:
    from .security import ROLE_TOOLS
    return [{"name": t.name, "agent": t.agent, "description": t.description,
             "input_schema": t.input_model.model_json_schema(),
             "output": "Envelope {tool, data_label, source_system, generated_at, rules_version, inputs, audit_id, result}. "
                       "Result schemas are frozen in contracts/tool_contracts.json.",
             "authentication": "Platform identity (demo header locally; OIDC bearer token in production).",
             "authorization": {"permission": t.name, "roles": sorted(r for r, ts in ROLE_TOOLS.items() if t.name in ts),
                               "scope": "company_code must be assigned to the caller"},
             "errors": ERROR_RESPONSES,
             "audit": "One audit record per call: caller, role, inputs, status, duration, result digest, rules version, source system.",
             "side_effects": "none (read-only)"} for t in TOOLS.values()]


def execute(svc: Services, user: User, name: str, payload: dict, parent_id: str | None = None) -> dict:
    """Validate, authorise, run and audit one tool call. Returns the envelope with a JSON-friendly result."""
    started = time.perf_counter()
    spec = TOOLS.get(name)
    base = {"user_id": user.user_id, "role": user.role, "action": "tool", "name": name, "parent_id": parent_id,
            "inputs": payload, "company_code": str(payload.get("company_code"))[:8] if isinstance(payload, dict) else None,
            "rules_version": svc.rules.version, "source_system": svc.port.source_system, "data_label": svc.data_label}

    def fail(status, code, message, audit_status):
        svc.audit.record(**base, status=audit_status, error_code=code, duration_ms=int((time.perf_counter() - started) * 1000))
        raise ToolError(status, code, message)

    if spec is None:
        fail(404, "unknown_tool", f"Unknown tool '{name}'.", "invalid")
    try:
        inp = spec.input_model.model_validate(payload)
    except ValidationError as e:
        fail(400, "invalid_input", "; ".join(f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in e.errors()), "invalid")
    try:
        authorise(user, name, inp.company_code)
    except AuthError as e:
        fail(e.status, e.code, e.message, "denied")
    period = getattr(inp, "period", None)
    if period is not None and (inp.fiscal_year, period) not in svc.port.available_periods(inp.company_code):
        fail(400, "invalid_input", f"Period {inp.fiscal_year}/{period:02d} is not available for {inp.company_code}.", "invalid")
    try:
        result = to_plain(spec.fn(svc, user, inp))
    except ToolError as e:
        fail(e.status, e.code, e.message, "error")
    except Exception as e:  # source failures must be visible, never silently empty
        from .sap.base import AdapterNotConfigured
        if isinstance(e, AdapterNotConfigured):
            fail(503, "source_unavailable", str(e), "error")
        fail(500, "internal_error", f"{type(e).__name__}: {e}", "error")
    audit_id = svc.audit.record(**base, status="ok", fiscal_year=inp.fiscal_year, period=period, result=result,
                                duration_ms=int((time.perf_counter() - started) * 1000))
    return {"tool": name, "data_label": svc.data_label, "source_system": svc.port.source_system,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "rules_version": svc.rules.version, "inputs": inp.model_dump(), "audit_id": audit_id, "result": result}

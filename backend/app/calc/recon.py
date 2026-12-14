"""Reconciliation calculations: clearing-account open items, subledger to GL, intercompany."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from ..domain import period_bounds, q
from ..rules import RuleSet
from ..sap.base import FinanceReadPort
from .gl import ZERO, balances, currency_of


def bucket_label(days: int, bounds: list[int], first: str = "0") -> str:
    lo = None
    for b in bounds:
        if days <= b:
            return f"{first if lo is None else lo + 1}-{b}"
        lo = b
    return f"{bounds[-1]}+"


def bucket_labels(bounds: list[int], first: str = "0") -> list[str]:
    return [bucket_label(b, bounds, first) for b in bounds] + [f"{bounds[-1]}+"]


def clearing_items(port: FinanceReadPort, rules: RuleSet, company_code: str, key_date: date) -> dict:
    """Open items on open-item-managed GL accounts at the key date, aged from posting date (RC-01)."""
    ccy = currency_of(port, company_code)
    cfg = rules.resolve(company_code=company_code, currency=ccy)["ageing"]
    bounds, aged_days = cfg["recon_buckets"], cfg["recon_aged_days"]
    accounts, items = [], []
    for a in port.gl_accounts(company_code):
        if not a.open_item_managed:
            continue
        open_lines = [l for l in port.open_item_account_lines(company_code, a.account)
                      if l.posting_date <= key_date and (l.clearing_date is None or l.clearing_date > key_date)]
        buckets = {b: ZERO for b in bucket_labels(bounds)}
        for l in open_lines:
            age = (key_date - l.posting_date).days
            b = bucket_label(age, bounds)
            buckets[b] += l.signed_local
            items.append({"gl_account": a.account, "account_name": a.name, "doc_no": l.doc_no, "line_no": l.line_no,
                          "fiscal_year": l.fiscal_year, "posting_date": l.posting_date, "amount": l.signed_local,
                          "currency": ccy, "amount_doc": l.signed_doc, "doc_currency": l.doc_currency,
                          "age_days": age, "bucket": b, "aged": age > aged_days, "text": l.text,
                          "partner": l.vendor or l.customer, "ref": l.ref()})
        accounts.append({"gl_account": a.account, "name": a.name, "open_count": len(open_lines),
                         "net_amount": sum((l.signed_local for l in open_lines), ZERO),
                         "aged_count": sum(1 for l in open_lines if (key_date - l.posting_date).days > aged_days),
                         "aged_amount": sum((l.signed_local for l in open_lines if (key_date - l.posting_date).days > aged_days), ZERO),
                         "oldest_days": max(((key_date - l.posting_date).days for l in open_lines), default=0),
                         "buckets": [{"bucket": b, "amount": v} for b, v in buckets.items()]})
    items.sort(key=lambda i: -i["age_days"])
    return {"currency": ccy, "key_date": key_date, "aged_threshold_days": aged_days, "accounts": accounts, "items": items}


def subledger_vs_gl(port: FinanceReadPort, rules: RuleSet, company_code: str, fiscal_year: int, period: int) -> list[dict]:
    """Open subledger items at period end against the reconciliation account balance (RC-02)."""
    ccy = currency_of(port, company_code)
    tol = Decimal(rules.resolve(company_code=company_code, currency=ccy)["reconciliation"]["subledger_tolerance"])
    key_date = period_bounds(fiscal_year, period)[1]
    closing = {r["gl_account"]: r["closing"] for r in balances(port, company_code, fiscal_year, period)["rows"]}
    out = []
    for a in port.gl_accounts(company_code):
        if not a.reconciliation_for:
            continue
        kind = a.reconciliation_for
        open_items = [i for i in port.subledger_items(company_code, kind) if i.is_open_at(key_date)]
        sub_total = sum((i.amount_local for i in open_items), ZERO)
        gl_bal = closing.get(a.account, ZERO) * (1 if kind == "AR" else -1)
        diff = sub_total - gl_bal
        orphans = [i for i in open_items if port.document(company_code, i.fiscal_year, i.doc_no)[0] is None]
        out.append({"type": kind, "gl_account": a.account, "name": a.name, "currency": ccy, "key_date": key_date,
                    "subledger_total": sub_total, "subledger_item_count": len(open_items), "gl_balance": gl_bal,
                    "difference": diff, "tolerance": tol,
                    "status": "reconciled" if abs(diff) <= tol else "difference",
                    "items_without_gl_document": [{"ref": i.ref(), "partner": i.partner, "amount": i.amount_local,
                                                   "posting_date": i.posting_date, "reference": i.reference} for i in orphans],
                    "unexplained_difference": diff - sum((i.amount_local for i in orphans), ZERO)})
    return out


def intercompany(port: FinanceReadPort, rules: RuleSet, fiscal_year: int, period: int,
                 allowed_company_codes: set[str] | None = None) -> list[dict]:
    """Intercompany receivable against the counterpart payable (RC-03).

    Each side is reported in its own currency. A difference is only computed when
    the rule set names a conversion rate set and the port returns a rate for it.
    """
    key_date = period_bounds(fiscal_year, period)[1]
    out = []
    for pair in rules.intercompany_pairs:
        rec, pay = pair["receivable"], pair["payable"]
        if allowed_company_codes is not None and not {rec["company_code"], pay["company_code"]} <= allowed_company_codes:
            continue

        def side(spec):
            first_fy, first_p = port.first_loaded_period(spec["company_code"])
            total, docs = ZERO, defaultdict(Decimal)
            for p in range(first_p if first_fy == fiscal_year else 1, period + 1):
                for l in port.line_items(spec["company_code"], fiscal_year, p):
                    if l.gl_account == spec["gl_account"] and l.trading_partner == spec["partner"]:
                        total += l.signed_local
                        docs[port.document(spec["company_code"], fiscal_year, l.doc_no)[0].reference] += l.signed_doc
            return total, docs

        rec_total, rec_docs = side(rec)
        pay_total, pay_docs = side(pay)
        rec_ccy, pay_ccy = currency_of(port, rec["company_code"]), currency_of(port, pay["company_code"])
        cfg = rules.resolve(company_code=rec["company_code"], currency=rec_ccy)["reconciliation"]
        rate_set = cfg.get("conversion_rate_set")
        rate = port.exchange_rate(rate_set, pay_ccy, rec_ccy, key_date) if rate_set else None
        row = {"receivable": {**rec, "balance": rec_total, "currency": rec_ccy},
               "payable": {**pay, "balance": -pay_total, "currency": pay_ccy},
               "key_date": key_date, "comparable": rate is not None, "conversion": None, "difference": None,
               "status": "not comparable: no approved conversion method configured",
               "unmatched_references": sorted(set(rec_docs) ^ set(pay_docs))}
        if rate is not None:
            converted = q(-pay_total * rate, rec_ccy)
            diff = rec_total - converted
            row.update(conversion={"rate_set": rate_set, "rate": rate, "from": pay_ccy, "to": rec_ccy,
                                   "rate_date": key_date, "payable_converted": converted},
                       difference=diff,
                       status="matched" if abs(diff) <= Decimal(cfg["intercompany_tolerance"]) else "difference")
        out.append(row)
    return out

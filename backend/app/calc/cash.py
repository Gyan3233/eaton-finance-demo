"""Receivables, payables, cash visibility estimates and working capital indicators.

Estimates here are a short-term visibility aid built from open items and
payment history only. They are not a treasury cash forecast.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from ..domain import OpenItem, period_bounds, prior_period
from ..rules import RuleSet
from ..sap.base import FinanceReadPort
from .gl import ZERO, balances, currency_of
from .recon import bucket_label, bucket_labels

ONE_DP = Decimal("0.1")


def _mean(values: list[int]) -> Decimal | None:
    return None if not values else (Decimal(sum(values)) / len(values)).quantize(ONE_DP, rounding=ROUND_HALF_UP)


def open_item_summary(port: FinanceReadPort, rules: RuleSet, company_code: str, kind: str, key_date: date,
                      document_currency: str | None = None) -> dict:
    """Open AR or AP at the key date by ageing bucket and partner (AG-01).

    Without `document_currency`, amounts are in company code currency. With it,
    only items in that document currency are included and amounts are in that
    currency. Amounts in different currencies are never added together.
    """
    local = currency_of(port, company_code)
    bounds = rules.resolve(company_code=company_code, currency=local)["ageing"]["open_item_buckets"]
    all_open = [i for i in port.subledger_items(company_code, kind) if i.is_open_at(key_date)]
    by_ccy = defaultdict(lambda: [ZERO, 0])
    for i in all_open:
        by_ccy[i.doc_currency][0] += i.amount_doc
        by_ccy[i.doc_currency][1] += 1
    items = [i for i in all_open if document_currency in (None, i.doc_currency)]
    ccy = document_currency or local
    amt = (lambda i: i.amount_doc) if document_currency else (lambda i: i.amount_local)
    labels = ["Not due"] + bucket_labels(bounds, first="1")
    buckets = {b: [ZERO, 0] for b in labels}
    partners: dict[str, dict] = {}
    rows = []
    for i in items:
        overdue = (key_date - i.due_date).days
        b = "Not due" if overdue <= 0 else bucket_label(overdue, bounds, first="1")
        buckets[b][0] += amt(i)
        buckets[b][1] += 1
        p = partners.setdefault(i.partner, {"partner": i.partner, "name": i.partner_name, "open": ZERO, "overdue": ZERO,
                                            "items": 0, "max_days_overdue": 0})
        p["open"] += amt(i)
        p["items"] += 1
        if overdue > 0:
            p["overdue"] += amt(i)
            p["max_days_overdue"] = max(p["max_days_overdue"], overdue)
        rows.append({"doc_no": i.doc_no, "fiscal_year": i.fiscal_year, "partner": i.partner, "name": i.partner_name,
                     "posting_date": i.posting_date, "due_date": i.due_date, "days_overdue": max(overdue, 0),
                     "bucket": b, "amount": amt(i), "currency": ccy, "amount_local": i.amount_local,
                     "local_currency": i.local_currency, "amount_doc": i.amount_doc, "doc_currency": i.doc_currency,
                     "reference": i.reference, "ref": i.ref()})
    rows.sort(key=lambda r: (-r["days_overdue"], -r["amount"]))
    total = sum((amt(i) for i in items), ZERO)
    overdue_total = sum((r["amount"] for r in rows if r["days_overdue"] > 0), ZERO)
    return {"kind": kind, "key_date": key_date, "currency": ccy,
            "amount_basis": "document currency" if document_currency else "company code currency",
            "total_open": total, "open_count": len(items), "overdue_total": overdue_total,
            "overdue_count": sum(1 for r in rows if r["days_overdue"] > 0),
            "overdue_share_pct": None if total == 0 else (overdue_total / total * 100).quantize(ONE_DP, rounding=ROUND_HALF_UP),
            "buckets": [{"bucket": b, "amount": v[0], "count": v[1]} for b, v in buckets.items()],
            "by_partner": sorted(partners.values(), key=lambda p: -p["open"]),
            "items": rows,
            "by_document_currency": [{"currency": c, "amount": v[0], "count": v[1]} for c, v in sorted(by_ccy.items())]}


def payment_behaviour(items: list[OpenItem], key_date: date, since: date | None = None) -> dict[str, dict]:
    """Days between due date and clearing date per partner, from items cleared on or before the key date (CF-HIST)."""
    days: dict[str, list[int]] = defaultdict(list)
    for i in items:
        if i.clearing_date and i.clearing_date <= key_date and (since is None or i.clearing_date >= since) and i.amount_local > 0:
            days[i.partner].append((i.clearing_date - i.due_date).days)
    return {p: {"cleared_items": len(v), "avg_days_late": _mean(v)} for p, v in days.items()}


def _weekly_buckets(key_date: date, horizon: int, width: int) -> list[tuple[str, date, date]]:
    out, start = [], key_date + timedelta(days=1)
    end_h = key_date + timedelta(days=horizon)
    while start <= end_h:
        end = min(start + timedelta(days=width - 1), end_h)
        out.append((f"{start:%d %b} - {end:%d %b}", start, end))
        start = end + timedelta(days=1)
    return out


def expected_inflows(port: FinanceReadPort, rules: RuleSet, company_code: str, key_date: date,
                     horizon_days: int | None = None) -> dict:
    """Estimated receipts from open receivables (CF-IN-01).

    Expected date = due date + the customer's average historical days late.
    If the customer has fewer cleared items than `min_history_items`, the company
    code average is used (medium confidence); with no history at all, the due
    date is used (low confidence). Items already overdue get no date.
    """
    ccy = currency_of(port, company_code)
    cfg = rules.resolve(company_code=company_code, currency=ccy)["cash"]
    horizon = horizon_days or cfg["horizon_days"]
    all_items = port.subledger_items(company_code, "AR")
    hist = payment_behaviour(all_items, key_date)
    all_days = [(i.clearing_date - i.due_date).days for i in all_items
                if i.clearing_date and i.clearing_date <= key_date and i.amount_local > 0]
    cc_avg = _mean(all_days)
    windows = _weekly_buckets(key_date, horizon, cfg["bucket_days"])
    buckets = {w[0]: {"label": w[0], "from": w[1], "to": w[2], "amount": ZERO, "count": 0,
                      "high": ZERO, "medium": ZERO, "low": ZERO} for w in windows}
    overdue = {"amount": ZERO, "count": 0}
    beyond = {"amount": ZERO, "count": 0}
    rows = []
    for i in all_items:
        if not i.is_open_at(key_date):
            continue
        h = hist.get(i.partner)
        if h and h["cleared_items"] >= cfg["min_history_items"]:
            delay, basis, conf = h["avg_days_late"], "customer payment history", "high"
        elif cc_avg is not None:
            delay, basis, conf = cc_avg, "company code average (customer history below minimum)", "medium"
        else:
            delay, basis, conf = Decimal(0), "due date only (no payment history)", "low"
        row = {"doc_no": i.doc_no, "partner": i.partner, "name": i.partner_name, "due_date": i.due_date,
               "amount": i.amount_local, "currency": ccy, "basis": basis, "confidence": conf,
               "history_items": h["cleared_items"] if h else 0, "assumed_days_late": delay, "ref": i.ref()}
        if i.due_date < key_date:
            row.update(expected_date=None, bucket="Overdue - timing uncertain", confidence="low",
                       basis="already overdue: no date estimated")
            overdue["amount"] += i.amount_local
            overdue["count"] += 1
        else:
            exp = i.due_date + timedelta(days=int(delay.to_integral_value(rounding=ROUND_HALF_UP)))
            exp = max(exp, key_date + timedelta(days=1))
            row["expected_date"] = exp
            w = next((w for w in windows if w[1] <= exp <= w[2]), None)
            if w:
                b = buckets[w[0]]
                b["amount"] += i.amount_local
                b["count"] += 1
                b[conf] += i.amount_local
                row["bucket"] = w[0]
            else:
                beyond["amount"] += i.amount_local
                beyond["count"] += 1
                row["bucket"] = "Beyond horizon"
        rows.append(row)
    rows.sort(key=lambda r: (r["expected_date"] or date.max, -r["amount"]))
    open_partners = {r["partner"] for r in rows}
    with_hist = {p for p in open_partners if hist.get(p, {}).get("cleared_items", 0) >= cfg["min_history_items"]}
    return {"label": "ESTIMATE", "direction": "inflow", "currency": ccy, "key_date": key_date, "horizon_days": horizon,
            "horizon_total": sum((b["amount"] for b in buckets.values()), ZERO),
            "buckets": list(buckets.values()), "overdue_timing_uncertain": overdue, "beyond_horizon": beyond,
            "items": rows,
            "history_coverage": {"customers_with_open_items": len(open_partners), "with_sufficient_history": len(with_hist),
                                 "without_sufficient_history": sorted(open_partners - with_hist),
                                 "min_history_items": cfg["min_history_items"], "company_code_avg_days_late": cc_avg},
            "assumptions": [
                "Expected date = due date + average historical days late for the customer.",
                f"Customers with fewer than {cfg['min_history_items']} cleared items use the company code average and are marked medium confidence.",
                "Overdue items are excluded from dated buckets because their timing cannot be estimated from history.",
                "Open items only: unbilled orders, disputes, credit notes in progress and non-trade receipts are not included.",
            ]}


def expected_outflows(port: FinanceReadPort, rules: RuleSet, company_code: str, key_date: date,
                      horizon_days: int | None = None) -> dict:
    """Estimated supplier payments from open payables (CF-OUT-01): first payment run on or after the due date."""
    ccy = currency_of(port, company_code)
    cfg = rules.resolve(company_code=company_code, currency=ccy)["cash"]
    horizon = horizon_days or cfg["horizon_days"]
    run_wd = cfg["payment_run_weekday"]
    windows = _weekly_buckets(key_date, horizon, cfg["bucket_days"])
    buckets = {w[0]: {"label": w[0], "from": w[1], "to": w[2], "amount": ZERO, "count": 0} for w in windows}
    overdue = {"amount": ZERO, "count": 0}
    beyond = {"amount": ZERO, "count": 0}
    by_supplier: dict[str, dict] = {}
    rows = []
    for i in port.subledger_items(company_code, "AP"):
        if not i.is_open_at(key_date):
            continue
        row = {"doc_no": i.doc_no, "partner": i.partner, "name": i.partner_name, "due_date": i.due_date,
               "amount": i.amount_local, "currency": ccy, "ref": i.ref(), "basis": "payment run on or after due date"}
        if i.due_date < key_date:
            row.update(expected_date=None, bucket="Overdue - awaiting payment release", basis="already due: no date estimated")
            overdue["amount"] += i.amount_local
            overdue["count"] += 1
        else:
            exp = i.due_date + timedelta(days=(run_wd - i.due_date.weekday()) % 7)
            if exp <= key_date:
                exp += timedelta(days=7)
            row["expected_date"] = exp
            w = next((w for w in windows if w[1] <= exp <= w[2]), None)
            if w:
                buckets[w[0]]["amount"] += i.amount_local
                buckets[w[0]]["count"] += 1
                row["bucket"] = w[0]
                s = by_supplier.setdefault(i.partner, {"partner": i.partner, "name": i.partner_name, "amount": ZERO, "items": 0})
                s["amount"] += i.amount_local
                s["items"] += 1
            else:
                beyond["amount"] += i.amount_local
                beyond["count"] += 1
                row["bucket"] = "Beyond horizon"
        rows.append(row)
    rows.sort(key=lambda r: (r["expected_date"] or date.min, -r["amount"]))
    weekday = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][run_wd]
    return {"label": "ESTIMATE", "direction": "outflow", "currency": ccy, "key_date": key_date, "horizon_days": horizon,
            "horizon_total": sum((b["amount"] for b in buckets.values()), ZERO),
            "buckets": list(buckets.values()), "overdue_awaiting_release": overdue, "beyond_horizon": beyond,
            "by_supplier": sorted(by_supplier.values(), key=lambda s: -s["amount"]), "items": rows,
            "assumptions": [
                f"Expected date = first {weekday} payment run on or after the due date (configured policy).",
                "Items already due are shown separately because release timing is a payment decision.",
                "Open supplier items only: payroll, tax, capital expenditure and financing flows are not included.",
            ]}


def working_capital(port: FinanceReadPort, rules: RuleSet, company_code: str, fiscal_year: int, period: int) -> dict:
    """AR, AP, inventory and day-based indicators with formula and inputs (WC-01..WC-04)."""
    ccy = currency_of(port, company_code)
    cfg = rules.resolve(company_code=company_code, currency=ccy)["working_capital"]

    def snapshot(fy, p):
        start, end = period_bounds(fy, p)
        days = (end - start).days + 1
        bal = balances(port, company_code, fy, p)["rows"]
        ar = sum((i.amount_local for i in port.subledger_items(company_code, "AR") if i.is_open_at(end)), ZERO)
        ap = sum((i.amount_local for i in port.subledger_items(company_code, "AP") if i.is_open_at(end)), ZERO)
        inv = sum((r["closing"] for r in bal if r["group"] in cfg["inventory_groups"]), ZERO)
        revenue = -sum((r["movement"] for r in bal if r["group"] in cfg["revenue_groups"]), ZERO)
        cogs = sum((r["movement"] for r in bal if r["group"] in cfg["cogs_groups"]), ZERO)

        def ratio(num, den):
            return None if den <= 0 else (num / den * days).quantize(ONE_DP, rounding=ROUND_HALF_UP)

        ar_items = port.subledger_items(company_code, "AR")
        ap_items = port.subledger_items(company_code, "AP")
        coll = [(i.clearing_date - i.due_date).days for i in ar_items if i.clearing_date and start <= i.clearing_date <= end]
        paid = [(i.clearing_date - i.due_date).days for i in ap_items if i.clearing_date and start <= i.clearing_date <= end]
        overdue_ar = sum((i.amount_local for i in ar_items if i.is_open_at(end) and i.due_date < end), ZERO)
        return {"fiscal_year": fy, "period": p, "period_days": days, "key_date": end,
                "receivables": ar, "overdue_receivables": overdue_ar, "payables": ap, "inventory": inv,
                "net_trade_working_capital": ar + inv - ap, "revenue": revenue, "cogs": cogs,
                "dso": ratio(ar, revenue), "dpo": ratio(ap, cogs), "dio": ratio(inv, cogs),
                "avg_days_late_collections": _mean(coll), "collections_cleared": len(coll),
                "avg_days_late_payments": _mean(paid), "payments_cleared": len(paid)}

    cur = snapshot(fiscal_year, period)
    trend, fy, p = [cur], fiscal_year, period
    for _ in range(2):
        fy, p = prior_period(fy, p)
        if (fy, p) < port.first_loaded_period(company_code):
            break
        trend.append(snapshot(fy, p))
    trend.reverse()
    return {"currency": ccy, "current": cur, "trend": trend,
            "formulas": {
                "net_trade_working_capital": "open receivables + inventory closing balance - open payables",
                "dso": "open receivables / revenue of the period x days in the period",
                "dpo": "open payables / cost of goods sold of the period x days in the period",
                "dio": "inventory closing balance / cost of goods sold of the period x days in the period",
            },
            "notes": ["Single-period indicators move with invoice timing; compare the trend rather than one value.",
                      "Revenue and cost of goods sold are the period movements of the account groups configured in the rule set."]}

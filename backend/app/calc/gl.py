"""General ledger calculations: balances, movements, unusual postings, completeness.

Pure, deterministic functions over the read port and the rule set. No language
model is involved anywhere in this package. All amounts are Decimal, signed
debit-positive, in company code currency unless a field name says otherwise.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from ..domain import period_bounds, prior_period
from ..rules import RuleSet
from ..sap.base import FinanceReadPort

ZERO = Decimal(0)


def pct(change: Decimal, base: Decimal) -> Decimal | None:
    if base == 0:
        return None
    return (change / abs(base) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def currency_of(port: FinanceReadPort, company_code: str) -> str:
    return next(c.currency for c in port.company_codes() if c.code == company_code)


def has_prior(port: FinanceReadPort, company_code: str, fiscal_year: int, period: int) -> bool:
    return prior_period(fiscal_year, period) >= port.first_loaded_period(company_code)


def balances(port: FinanceReadPort, company_code: str, fiscal_year: int, period: int) -> dict:
    """Opening, debit, credit, movement and closing balance per GL account (rule CALC-GL-01)."""
    accounts = {a.account: a for a in port.gl_accounts(company_code)}
    opening, debit, credit = defaultdict(Decimal), defaultdict(Decimal), defaultdict(Decimal)
    for t in port.period_totals(company_code, fiscal_year):
        if t.period < period:
            opening[t.gl_account] += t.debit - t.credit
        elif t.period == period:
            debit[t.gl_account] += t.debit
            credit[t.gl_account] += t.credit
    rows = []
    for acct in sorted(set(opening) | set(debit) | set(credit) | set(accounts)):
        a = accounts.get(acct)
        mov = debit[acct] - credit[acct]
        rows.append({
            "gl_account": acct, "name": a.name if a else "(account not in master data)",
            "account_type": a.account_type if a else "?", "group": a.group if a else "unknown",
            "opening": opening[acct], "debit": debit[acct], "credit": credit[acct],
            "movement": mov, "closing": opening[acct] + mov,
        })
    total_d, total_c = sum(debit.values(), ZERO), sum(credit.values(), ZERO)
    return {"currency": currency_of(port, company_code), "rows": rows,
            "totals": {"debit": total_d, "credit": total_c, "period_debits_equal_credits": total_d == total_c,
                       "closing_sum": sum((r["closing"] for r in rows), ZERO)}}


def _doc_net_by_account(lines) -> dict[str, dict[str, Decimal]]:
    out: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for l in lines:
        out[l.gl_account][l.doc_no] += l.signed_local
    return out


def movements(port: FinanceReadPort, rules: RuleSet, company_code: str, fiscal_year: int, period: int) -> dict:
    """Period-on-period comparison with configurable significance (rules MV-01, MV-02).

    P&L accounts compare period activity with prior-period activity.
    Balance sheet accounts compare closing balance with prior closing balance.
    """
    cur = balances(port, company_code, fiscal_year, period)
    ccy = cur["currency"]
    cfg = rules.resolve(company_code=company_code, currency=ccy, fiscal_year=fiscal_year, period=period)["movement"]
    prior_available = has_prior(port, company_code, fiscal_year, period)
    prev = {}
    if prior_available:
        py, pp = prior_period(fiscal_year, period)
        prev = {r["gl_account"]: r for r in balances(port, company_code, py, pp)["rows"]}
    headers = {h.doc_no: h for h in port.doc_headers(company_code, fiscal_year, period)}
    by_acct = _doc_net_by_account(port.line_items(company_code, fiscal_year, period))
    rows = []
    for r in cur["rows"]:
        p = prev.get(r["gl_account"])
        is_pl = r["account_type"] == "PL"
        current = r["movement"] if is_pl else r["closing"]
        prior = (p["movement"] if is_pl else p["closing"]) if p else (None if not prior_available else ZERO)
        if not is_pl and prior is None:
            prior = r["opening"]
        abs_thr = Decimal(cfg["pl_abs" if is_pl else "bs_abs"])
        pct_thr = Decimal(cfg["pl_pct" if is_pl else "bs_pct"])
        change = None if prior is None else current - prior
        change_pct = None if change is None else pct(change, prior)
        significant = (change is not None and r["group"] not in cfg["exclude_groups"]
                       and abs(change) >= abs_thr and (change_pct is None or abs(change_pct) >= pct_thr))
        row = {**{k: r[k] for k in ("gl_account", "name", "account_type", "group")},
               "basis": "period activity" if is_pl else "closing balance",
               "current": current, "prior": prior, "change": change, "change_pct": change_pct,
               "significant": significant, "rule_id": "MV-01" if is_pl else "MV-02",
               "threshold_abs": abs_thr, "threshold_pct": pct_thr, "top_documents": []}
        if significant:
            docs = sorted(by_acct.get(r["gl_account"], {}).items(), key=lambda kv: -abs(kv[1]))[:3]
            row["top_documents"] = [{"doc_no": d, "amount": amt,
                                     "posting_date": headers[d].posting_date if d in headers else None,
                                     "text": headers[d].header_text if d in headers else "",
                                     "ref": f"{company_code}/{fiscal_year}/{d}"} for d, amt in docs]
        rows.append(row)
    return {"currency": ccy, "prior_period_available": prior_available, "rows": rows,
            "significant_count": sum(r["significant"] for r in rows), "rules_version": rules.version}


def completeness(port: FinanceReadPort, company_code: str, fiscal_year: int, period: int) -> list[dict]:
    """Data completeness checks (DQ-01..DQ-03). Each issue lists the accounts it makes unreliable."""
    issues = []
    lines = port.line_items(company_code, fiscal_year, period)
    by_doc: dict[str, list] = defaultdict(list)
    for l in lines:
        by_doc[l.doc_no].append(l)
    for doc, ls in sorted(by_doc.items()):
        net = sum((l.signed_local for l in ls), ZERO)
        if net != 0:
            issues.append({"code": "DQ-01", "title": "Document does not balance in the line-item data",
                           "detail": f"Document {doc}: debits and credits differ by {abs(net)}. One or more lines may be missing from the extract.",
                           "refs": [f"{company_code}/{fiscal_year}/{doc}"], "accounts": sorted({l.gl_account for l in ls}),
                           "amount": abs(net)})
    line_d, line_c = defaultdict(Decimal), defaultdict(Decimal)
    for l in lines:
        (line_d if l.dc == "S" else line_c)[l.gl_account] += l.amount_local
    for t in port.period_totals(company_code, fiscal_year):
        if t.period == period and (t.debit != line_d[t.gl_account] or t.credit != line_c[t.gl_account]):
            diff = (t.debit - t.credit) - (line_d[t.gl_account] - line_c[t.gl_account])
            issues.append({"code": "DQ-02", "title": "Period totals disagree with line items",
                           "detail": f"Account {t.gl_account}: period totals and the sum of line items differ by {abs(diff)}. "
                                     "Balances use the totals; line-item drill-down is incomplete.",
                           "refs": [f"{company_code}/{fiscal_year}/P{period:02d}/{t.gl_account}"],
                           "accounts": [t.gl_account], "amount": abs(diff)})
    start, end = period_bounds(fiscal_year, period)
    for h in port.doc_headers(company_code, fiscal_year, period):
        if not (start <= h.posting_date <= end):
            issues.append({"code": "DQ-03", "title": "Posting date outside the document's fiscal period",
                           "detail": f"Document {h.doc_no} carries period {period} but posting date {h.posting_date.isoformat()}.",
                           "refs": [f"{company_code}/{fiscal_year}/{h.doc_no}"], "accounts": [], "amount": None})
    return issues


def unusual_postings(port: FinanceReadPort, rules: RuleSet, company_code: str, fiscal_year: int, period: int) -> dict:
    """Rule-based investigation candidates (UP-01..UP-07). A candidate is not a finding of error or fraud."""
    ccy = currency_of(port, company_code)
    cfg = rules.resolve(company_code=company_code, currency=ccy, fiscal_year=fiscal_year, period=period)["unusual"]
    start, end = period_bounds(fiscal_year, period)
    headers = {h.doc_no: h for h in port.doc_headers(company_code, fiscal_year, period)}
    by_doc: dict[str, list] = defaultdict(list)
    for l in port.line_items(company_code, fiscal_year, period):
        by_doc[l.doc_no].append(l)

    def on(rule: str) -> bool:
        return cfg.get(rule, {}).get("enabled", False)

    # duplicate candidates need the prior period as well
    dup_pool = []
    periods = [(fiscal_year, period)] + ([prior_period(fiscal_year, period)] if has_prior(port, company_code, fiscal_year, period) else [])
    for fy, p in periods:
        hs = {h.doc_no: h for h in port.doc_headers(company_code, fy, p)}
        for l in port.line_items(company_code, fy, p):
            partner = l.vendor or l.customer
            a = next((x for x in port.gl_accounts(company_code) if x.account == l.gl_account), None)
            if partner and a and a.reconciliation_for and l.doc_no in hs and hs[l.doc_no].reference:
                is_invoice = (a.reconciliation_for == "AP" and l.dc == "H") or (a.reconciliation_for == "AR" and l.dc == "S")
                if is_invoice:
                    dup_pool.append((partner, hs[l.doc_no].reference, l.amount_doc, l.doc_currency, hs[l.doc_no]))
    dups: dict[str, list[str]] = defaultdict(list)
    if on("UP-05"):
        window = timedelta(days=cfg["UP-05"]["window_days"])
        groups = defaultdict(list)
        for partner, ref, amt, cur, h in dup_pool:
            groups[(partner, ref, amt, cur)].append(h)
        for (partner, ref, amt, cur), hs in groups.items():
            for h in hs:
                twins = [o.doc_no for o in hs if o.doc_no != h.doc_no and abs(o.posting_date - h.posting_date) <= window]
                if twins and h.doc_no in headers:
                    dups[h.doc_no] = [f"partner {partner}, reference {ref}, amount {amt} {cur}; also on document(s) {', '.join(sorted(twins))}"]

    candidates = []
    for doc, h in headers.items():
        ls = by_doc.get(doc, [])
        amount = sum((l.amount_local for l in ls if l.dc == "S"), ZERO)
        manual = h.source == "manual"
        fired = []

        def fire(rule, detail):
            fired.append({"rule_id": rule, "name": cfg[rule]["name"], "detail": detail})

        if on("UP-01") and manual and amount >= Decimal(cfg["UP-01"]["manual_amount_threshold"]):
            fire("UP-01", f"manual document amount {amount} {ccy} is at or above the threshold {cfg['UP-01']['manual_amount_threshold']} {ccy}")
        if on("UP-02") and (manual or not cfg["UP-02"]["manual_only"]) and h.posting_date.weekday() in cfg["UP-02"]["non_working_weekdays"]:
            fire("UP-02", f"posting date {h.posting_date.isoformat()} is a {h.posting_date:%A}")
        if on("UP-03") and (manual or not cfg["UP-03"]["manual_only"]):
            unit, minimum = Decimal(cfg["UP-03"]["round_unit"]), Decimal(cfg["UP-03"]["min_amount"])
            if amount >= minimum and amount % unit == 0:
                fire("UP-03", f"amount {amount} {ccy} is a multiple of {unit} and at or above {minimum}")
        if on("UP-04"):
            hit = sorted({l.gl_account for l in ls} & set(cfg["UP-04"]["sensitive_accounts"]))
            if hit:
                fire("UP-04", f"posts to sensitive account(s) {', '.join(hit)}")
        if doc in dups:
            fire("UP-05", dups[doc][0])
        if on("UP-06") and not (start <= h.posting_date <= end):
            fire("UP-06", f"fiscal period {period} but posting date {h.posting_date.isoformat()}")
        if on("UP-07"):
            lag = (h.posting_date - h.document_date).days
            if lag > cfg["UP-07"]["max_days_between_document_and_posting"]:
                fire("UP-07", f"posted {lag} days after document date {h.document_date.isoformat()} (limit {cfg['UP-07']['max_days_between_document_and_posting']})")
        if fired:
            candidates.append({"doc_no": doc, "fiscal_year": fiscal_year, "doc_type": h.doc_type,
                               "posting_date": h.posting_date, "document_date": h.document_date, "user": h.user,
                               "source": h.source, "reference": h.reference, "text": h.header_text,
                               "amount": amount, "currency": ccy, "rules_fired": fired,
                               "accounts": sorted({l.gl_account for l in ls}),
                               "ref": f"{company_code}/{fiscal_year}/{doc}"})
    candidates.sort(key=lambda c: (-len(c["rules_fired"]), -c["amount"]))
    return {"currency": ccy, "candidates": candidates, "documents_evaluated": len(headers),
            "rules_evaluated": [{"rule_id": k, "name": v["name"], "enabled": v["enabled"],
                                 "parameters": {p: val for p, val in v.items() if p not in ("name", "enabled")}}
                                for k, v in sorted(cfg.items())],
            "rules_version": rules.version}


def cost_centre_analysis(port: FinanceReadPort, company_code: str, fiscal_year: int, period: int) -> dict:
    """Cost centre totals by account against the prior period (CALC-GL-04)."""
    names = port.cost_centres(company_code)
    acct_names = {a.account: a.name for a in port.gl_accounts(company_code)}

    def collect(fy, p):
        tot: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        docs: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for l in port.line_items(company_code, fy, p):
            if l.cost_centre:
                tot[l.cost_centre][l.gl_account] += l.signed_local
                docs[l.cost_centre][l.doc_no] += l.signed_local
        return tot, docs

    cur, cur_docs = collect(fiscal_year, period)
    prior_ok = has_prior(port, company_code, fiscal_year, period)
    prev = collect(*prior_period(fiscal_year, period))[0] if prior_ok else {}
    rows = []
    for cc in sorted(set(cur) | set(prev)):
        accts = []
        for a in sorted(set(cur.get(cc, {})) | set(prev.get(cc, {}))):
            c, p = cur.get(cc, {}).get(a, ZERO), prev.get(cc, {}).get(a, ZERO) if prior_ok else None
            accts.append({"gl_account": a, "name": acct_names.get(a, ""), "current": c, "prior": p,
                          "change": None if p is None else c - p})
        c_tot = sum(cur.get(cc, {}).values(), ZERO)
        p_tot = sum(prev.get(cc, {}).values(), ZERO) if prior_ok else None
        top = sorted(cur_docs.get(cc, {}).items(), key=lambda kv: -abs(kv[1]))[:3]
        rows.append({"cost_centre": cc, "name": names.get(cc, ""), "current": c_tot, "prior": p_tot,
                     "change": None if p_tot is None else c_tot - p_tot,
                     "change_pct": None if p_tot is None else pct(c_tot - p_tot, p_tot),
                     "accounts": accts,
                     "top_documents": [{"doc_no": d, "amount": amt, "ref": f"{company_code}/{fiscal_year}/{d}"} for d, amt in top]})
    rows.sort(key=lambda r: -abs(r["change"] or ZERO))
    return {"currency": currency_of(port, company_code), "rows": rows, "prior_period_available": prior_ok}

"""Financial calculations checked against hand-prepared expected results (tests/fixture_port.py).

Scenario numbers refer to section 13 of the Finance developer prompt.
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.calc import cash, close, gl, recon
from app.domain import q
from app.rules import RuleSet
from tests.fixture_port import CC, TEST_RULES

KEY = date(2026, 2, 28)


def row(rows, acct):
    return next(r for r in rows if r["gl_account"] == acct)


# S1 normal GL balance, S5 debit/credit sign handling ------------------------------------------------
def test_balances_period_1(fx):
    b = gl.balances(fx, CC, 2026, 1)
    bank = row(b["rows"], "100000")
    assert (bank["opening"], bank["debit"], bank["credit"], bank["closing"]) == (D("10000.00"), D("1000.00"), D("0"), D("11000.00"))
    assert row(b["rows"], "110000")["closing"] == D("0.00")            # invoice 1,000 cleared by payment 1,000
    assert row(b["rows"], "200000")["closing"] == D("-200.00")         # credit balance is negative
    assert row(b["rows"], "400000")["movement"] == D("-1000.00")       # revenue is a credit
    assert b["totals"]["closing_sum"] == 0 and b["totals"]["period_debits_equal_credits"]


def test_balances_period_2(fx):
    b = gl.balances(fx, CC, 2026, 2)
    expected = {"100000": "6100.00", "100900": "-300.00", "110000": "3750.00", "190000": "5000.00", "200000": "-1215.00",
                "220000": "-40.00", "300000": "-10000.00", "400000": "-4750.00", "500000": "75.00", "610000": "1380.00"}
    for acct, closing in expected.items():
        assert row(b["rows"], acct)["closing"] == D(closing), acct
    assert b["totals"]["debit"] == b["totals"]["credit"] == D("10505.00")
    assert row(b["rows"], "200000")["debit"] == D("200.00") and row(b["rows"], "200000")["credit"] == D("1215.00")


# S2 unexpected GL movement -------------------------------------------------------------------------
def test_movements_and_significance(fx, rules):
    m = gl.movements(fx, rules, CC, 2026, 2)
    util = row(m["rows"], "610000")
    assert (util["current"], util["prior"], util["change"], util["change_pct"]) == (D("1180.00"), D("200.00"), D("980.00"), D("490.0"))
    rev = row(m["rows"], "400000")
    assert (rev["change"], rev["change_pct"]) == (D("-2750.00"), D("-275.0"))
    bank = row(m["rows"], "100000")
    assert (bank["basis"], bank["change"], bank["change_pct"]) == ("closing balance", D("-4900.00"), D("-44.5"))
    assert row(m["rows"], "110000")["change_pct"] is None              # prior balance zero: no percentage
    assert sorted(r["gl_account"] for r in m["rows"] if r["significant"]) == ["100000", "110000", "190000", "400000", "610000"]
    assert not row(m["rows"], "500000")["significant"]                 # 75 is below the absolute threshold
    assert not row(m["rows"], "200000")["significant"]                 # -1,015 is below the balance sheet threshold
    assert [d["doc_no"] for d in util["top_documents"]] == ["D6", "D10", "D11"]


def test_first_period_has_no_prior_for_pl(fx, rules):
    m = gl.movements(fx, rules, CC, 2026, 1)
    assert m["prior_period_available"] is False
    assert row(m["rows"], "400000")["change"] is None and not row(m["rows"], "400000")["significant"]


def test_thresholds_come_from_configuration(fx):
    loose = RuleSet({**TEST_RULES, "defaults": {**TEST_RULES["defaults"], "movement": {**TEST_RULES["defaults"]["movement"], "pl_abs": "5000"}}})
    assert not row(gl.movements(fx, loose, CC, 2026, 2)["rows"], "610000")["significant"]


def test_rule_overrides_resolve_by_company_code(rules):
    assert rules.resolve(company_code="T100")["movement"]["pl_abs"] == "500"
    assert rules.resolve(company_code="T200")["movement"]["pl_abs"] == "999"
    with pytest.raises(ValueError):
        rules.resolve(plant="X")


# S3 missing accounting data, S13 incorrect fiscal period, S14 inconsistent source data ---------------
def test_completeness_checks(fx):
    issues = gl.completeness(fx, CC, 2026, 2)
    by_code = {i["code"]: i for i in issues}
    assert sorted(i["code"] for i in issues) == ["DQ-01", "DQ-02", "DQ-03"]
    assert by_code["DQ-01"]["refs"] == ["T100/2026/D13"] and by_code["DQ-01"]["amount"] == D("40.00")
    assert by_code["DQ-02"]["accounts"] == ["220000"] and by_code["DQ-02"]["amount"] == D("40.00")
    assert by_code["DQ-03"]["refs"] == ["T100/2026/D9"]
    assert gl.completeness(fx, CC, 2026, 1) == []


# S12 duplicate accounting reference + unusual posting rules -----------------------------------------
def test_unusual_postings(fx, rules):
    u = gl.unusual_postings(fx, rules, CC, 2026, 2)
    fired = {c["doc_no"]: [f["rule_id"] for f in c["rules_fired"]] for c in u["candidates"]}
    assert fired == {"D8": ["UP-01", "UP-02", "UP-03", "UP-04"], "D9": ["UP-06"], "D10": ["UP-05"], "D11": ["UP-05"], "D12": ["UP-07"]}
    assert u["candidates"][0]["doc_no"] == "D8" and u["candidates"][0]["amount"] == D("5000.00")
    assert "116 days" in next(c for c in u["candidates"] if c["doc_no"] == "D12")["rules_fired"][0]["detail"]
    assert u["documents_evaluated"] == 11


def test_disabled_rule_does_not_fire(fx):
    cfg = {**TEST_RULES, "defaults": {**TEST_RULES["defaults"], "unusual": {**TEST_RULES["defaults"]["unusual"],
           "UP-05": {"enabled": False, "name": "Duplicate reference", "window_days": 30}}}}
    docs = {c["doc_no"] for c in gl.unusual_postings(fx, RuleSet(cfg), CC, 2026, 2)["candidates"]}
    assert "D10" not in docs and "D11" not in docs


# S6 unreconciled item, S7 cleared item ---------------------------------------------------------------
def test_clearing_items(fx, rules):
    c = recon.clearing_items(fx, rules, CC, KEY)
    acct = c["accounts"][0]
    assert (acct["gl_account"], acct["open_count"], acct["net_amount"], acct["aged_count"], acct["oldest_days"]) == ("100900", 1, D("-300.00"), 1, 31)
    assert c["items"][0]["bucket"] == "31-60" and c["items"][0]["ref"] == "T100/2026/D9/002"


def test_subledger_to_gl(fx, rules):
    ar, ap = recon.subledger_vs_gl(fx, rules, CC, 2026, 2)
    assert (ar["subledger_total"], ar["gl_balance"], ar["difference"], ar["status"]) == (D("3750.00"), D("3750.00"), D("0.00"), "reconciled")
    assert (ap["subledger_total"], ap["gl_balance"], ap["difference"], ap["status"]) == (D("1275.00"), D("1215.00"), D("60.00"), "difference")
    assert [o["ref"] for o in ap["items_without_gl_document"]] == ["T100/2026/X99/001"] and ap["unexplained_difference"] == 0


def test_cleared_item_is_excluded_after_clearing_date(fx, rules):
    jan = recon.subledger_vs_gl(fx, rules, CC, 2026, 1)[0]
    assert jan["subledger_total"] == D("0.00")                          # D1 cleared 25 Jan
    assert fx.subledger_items(CC, "AR")[0].is_open_at(date(2026, 1, 24))
    assert not fx.subledger_items(CC, "AR")[0].is_open_at(date(2026, 1, 25))


def test_intercompany_not_compared_without_conversion_method(mock_port):
    cfg = RuleSet.load()
    cfg.config["defaults"]["reconciliation"]["conversion_rate_set"] = None
    pair = recon.intercompany(mock_port, cfg, 2026, 11)[0]
    assert pair["comparable"] is False and pair["difference"] is None


# S8 overdue receivable, S9 overdue payable, S4 multiple currencies -----------------------------------
def test_receivables_ageing(fx, rules):
    ar = cash.open_item_summary(fx, rules, CC, "AR", KEY)
    assert (ar["total_open"], ar["overdue_total"], ar["overdue_count"], ar["overdue_share_pct"]) == (D("3750.00"), D("3000.00"), 1, D("80.0"))
    buckets = {b["bucket"]: b["amount"] for b in ar["buckets"]}
    assert buckets == {"Not due": D("750.00"), "1-30": D("3000.00"), "31-60": D("0"), "61-90": D("0"), "90+": D("0")}
    assert ar["items"][0]["doc_no"] == "D4" and ar["items"][0]["days_overdue"] == 10


def test_payables_ageing(fx, rules):
    ap = cash.open_item_summary(fx, rules, CC, "AP", KEY)
    assert (ap["total_open"], ap["overdue_total"]) == (D("1275.00"), D("60.00"))
    assert ap["items"][0]["doc_no"] == "X99" and ap["items"][0]["days_overdue"] == 8


def test_currencies_are_never_added_together(fx, rules):
    ar = cash.open_item_summary(fx, rules, CC, "AR", KEY)
    assert ar["by_document_currency"] == [{"currency": "EUR", "amount": D("3250.00"), "count": 2},
                                          {"currency": "USD", "amount": D("600.00"), "count": 1}]
    usd = cash.open_item_summary(fx, rules, CC, "AR", KEY, document_currency="USD")
    assert (usd["currency"], usd["total_open"], usd["open_count"], usd["amount_basis"]) == ("USD", D("600.00"), 1, "document currency")


def test_currency_precision():
    assert q("1234.5", "JPY") == D("1235") and q("0.005", "EUR") == D("0.01") and q("1.0005", "KWD") == D("1.001")


# S15 cash flow estimate with incomplete payment history ----------------------------------------------
def test_expected_inflows(fx, rules):
    inf = cash.expected_inflows(fx, rules, CC, KEY)
    assert inf["label"] == "ESTIMATE" and inf["horizon_total"] == D("750.00")
    b = {x["label"]: x for x in inf["buckets"]}
    assert b["08 Mar - 14 Mar"]["amount"] == D("500.00") and b["08 Mar - 14 Mar"]["medium"] == D("500.00")   # C2: 7 Mar + 5 days
    assert b["15 Mar - 21 Mar"]["amount"] == D("250.00") and b["15 Mar - 21 Mar"]["high"] == D("250.00")     # C1: 12 Mar + 5 days
    assert inf["overdue_timing_uncertain"] == {"amount": D("3000.00"), "count": 1}
    d5 = next(i for i in inf["items"] if i["doc_no"] == "D5")
    assert (d5["expected_date"], d5["confidence"], d5["history_items"]) == (date(2026, 3, 12), "medium", 0)
    assert inf["history_coverage"]["without_sufficient_history"] == ["C2"]
    assert inf["history_coverage"]["company_code_avg_days_late"] == D("5.0")


def test_expected_outflows(fx, rules):
    out = cash.expected_outflows(fx, rules, CC, KEY)
    b = {x["label"]: x["amount"] for x in out["buckets"]}
    assert b["08 Mar - 14 Mar"] == D("1020.00")          # D6 due Sat 7 Mar -> Thu 12 Mar (900) + D10 due Thu 12 Mar (120)
    assert b["15 Mar - 21 Mar"] == D("120.00")           # D11 due Thu 19 Mar
    assert out["horizon_total"] == D("1140.00")
    assert out["beyond_horizon"] == {"amount": D("75.00"), "count": 1}      # D12 due Fri 27 Mar -> Thu 2 Apr
    assert out["overdue_awaiting_release"] == {"amount": D("60.00"), "count": 1}
    assert out["by_supplier"][0] == {"partner": "V1", "name": "Name V1", "amount": D("900.00"), "items": 1}


def test_working_capital(fx, rules):
    wc = cash.working_capital(fx, rules, CC, 2026, 2)
    c = wc["current"]
    assert (c["receivables"], c["payables"], c["inventory"], c["net_trade_working_capital"]) == (D("3750.00"), D("1275.00"), D("0"), D("2475.00"))
    assert (c["revenue"], c["cogs"], c["period_days"]) == (D("3750.00"), D("75.00"), 28)
    assert (c["dso"], c["dpo"], c["dio"]) == (D("28.0"), D("476.0"), D("0.0"))
    assert c["avg_days_late_payments"] == D("3.0") and len(wc["trend"]) == 2
    assert wc["trend"][0]["avg_days_late_collections"] == D("5.0")


# S10 period-end close delay, S11 missing close-task information ---------------------------------------
def test_close_status(fx):
    st = close.status(fx, CC, 2026, 2)
    assert st["summary"] == {"total": 5, "completed": 2, "in_progress": 1, "not_started": 2, "overdue": 2, "blocked": 1,
                             "reconciliation_pending": 0, "progress_pct": D("40.0")}
    t = {x["task_key"]: x for x in st["tasks"]}
    assert (t["B"]["days_overdue"], t["C"]["days_overdue"], t["C"]["blocked_by"], t["D"]["overdue"]) == (2, 1, ["B"], False)
    assert t["E"]["completed_late_days"] == 1


def test_recurring_bottleneck(fx, rules):
    b = close.bottlenecks(fx, rules, CC, 2026, 2)["bottlenecks"]
    assert [(x["task_key"], x["late_in_periods"]) for x in b] == [("B", 2)]


def test_missing_close_data_is_reported_not_assumed(fx):
    st = close.status(fx, "T200", 2026, 2)
    assert st["data_available"] is False and st["summary"] is None and "No close-task data" in st["message"]

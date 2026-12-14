"""Hand-built data set for calculation tests.

Every expected value asserted in test_calculations.py was worked out by hand
from the documents listed here (see the comments), independently of the
calculation code. Amounts are small on purpose so they can be checked on paper.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal as D

from app.domain import CloseTask, CompanyCode, DocHeader, GLAccount, LineItem, OpenItem, PeriodTotal
from app.sap.base import FinanceReadPort

CC = "T100"
ACCOUNTS = [
    GLAccount("100000", "Bank", "BS", "cash"),
    GLAccount("100900", "Bank clearing", "BS", "clearing", open_item_managed=True),
    GLAccount("110000", "Receivables", "BS", "receivables", reconciliation_for="AR"),
    GLAccount("121000", "Inventory", "BS", "inventory"),
    GLAccount("190000", "Suspense", "BS", "clearing"),
    GLAccount("200000", "Payables", "BS", "payables", reconciliation_for="AP"),
    GLAccount("220000", "Accruals", "BS", "accruals"),
    GLAccount("300000", "Equity", "BS", "equity"),
    GLAccount("400000", "Revenue", "PL", "revenue"),
    GLAccount("500000", "COGS", "PL", "cogs"),
    GLAccount("610000", "Utilities", "PL", "opex"),
]

# doc, type, posting date, period, document date, reference, user, source, doc currency, lines
# line = (account, signed local amount, signed doc amount or None, extras)
DOCS = [
    # ---- period 1 (January)
    ("D1", "DR", date(2026, 1, 5), 1, None, "R1", "BATCH", "interface", "EUR",
     [("110000", "1000.00", None, {"customer": "C1"}), ("400000", "-1000.00", None, {})]),
    ("D2", "KR", date(2026, 1, 10), 1, None, "V-1", "BATCH", "interface", "EUR",
     [("610000", "200.00", None, {"cost_centre": "K1"}), ("200000", "-200.00", None, {"vendor": "V1"})]),
    ("D3", "DZ", date(2026, 1, 25), 1, None, "R1", "BATCH", "interface", "EUR",
     [("100000", "1000.00", None, {}), ("110000", "-1000.00", None, {"customer": "C1"})]),
    # ---- period 2 (February)
    ("D4", "DR", date(2026, 2, 3), 2, None, "R4", "BATCH", "interface", "EUR",
     [("110000", "3000.00", None, {"customer": "C1"}), ("400000", "-3000.00", None, {})]),
    ("D5", "DR", date(2026, 2, 20), 2, None, "R5", "BATCH", "interface", "USD",
     [("110000", "500.00", "600.00", {"customer": "C2"}), ("400000", "-500.00", "-600.00", {})]),
    ("D6", "KR", date(2026, 2, 5), 2, None, "V-6", "BATCH", "interface", "EUR",
     [("610000", "900.00", None, {"cost_centre": "K1"}), ("200000", "-900.00", None, {"vendor": "V1"})]),
    ("D7", "KZ", date(2026, 2, 12), 2, None, "V-1", "PAYRUN", "interface", "EUR",
     [("200000", "200.00", None, {"vendor": "V1"}), ("100000", "-200.00", None, {})]),
    ("D8", "SA", date(2026, 2, 14), 2, None, "MAN-1", "U9", "manual", "EUR",          # Saturday, round, suspense, large
     [("190000", "5000.00", None, {}), ("100000", "-5000.00", None, {})]),
    ("D9", "ZR", date(2026, 1, 28), 2, None, "BS-1", "BATCH", "interface", "EUR",     # posting date outside period 2
     [("100000", "300.00", None, {}), ("100900", "-300.00", None, {})]),
    ("D10", "KR", date(2026, 2, 10), 2, None, "DUP-1", "BATCH", "interface", "EUR",
     [("610000", "120.00", None, {"cost_centre": "K2"}), ("200000", "-120.00", None, {"vendor": "V2"})]),
    ("D11", "KR", date(2026, 2, 17), 2, None, "DUP-1", "BATCH", "interface", "EUR",   # duplicate of D10
     [("610000", "120.00", None, {"cost_centre": "K2"}), ("200000", "-120.00", None, {"vendor": "V2"})]),
    ("D12", "KR", date(2026, 2, 25), 2, date(2025, 11, 1), "V-12", "BATCH", "interface", "EUR",   # 116 days after document date
     [("500000", "75.00", None, {}), ("200000", "-75.00", None, {"vendor": "V1"})]),
    ("D13", "SA", date(2026, 2, 26), 2, None, "ACR", "U3", "manual", "EUR",           # line 2 missing from the line extract
     [("610000", "40.00", None, {"cost_centre": "K1"}), ("220000", "-40.00", None, {})]),
    ("D15", "DR", date(2026, 2, 25), 2, None, "R15", "BATCH", "interface", "EUR",
     [("110000", "250.00", None, {"customer": "C1"}), ("400000", "-250.00", None, {})]),
]
MISSING_FROM_EXTRACT = {("D13", 2)}
OPENING = {"100000": D("10000.00"), "300000": D("-10000.00")}

ITEMS = [
    # kind, doc, partner, posting, due, terms, local, doc amount, doc ccy, clearing date, clearing doc
    ("AR", "D1", "C1", date(2026, 1, 5), date(2026, 1, 20), 15, "1000.00", "1000.00", "EUR", date(2026, 1, 25), "D3"),   # paid 5 days late
    ("AR", "D4", "C1", date(2026, 2, 3), date(2026, 2, 18), 15, "3000.00", "3000.00", "EUR", None, None),               # 10 days overdue at 28 Feb
    ("AR", "D5", "C2", date(2026, 2, 20), date(2026, 3, 7), 15, "500.00", "600.00", "USD", None, None),                 # no history for C2
    ("AR", "D15", "C1", date(2026, 2, 25), date(2026, 3, 12), 15, "250.00", "250.00", "EUR", None, None),
    ("AP", "D2", "V1", date(2026, 1, 10), date(2026, 2, 9), 30, "200.00", "200.00", "EUR", date(2026, 2, 12), "D7"),     # paid 3 days after due
    ("AP", "D6", "V1", date(2026, 2, 5), date(2026, 3, 7), 30, "900.00", "900.00", "EUR", None, None),
    ("AP", "D10", "V2", date(2026, 2, 10), date(2026, 3, 12), 30, "120.00", "120.00", "EUR", None, None),
    ("AP", "D11", "V2", date(2026, 2, 17), date(2026, 3, 19), 30, "120.00", "120.00", "EUR", None, None),
    ("AP", "D12", "V1", date(2026, 2, 25), date(2026, 3, 27), 30, "75.00", "75.00", "EUR", None, None),
    ("AP", "X99", "V3", date(2026, 2, 6), date(2026, 2, 20), 14, "60.00", "60.00", "EUR", None, None),                  # no GL document; 8 days overdue
]

TASKS = {
    1: [("A", date(2026, 2, 2), "completed", date(2026, 2, 2), [], False),
        ("B", date(2026, 2, 3), "completed", date(2026, 2, 4), ["A"], False),       # 1 day late
        ("E", date(2026, 2, 3), "completed", date(2026, 2, 3), [], True)],
    2: [("A", date(2026, 3, 2), "completed", date(2026, 3, 2), [], False),
        ("B", date(2026, 3, 3), "in_progress", None, ["A"], False),                 # overdue 2 days at 5 Mar
        ("C", date(2026, 3, 4), "not_started", None, ["B"], False),                 # overdue 1 day, blocked by B
        ("D", date(2026, 3, 6), "not_started", None, [], False),                    # not yet due
        ("E", date(2026, 3, 3), "completed", date(2026, 3, 4), [], True)],          # completed 1 day late
}


class FixturePort(FinanceReadPort):
    source_system = "FIXTURE"
    synthetic = True

    def __init__(self):
        self.headers, self.lines = {}, []
        for doc, typ, pdate, period, ddate, ref, user, source, ccy, lines in DOCS:
            self.headers[doc] = DocHeader(CC, 2026, doc, typ, pdate, ddate or pdate, period, ref, f"text {doc}", user, source, ccy)
            for n, (acct, loc, docamt, extra) in enumerate(lines, start=1):
                loc, docamt = D(loc), D(docamt or loc)
                self.lines.append(LineItem(CC, 2026, period, doc, n, acct, "S" if loc >= 0 else "H", abs(loc), "EUR",
                                           abs(docamt), ccy, pdate, **extra))
        self.items = [OpenItem(k, CC, 2026, doc, 1, partner, f"Name {partner}", post, post, due, terms, D(loc), "EUR", D(da), dc, ref,
                               cdate, cdoc)
                      for k, doc, partner, post, due, terms, loc, da, dc, cdate, cdoc in ITEMS for ref in [""]]

    def company_codes(self):
        return [CompanyCode(CC, "Fixture company", "EUR", "DE"), CompanyCode("T200", "Fixture JPY company", "JPY", "JP")]

    def gl_accounts(self, company_code):
        return ACCOUNTS

    def available_periods(self, company_code):
        return [(2026, 1), (2026, 2)]

    def first_loaded_period(self, company_code):
        return (2026, 1)

    def period_totals(self, company_code, fiscal_year):
        if company_code != CC:
            return []
        agg = defaultdict(lambda: [D(0), D(0)])
        for a, bal in OPENING.items():
            agg[(a, 0)][0 if bal >= 0 else 1] += abs(bal)
        for l in self.lines:
            agg[(l.gl_account, l.period)][0 if l.dc == "S" else 1] += l.amount_local
        return [PeriodTotal(CC, 2026, a, p, d, c) for (a, p), (d, c) in agg.items()]

    def _vis(self, l):
        return (l.doc_no, l.line_no) not in MISSING_FROM_EXTRACT

    def line_items(self, company_code, fiscal_year, period):
        return [l for l in self.lines if company_code == CC and l.period == period and self._vis(l)]

    def open_item_account_lines(self, company_code, gl_account):
        return [l for l in self.lines if company_code == CC and l.gl_account == gl_account and self._vis(l)]

    def doc_headers(self, company_code, fiscal_year, period=None):
        return [h for h in self.headers.values() if company_code == CC and (period is None or h.period == period)]

    def document(self, company_code, fiscal_year, doc_no):
        return self.headers.get(doc_no), [l for l in self.lines if l.doc_no == doc_no and self._vis(l)]

    def subledger_items(self, company_code, kind):
        return [i for i in self.items if company_code == CC and i.kind == kind]

    def close_tasks(self, company_code, fiscal_year, period):
        if company_code != CC:
            return None
        return [CloseTask(CC, 2026, period, k, f"Task {k}", "Phase", "Role", due, st, done, deps, rec)
                for k, due, st, done, deps, rec in TASKS[period]]

    def exchange_rate(self, rate_set, from_currency, to_currency, on):
        return None

    def cost_centres(self, company_code):
        return {"K1": "Plant", "K2": "Office"}

    def today(self):
        return date(2026, 3, 5)


TEST_RULES = {
    "version": "test-1",
    "defaults": {
        "movement": {"pl_abs": "500", "pl_pct": "50", "bs_abs": "2000", "bs_pct": "20", "exclude_groups": ["equity"]},
        "unusual": {
            "UP-01": {"enabled": True, "name": "Large manual posting", "manual_amount_threshold": "5000"},
            "UP-02": {"enabled": True, "name": "Non-working day", "non_working_weekdays": [5, 6], "manual_only": True},
            "UP-03": {"enabled": True, "name": "Round amount", "round_unit": "1000", "min_amount": "1000", "manual_only": True},
            "UP-04": {"enabled": True, "name": "Sensitive account", "sensitive_accounts": ["190000"]},
            "UP-05": {"enabled": True, "name": "Duplicate reference", "window_days": 30},
            "UP-06": {"enabled": True, "name": "Period mismatch"},
            "UP-07": {"enabled": True, "name": "Backdated", "max_days_between_document_and_posting": 60}},
        "ageing": {"open_item_buckets": [30, 60, 90], "recon_buckets": [30, 60, 90], "recon_aged_days": 30},
        "reconciliation": {"subledger_tolerance": "0.00", "intercompany_tolerance": "1.00", "conversion_rate_set": None},
        "close": {"non_working_weekdays": [5, 6], "bottleneck_lookback_periods": 3, "bottleneck_min_late": 2},
        "cash": {"horizon_days": 30, "bucket_days": 7, "min_history_items": 1, "payment_run_weekday": 3,
                 "payment_run_policy": "first_run_on_or_after_due_date"},
        "working_capital": {"revenue_groups": ["revenue"], "cogs_groups": ["cogs"], "inventory_groups": ["inventory"]}},
    "overrides": [{"match": {"company_code": "T200"}, "set": {"movement": {"pl_abs": "999"}}}],
    "intercompany_pairs": [],
}

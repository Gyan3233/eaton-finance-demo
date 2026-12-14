"""Mock SAP adapter backed by a reproducible SYNTHETIC data set.

Everything produced here is invented: company codes, accounts, partners,
documents, amounts, users and close tasks. Nothing is derived from Eaton.
The generator plants a known set of exceptions so every agent has something
to find; they are listed in PLANTED_SCENARIOS.
"""
from __future__ import annotations

import random
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from ..domain import (CloseTask, CompanyCode, DocHeader, GLAccount, LineItem, OpenItem, Partner,
                      PeriodTotal, add_working_days, period_bounds, q)
from .base import FinanceReadPort

SEED = 20261208
FISCAL_YEAR = 2026
FIRST_PERIOD, LAST_PERIOD = 7, 11
EXPOSED_PERIODS = [9, 10, 11]
DATA_END = date(2026, 11, 30)
TODAY = date(2026, 12, 4)
RATE_SET = "SYN-M"

COMPANY_CODES = [
    CompanyCode("SY10", "Synthetic Electrical Americas", "USD", "US"),
    CompanyCode("SY20", "Synthetic Industrial Europe", "EUR", "DE"),
    CompanyCode("SY30", "Synthetic Mobility India", "INR", "IN"),
]
SCALE = {"SY10": Decimal("1"), "SY20": Decimal("0.9"), "SY30": Decimal("80")}
USD_PER = {"USD": Decimal("1"), "EUR": Decimal("1.08"), "GBP": Decimal("1.27"), "INR": Decimal("0.012")}

CHART = [
    GLAccount("100000", "Bank - main account", "BS", "cash"),
    GLAccount("100900", "Bank clearing - incoming payments", "BS", "clearing", open_item_managed=True),
    GLAccount("110000", "Trade receivables (reconciliation)", "BS", "receivables", reconciliation_for="AR"),
    GLAccount("120000", "Raw materials inventory", "BS", "inventory"),
    GLAccount("121000", "Finished goods inventory", "BS", "inventory"),
    GLAccount("130000", "Intercompany receivables", "BS", "intercompany"),
    GLAccount("190000", "Suspense and unallocated items", "BS", "clearing"),
    GLAccount("200000", "Trade payables (reconciliation)", "BS", "payables", reconciliation_for="AP"),
    GLAccount("210000", "GR/IR clearing", "BS", "clearing", open_item_managed=True),
    GLAccount("220000", "Accrued liabilities", "BS", "accruals"),
    GLAccount("230000", "Intercompany payables", "BS", "intercompany"),
    GLAccount("300000", "Equity and retained earnings", "BS", "equity"),
    GLAccount("400000", "Revenue - products", "PL", "revenue"),
    GLAccount("410000", "Revenue - intercompany services", "PL", "revenue"),
    GLAccount("500000", "Cost of goods sold", "PL", "cogs"),
    GLAccount("510000", "Purchase price variance", "PL", "cogs"),
    GLAccount("520000", "Freight and logistics", "PL", "opex"),
    GLAccount("600000", "Salaries and wages", "PL", "opex"),
    GLAccount("610000", "Utilities and energy", "PL", "opex"),
    GLAccount("630000", "Repairs and maintenance", "PL", "opex"),
    GLAccount("640000", "Intercompany service charges", "PL", "opex"),
]

CLOSE_TEMPLATE = [
    # key, name, phase, owner role, due working day, depends on, reconciliation?, milestone
    ("AP01", "Close AP subledger for the period", "Subledger close", "AP Accountant", 1, [], False, "Subledgers closed"),
    ("AR01", "Close AR subledger for the period", "Subledger close", "AR Accountant", 1, [], False, "Subledgers closed"),
    ("MM01", "Close materials period and review GR/IR", "Subledger close", "Cost Accountant", 1, [], False, "Subledgers closed"),
    ("GL01", "Post accruals and deferrals", "GL close", "GL Accountant", 2, ["AP01"], False, None),
    ("GL02", "Run foreign currency revaluation", "GL close", "GL Accountant", 2, ["AP01", "AR01"], False, None),
    ("GL03", "Post payroll and benefit accruals", "GL close", "GL Accountant", 2, [], False, None),
    ("CO01", "Run cost allocations and assessments", "GL close", "Cost Accountant", 3, ["GL01"], False, None),
    ("IC01", "Reconcile intercompany balances", "Reconciliation", "Intercompany Accountant", 3, ["GL02"], True, None),
    ("RC01", "Reconcile bank and bank clearing accounts", "Reconciliation", "Treasury Accountant", 3, [], True, None),
    ("RC02", "Reconcile AR subledger to GL", "Reconciliation", "AR Accountant", 3, ["AR01"], True, None),
    ("RC03", "Reconcile AP subledger to GL", "Reconciliation", "AP Accountant", 3, ["AP01"], True, None),
    ("RC04", "Clear GR/IR and review aged items", "Reconciliation", "Cost Accountant", 4, ["MM01"], True, None),
    ("RV01", "Review trial balance and significant movements", "Review", "Financial Controller", 4, ["CO01", "GL02"], False, "Trial balance reviewed"),
    ("RV02", "Review suspense and clearing accounts", "Review", "GL Accountant", 4, [], True, None),
    ("RP01", "Prepare management reporting pack", "Reporting", "FP&A Analyst", 5, ["RV01"], False, None),
    ("RP02", "Controller sign-off", "Reporting", "Financial Controller", 6, ["RP01", "IC01", "RC01", "RC02", "RC03"], False, "Controller sign-off"),
    ("PD01", "Close the posting period", "Reporting", "GL Accountant", 6, ["RP02"], False, "Period locked"),
]

PLANTED_SCENARIOS = [
    "SY10 P11: manual round-amount posting to the suspense account on a Saturday",
    "SY10 P11: two supplier invoices with the same supplier, reference and amount",
    "SY10: bank receipts not yet applied to customers (aged bank clearing items)",
    "SY10 P11: a customer with no payment history",
    "SY10: foreign currency revaluation late in consecutive closes",
    "SY20 P11: document whose posting date lies outside its fiscal period",
    "SY20 P11: supplier invoice posted more than 60 days after its document date",
    "SY20 P11: utilities expense well above the prior period",
    "SY20 P11: intercompany payable missing against SY10's receivable",
    "SY30 P11: supplier open item with no matching GL document in the extract",
    "SY30 P11: line-item extract missing one line of a document (totals disagree)",
    "SY30 P11: no close-task data available",
    "All: goods receipts without invoice receipt (aged GR/IR items)",
]


def _weekdays(year: int, month: int) -> list[date]:
    start, end = period_bounds(year, month)
    return [start + timedelta(days=i) for i in range((end - start).days + 1)
            if (start + timedelta(days=i)).weekday() < 5]


def _next_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _on_or_after_weekday(d: date, weekday: int) -> date:
    return d + timedelta(days=(weekday - d.weekday()) % 7)


class SyntheticDataset:
    def __init__(self, seed: int = SEED):
        self.rnd = random.Random(seed)
        self.headers: dict[tuple[str, int, str], DocHeader] = {}
        self.lines: list[LineItem] = []
        self.items: list[OpenItem] = []
        self.partners: dict[str, list[Partner]] = defaultdict(list)
        self.behaviour: dict[str, dict] = {}
        self.opening: dict[tuple[str, str], Decimal] = {}
        self.extract_missing: set[tuple[str, int, str, int]] = set()
        self.close: dict[tuple[str, int, int], list[CloseTask]] = {}
        self._counters: dict[tuple[str, str], int] = defaultdict(int)
        self._revenue: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
        self.cost_centres = {
            cc.code: {f"{cc.code[2:]}10": "Production", f"{cc.code[2:]}20": "Plant maintenance",
                      f"{cc.code[2:]}30": "Logistics", f"{cc.code[2:]}40": "Finance and administration"}
            for cc in COMPANY_CODES}
        for cc in COMPANY_CODES:
            self._build_company(cc)
        self._intercompany()
        self._plant_exceptions()
        self._close_tasks()
        self.lines.sort(key=lambda l: (l.company_code, l.fiscal_year, l.doc_no, l.line_no))

    # ------------------------------------------------------------------ helpers
    def rate(self, frm: str, to: str) -> Decimal:
        return (USD_PER[frm] / USD_PER[to]).quantize(Decimal("0.000001"))

    def _docno(self, cc: str, doc_type: str) -> str:
        prefix = {"SA": "10", "DZ": "14", "KZ": "15", "DR": "18", "KR": "19",
                  "WA": "49", "WE": "50", "RE": "51", "ZR": "11"}[doc_type]
        self._counters[(cc, doc_type)] += 1
        return f"{prefix}{self._counters[(cc, doc_type)]:08d}"

    def post(self, cc: CompanyCode, doc_type: str, pdate: date, entries: list[dict], *, reference="",
             text="", user="SYN_BATCH", source="interface", doc_currency=None, document_date=None,
             period=None, check_balanced=True) -> str:
        """entries: account + signed amount in document currency (debit positive)."""
        doc_currency = doc_currency or cc.currency
        rate = self.rate(doc_currency, cc.currency)
        doc_no = self._docno(cc.code, doc_type)
        fy = pdate.year
        period = period or pdate.month
        self.headers[(cc.code, fy, doc_no)] = DocHeader(cc.code, fy, doc_no, doc_type, pdate,
                                                         document_date or pdate, period, reference,
                                                         text, user, source, doc_currency)
        total = Decimal(0)
        for i, e in enumerate(entries, start=1):
            amt_doc = q(e["amount"], doc_currency)
            amt_loc = q(amt_doc * rate, cc.currency)
            total += amt_loc
            extra = {k: v for k, v in e.items() if k not in ("account", "amount")}
            self.lines.append(LineItem(cc.code, fy, period, doc_no, i, e["account"], "S" if amt_doc >= 0 else "H",
                                       abs(amt_loc), cc.currency, abs(amt_doc), doc_currency, pdate,
                                       text=extra.pop("text", text), **extra))
        if check_balanced and total != 0:
            # currency rounding difference: adjust the last line that is not on a reconciliation account
            mine = self.lines[-len(entries):]
            tgt = next((l for l in reversed(mine) if l.gl_account not in ("110000", "200000")), mine[-1])
            signed = tgt.signed_local - total
            tgt.dc, tgt.amount_local = ("S" if signed >= 0 else "H"), abs(signed)
        return doc_no

    def _line(self, cc: str, doc_no: str, account: str) -> LineItem:
        return next(l for l in reversed(self.lines) if l.company_code == cc and l.doc_no == doc_no and l.gl_account == account)

    def _local(self, cc: CompanyCode, base_usd: float) -> Decimal:
        return q(Decimal(str(round(base_usd, 2))) * SCALE[cc.code], cc.currency)

    # ------------------------------------------------------------------ main flows
    def _build_company(self, cc: CompanyCode) -> None:
        rnd = self.rnd
        n = cc.code[2:]
        late_profile = [(-2, 0.02), (0, 0.02), (3, 0.03), (5, 0.03), (8, 0.04), (12, 0.05), (20, 0.08), (35, 0.30)]
        terms = [30, 30, 45, 30, 60, 30, 45, 30]
        cust_ccy = {"SY20": {2: "USD", 5: "GBP"}, "SY10": {4: "EUR"}}.get(cc.code, {})
        vend_ccy = {"SY10": {3: "EUR"}, "SY30": {2: "USD"}}.get(cc.code, {})
        customers, vendors = [], []
        for i in range(8):
            cid, vid = f"C{n}{i + 1:03d}", f"V{n}{i + 1:03d}"
            customers.append(Partner(cid, f"SYN Customer {n}-{i + 1:02d}", "customer", cc.code, terms[i]))
            vendors.append(Partner(vid, f"SYN Supplier {n}-{i + 1:02d}", "vendor", cc.code, [30, 45, 30, 60, 30, 45, 30, 30][i]))
            self.behaviour[cid] = {"late": late_profile[i][0], "p_unpaid": late_profile[i][1], "ccy": cust_ccy.get(i, cc.currency)}
            self.behaviour[vid] = {"delay": 7 if i in (5, 6) else 0, "ccy": vend_ccy.get(i, cc.currency)}
        new_cust = Partner(f"C{n}009", f"SYN Customer {n}-09", "customer", cc.code, 30)
        self.behaviour[new_cust.partner_id] = {"late": 4, "p_unpaid": 0.0, "ccy": cc.currency}
        self.partners[cc.code] = customers + [new_cust] + vendors

        for acct, base in (("100000", 2_500_000), ("120000", 1_200_000), ("121000", 900_000)):
            self.opening[(cc.code, acct)] = self._local(cc, base)
        self.opening[(cc.code, "300000")] = -sum(v for (c, _), v in self.opening.items() if c == cc.code)

        ccs = list(self.cost_centres[cc.code])
        pcs = [f"PC{n}01", f"PC{n}02"]
        unapplied_forced = 0
        for month in range(FIRST_PERIOD, LAST_PERIOD + 1):
            days = _weekdays(FISCAL_YEAR, month)
            # ---- customer invoices and collections
            pool = customers + ([new_cust] * 2 if (month == LAST_PERIOD and cc.code == "SY10") else [])
            for _ in range(22):
                cust = rnd.choice(pool)
                beh = self.behaviour[cust.partner_id]
                d = rnd.choice(days)
                ccy = beh["ccy"]
                amt = q(self._local(cc, rnd.uniform(8_000, 120_000)) * self.rate(cc.currency, ccy), ccy)
                ref = f"SI-{n}{month:02d}{rnd.randint(1000, 9999)}"
                doc = self.post(cc, "DR", d, [
                    {"account": "110000", "amount": amt, "customer": cust.partner_id},
                    {"account": "400000", "amount": -amt, "profit_centre": rnd.choice(pcs)}],
                    reference=ref, text=f"Customer invoice {cust.name}", doc_currency=ccy)
                ar_line = self._line(cc.code, doc, "110000")
                self._revenue[(cc.code, month)] += ar_line.amount_local
                item = OpenItem("AR", cc.code, FISCAL_YEAR, doc, 1, cust.partner_id, cust.name, d, d,
                                d + timedelta(days=cust.payment_terms_days), cust.payment_terms_days,
                                ar_line.amount_local, cc.currency, amt, ccy, ref)
                self.items.append(item)
                pay = _next_weekday(item.due_date + timedelta(days=round(rnd.gauss(beh["late"], 3))))
                if pay > DATA_END or rnd.random() < beh["p_unpaid"]:
                    continue
                bank = self.post(cc, "ZR", pay, [
                    {"account": "100000", "amount": amt},
                    {"account": "100900", "amount": -amt, "text": f"Receipt ref {ref}"}],
                    reference=f"BS-{pay:%y%m%d}", text="Bank statement - incoming payment", doc_currency=ccy)
                force = cc.code == "SY10" and month in (9, 10) and unapplied_forced < 3 and rnd.random() < 0.2
                applied_on = _next_weekday(pay + timedelta(days=rnd.choice([0, 0, 1, 2])))
                if force or rnd.random() < 0.03 or applied_on > DATA_END:
                    unapplied_forced += force
                    continue          # cash received but not applied: stays open on 100900 and on the customer
                app = self.post(cc, "DZ", applied_on, [
                    {"account": "100900", "amount": amt, "text": f"Applied to {doc}"},
                    {"account": "110000", "amount": -amt, "customer": cust.partner_id}],
                    reference=ref, text=f"Incoming payment {cust.name}", doc_currency=ccy)
                item.clearing_date, item.clearing_doc = applied_on, app
                for l in (ar_line, self._line(cc.code, bank, "100900"), self._line(cc.code, app, "100900"),
                          self._line(cc.code, app, "110000")):
                    l.clearing_date, l.clearing_doc = applied_on, app
            # ---- purchase-order based supplier invoices
            for _ in range(16):
                vend = rnd.choice(vendors)
                ccy = self.behaviour[vend.partner_id]["ccy"]
                d = rnd.choice(days)
                gr_amt = q(self._local(cc, rnd.uniform(5_000, 90_000)) * self.rate(cc.currency, ccy), ccy)
                po = f"45{n}{rnd.randint(100000, 999999)}"
                gr = self.post(cc, "WE", d, [
                    {"account": "120000", "amount": gr_amt},
                    {"account": "210000", "amount": -gr_amt, "vendor": vend.partner_id, "text": f"GR for PO {po}"}],
                    reference=po, text=f"Goods receipt PO {po}", doc_currency=ccy)
                ir_date = _next_weekday(d + timedelta(days=rnd.randint(2, 12)))
                if rnd.random() < 0.06 or ir_date > DATA_END:
                    continue          # goods received, invoice not yet received
                ir_amt = q(gr_amt * Decimal(str(round(rnd.uniform(0.97, 1.03), 4))), ccy) if rnd.random() < 0.1 else gr_amt
                ref = f"VI-{rnd.randint(10000, 99999)}"
                entries = [{"account": "210000", "amount": gr_amt, "vendor": vend.partner_id, "text": f"IR for PO {po}"},
                           {"account": "200000", "amount": -ir_amt, "vendor": vend.partner_id}]
                if ir_amt != gr_amt:
                    entries.insert(1, {"account": "510000", "amount": ir_amt - gr_amt, "cost_centre": ccs[0]})
                ir = self.post(cc, "RE", ir_date, entries, reference=ref, text=f"Supplier invoice {vend.name}", doc_currency=ccy)
                for l in (self._line(cc.code, gr, "210000"), self._line(cc.code, ir, "210000")):
                    l.clearing_date, l.clearing_doc = ir_date, ir
                self._ap_item_and_payment(cc, vend, ir, ir_date, ir_amt, ccy, ref)
            # ---- non-PO expense invoices
            for _ in range(7):
                vend = rnd.choice(vendors)
                acct, centre = rnd.choice([("520000", ccs[2]), ("610000", ccs[0]), ("630000", ccs[1])])
                d = rnd.choice(days)
                amt = self._local(cc, rnd.uniform(4_000, 22_000))
                ref = f"VI-{rnd.randint(10000, 99999)}"
                doc = self.post(cc, "KR", d, [
                    {"account": acct, "amount": amt, "cost_centre": centre},
                    {"account": "200000", "amount": -amt, "vendor": vend.partner_id}],
                    reference=ref, text=f"Expense invoice {vend.name}")
                self._ap_item_and_payment(cc, vend, doc, d, amt, cc.currency, ref)
            # ---- inventory movements, payroll, accruals
            fridays = [d for d in days if d.weekday() == 4]
            cogs_week = q(self._revenue[(cc.code, month)] * Decimal("0.6") / len(fridays), cc.currency)
            for f in fridays:
                self.post(cc, "WA", f, [{"account": "500000", "amount": cogs_week, "profit_centre": pcs[0]},
                                        {"account": "121000", "amount": -cogs_week}], text="Goods issue for deliveries")
                prod = q(cogs_week * Decimal(str(round(rnd.uniform(0.95, 1.05), 3))), cc.currency)
                self.post(cc, "WA", f, [{"account": "121000", "amount": prod},
                                        {"account": "120000", "amount": -prod}], text="Production receipt")
            for pay_day in (_next_weekday(date(FISCAL_YEAR, month, 15)), days[-1]):
                parts = [self._local(cc, x) for x in (62_000, 21_000, 27_000)]
                self.post(cc, "SA", pay_day, [
                    {"account": "600000", "amount": parts[0], "cost_centre": ccs[0]},
                    {"account": "600000", "amount": parts[1], "cost_centre": ccs[2]},
                    {"account": "600000", "amount": parts[2], "cost_centre": ccs[3]},
                    {"account": "100000", "amount": -sum(parts)}], text="Payroll run", user="SYN_PAYROLL")
            acc = self._local(cc, rnd.uniform(12_000, 20_000))
            self.post(cc, "SA", days[-1], [{"account": "630000", "amount": acc, "cost_centre": ccs[1]},
                                           {"account": "220000", "amount": -acc}],
                      text="Month-end accrual - maintenance contracts", user="SYN_GLACC01", source="manual",
                      reference=f"ACR-{month:02d}")

    def _ap_item_and_payment(self, cc, vend, doc, d, amt, ccy, ref) -> None:
        ap_line = self._line(cc.code, doc, "200000")
        item = OpenItem("AP", cc.code, FISCAL_YEAR, doc, ap_line.line_no, vend.partner_id, vend.name, d, d,
                        d + timedelta(days=vend.payment_terms_days), vend.payment_terms_days,
                        ap_line.amount_local, cc.currency, amt, ccy, ref)
        self.items.append(item)
        pay = _on_or_after_weekday(item.due_date, 3) + timedelta(days=self.behaviour[vend.partner_id]["delay"])
        if pay > DATA_END:
            return
        kz = self.post(cc, "KZ", pay, [{"account": "200000", "amount": amt, "vendor": vend.partner_id},
                                       {"account": "100000", "amount": -amt}],
                       reference=ref, text=f"Outgoing payment {vend.name}", doc_currency=ccy, user="SYN_PAYRUN")
        item.clearing_date, item.clearing_doc = pay, kz
        for l in (ap_line, self._line(cc.code, kz, "200000")):
            l.clearing_date, l.clearing_doc = pay, kz

    def _intercompany(self) -> None:
        sy10, sy20 = COMPANY_CODES[0], COMPANY_CODES[1]
        for month in range(FIRST_PERIOD, LAST_PERIOD + 1):
            for k, day in enumerate((10, 22)):
                d = _next_weekday(date(FISCAL_YEAR, month, day))
                amt = q(Decimal(str(round(self.rnd.uniform(40_000, 70_000), 2))), "USD")
                ref = f"IC-{month:02d}{k + 1}"
                self.post(sy10, "SA", d, [{"account": "130000", "amount": amt, "trading_partner": "SY20"},
                                          {"account": "410000", "amount": -amt, "trading_partner": "SY20"}],
                          reference=ref, text="Intercompany service charge to SY20", user="SYN_ICBATCH")
                if month == LAST_PERIOD and k == 1:
                    continue      # planted: SY20 has not booked the second November charge
                self.post(sy20, "SA", d, [{"account": "640000", "amount": amt, "cost_centre": "2040", "trading_partner": "SY10"},
                                          {"account": "230000", "amount": -amt, "trading_partner": "SY10"}],
                          reference=ref, text="Intercompany service charge from SY10", doc_currency="USD", user="SYN_ICBATCH")

    def _plant_exceptions(self) -> None:
        sy10, sy20, sy30 = COMPANY_CODES
        # SY10: manual, round, weekend, suspense account
        self.post(sy10, "SA", date(2026, 11, 28), [
            {"account": "190000", "amount": Decimal("250000.00")},
            {"account": "630000", "amount": Decimal("-250000.00"), "cost_centre": "1020"}],
            reference="RECLASS-NOV", text="Reclass - to be analysed", user="SYN_USER07", source="manual")
        # SY10: duplicate supplier invoice reference
        vend = next(p for p in self.partners["SY10"] if p.partner_id == "V10003")
        for d in (date(2026, 11, 12), date(2026, 11, 19)):
            doc = self.post(sy10, "KR", d, [{"account": "520000", "amount": Decimal("48360.00"), "cost_centre": "1030"},
                                            {"account": "200000", "amount": Decimal("-48360.00"), "vendor": vend.partner_id}],
                            reference="INV-77821", text=f"Expense invoice {vend.name}")
            self._ap_item_and_payment(sy10, vend, doc, d, Decimal("48360.00"), "USD", "INV-77821")
        # SY20: posting date outside the fiscal period on the document
        self.post(sy20, "SA", date(2026, 10, 30), [
            {"account": "610000", "amount": Decimal("100000.00"), "cost_centre": "2010"},
            {"account": "220000", "amount": Decimal("-100000.00")}],
            reference="ACR-ENERGY", text="Energy accrual", user="SYN_GLACC02", source="manual", period=11)
        # SY20: backdated supplier invoice, and the utilities spike
        vend = next(p for p in self.partners["SY20"] if p.partner_id == "V20002")
        doc = self.post(sy20, "KR", date(2026, 11, 20), [
            {"account": "610000", "amount": Decimal("86450.75"), "cost_centre": "2010"},
            {"account": "200000", "amount": Decimal("-86450.75"), "vendor": vend.partner_id}],
            reference="VI-ENERGY-Q3", text=f"Energy true-up invoice {vend.name}", document_date=date(2026, 8, 12))
        self._ap_item_and_payment(sy20, vend, doc, date(2026, 11, 20), Decimal("86450.75"), "EUR", "VI-ENERGY-Q3")
        # SY30: supplier open item present in the subledger extract, GL document absent
        vend = next(p for p in self.partners["SY30"] if p.partner_id == "V30004")
        self.items.append(OpenItem("AP", "SY30", FISCAL_YEAR, "1900009901", 2, vend.partner_id, vend.name,
                                   date(2026, 11, 24), date(2026, 11, 24), date(2026, 12, 24), 30,
                                   Decimal("1846500.00"), "INR", Decimal("1846500.00"), "INR", "VI-90417"))
        # SY30: one line of a document missing from the line-item extract
        doc = self.post(sy30, "SA", date(2026, 11, 26), [
            {"account": "630000", "amount": Decimal("912400.00"), "cost_centre": "3020"},
            {"account": "220000", "amount": Decimal("-912400.00")}],
            reference="ACR-PLANT", text="Plant shutdown accrual", user="SYN_GLACC03", source="manual")
        self.extract_missing.add(("SY30", FISCAL_YEAR, doc, 2))

    def _close_tasks(self) -> None:
        late_history = {("SY10", "GL02"): {9: 2, 10: 1}, ("SY20", "IC01"): {9: 1, 10: 2},
                        ("SY10", "RC04"): {10: 1}, ("SY20", "MM01"): {10: 1}, ("SY30", "RC03"): {9: 1}}
        current = {
            "SY10": {"completed": ["AP01", "AR01", "MM01", "GL01", "GL03", "CO01", "RC02", "RC03"],
                     "in_progress": ["GL02", "RC01", "RC04"]},
            "SY20": {"completed": ["AP01", "AR01", "MM01", "GL01", "GL02", "GL03", "RC01", "RC02"],
                     "in_progress": ["CO01", "IC01", "RC03"]},
        }
        for cc in COMPANY_CODES:
            for p in EXPOSED_PERIODS:
                if cc.code == "SY30" and p == LAST_PERIOD:
                    continue      # planted: close-task source has no data
                end = period_bounds(FISCAL_YEAR, p)[1]
                tasks = []
                for key, name, phase, role, wd, deps, recon, ms in CLOSE_TEMPLATE:
                    due = add_working_days(end, wd)
                    if p < LAST_PERIOD:
                        late = late_history.get((cc.code, key), {}).get(p, 0)
                        status, done = "completed", (add_working_days(due, late) if late else due)
                    else:
                        cur = current[cc.code]
                        status = "completed" if key in cur["completed"] else "in_progress" if key in cur["in_progress"] else "not_started"
                        done = min(due, TODAY) if status == "completed" else None
                        if cc.code == "SY20" and key == "MM01":
                            done = add_working_days(due, 1)
                    tasks.append(CloseTask(cc.code, FISCAL_YEAR, p, key, name, phase, role, due, status, done, list(deps), recon, ms))
                self.close[(cc.code, FISCAL_YEAR, p)] = tasks


class MockFinanceAdapter(FinanceReadPort):
    source_system = "MOCK (synthetic data)"
    synthetic = True

    def __init__(self, dataset: Optional[SyntheticDataset] = None):
        self.ds = dataset or SyntheticDataset()

    def company_codes(self):
        return list(COMPANY_CODES)

    def gl_accounts(self, company_code):
        return list(CHART)

    def available_periods(self, company_code):
        return [(FISCAL_YEAR, p) for p in EXPOSED_PERIODS]

    def first_loaded_period(self, company_code):
        return (FISCAL_YEAR, FIRST_PERIOD)

    def period_totals(self, company_code, fiscal_year):
        agg: dict[tuple[str, int], list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
        for (cc, acct), bal in self.ds.opening.items():
            if cc == company_code:
                agg[(acct, 0)][0 if bal >= 0 else 1] += abs(bal)
        for l in self.ds.lines:
            if l.company_code == company_code and l.fiscal_year == fiscal_year:
                agg[(l.gl_account, l.period)][0 if l.dc == "S" else 1] += l.amount_local
        return [PeriodTotal(company_code, fiscal_year, a, p, d, c) for (a, p), (d, c) in sorted(agg.items())]

    def _visible(self, l: LineItem) -> bool:
        return (l.company_code, l.fiscal_year, l.doc_no, l.line_no) not in self.ds.extract_missing

    def line_items(self, company_code, fiscal_year, period):
        return [l for l in self.ds.lines if l.company_code == company_code and l.fiscal_year == fiscal_year
                and l.period == period and self._visible(l)]

    def open_item_account_lines(self, company_code, gl_account):
        return [l for l in self.ds.lines if l.company_code == company_code and l.gl_account == gl_account and self._visible(l)]

    def doc_headers(self, company_code, fiscal_year, period=None):
        return [h for h in self.ds.headers.values() if h.company_code == company_code and h.fiscal_year == fiscal_year
                and (period is None or h.period == period)]

    def document(self, company_code, fiscal_year, doc_no):
        hdr = self.ds.headers.get((company_code, fiscal_year, doc_no))
        return hdr, [l for l in self.ds.lines if l.company_code == company_code and l.fiscal_year == fiscal_year
                     and l.doc_no == doc_no and self._visible(l)]

    def subledger_items(self, company_code, kind):
        return [i for i in self.ds.items if i.company_code == company_code and i.kind == kind]

    def close_tasks(self, company_code, fiscal_year, period):
        return self.ds.close.get((company_code, fiscal_year, period))

    def exchange_rate(self, rate_set, from_currency, to_currency, on):
        if rate_set != RATE_SET or from_currency not in USD_PER or to_currency not in USD_PER:
            return None
        return self.ds.rate(from_currency, to_currency)

    def cost_centres(self, company_code):
        return dict(self.ds.cost_centres[company_code])

    def today(self):
        return TODAY

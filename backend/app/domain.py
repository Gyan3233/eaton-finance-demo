"""Domain records shared by adapters, calculations and agents.

Sign convention used everywhere in this code base:
  * line items carry a positive amount plus a debit/credit indicator
    ("S" = debit, "H" = credit), as an extraction interface would deliver them;
  * a *signed* amount is debit-positive, credit-negative;
  * open AR/AP items carry a positive amount for an invoice and a negative
    amount for a credit memo, from the point of view of the subledger.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

CURRENCY_DECIMALS = {"USD": 2, "EUR": 2, "INR": 2, "GBP": 2, "JPY": 0, "KWD": 3}


def q(amount: Decimal | int | str, currency: str) -> Decimal:
    """Round to the currency's minor unit, half-up."""
    places = CURRENCY_DECIMALS.get(currency, 2)
    return Decimal(amount).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def period_bounds(fiscal_year: int, period: int) -> tuple[date, date]:
    """Assumption A-01: fiscal year = calendar year, 12 periods."""
    start = date(fiscal_year, period, 1)
    nxt = date(fiscal_year + (period == 12), period % 12 + 1, 1)
    return start, nxt - timedelta(days=1)


def prior_period(fiscal_year: int, period: int) -> tuple[int, int]:
    return (fiscal_year - 1, 12) if period == 1 else (fiscal_year, period - 1)


def add_working_days(d: date, n: int, non_working_weekdays=(5, 6)) -> date:
    """n-th working day after d (n>=1). No holiday calendar: see assumption A-01/A-05."""
    cur, left = d, n
    while left > 0:
        cur += timedelta(days=1)
        if cur.weekday() not in non_working_weekdays:
            left -= 1
    return cur


@dataclass(frozen=True)
class CompanyCode:
    code: str
    name: str
    currency: str
    country: str


@dataclass(frozen=True)
class GLAccount:
    account: str
    name: str
    account_type: str            # "BS" | "PL"
    group: str                   # cash, receivables, inventory, payables, revenue, cogs, opex, clearing, equity, ...
    open_item_managed: bool = False
    reconciliation_for: Optional[str] = None   # "AR" | "AP"


@dataclass
class DocHeader:
    company_code: str
    fiscal_year: int
    doc_no: str
    doc_type: str
    posting_date: date
    document_date: date
    period: int
    reference: str
    header_text: str
    user: str
    source: str                  # "manual" | "interface"
    doc_currency: str


@dataclass
class LineItem:
    company_code: str
    fiscal_year: int
    period: int
    doc_no: str
    line_no: int
    gl_account: str
    dc: str                      # "S" debit | "H" credit
    amount_local: Decimal        # positive
    local_currency: str
    amount_doc: Decimal          # positive
    doc_currency: str
    posting_date: date
    cost_centre: Optional[str] = None
    profit_centre: Optional[str] = None
    customer: Optional[str] = None
    vendor: Optional[str] = None
    trading_partner: Optional[str] = None
    text: str = ""
    clearing_date: Optional[date] = None
    clearing_doc: Optional[str] = None

    @property
    def signed_local(self) -> Decimal:
        return self.amount_local if self.dc == "S" else -self.amount_local

    @property
    def signed_doc(self) -> Decimal:
        return self.amount_doc if self.dc == "S" else -self.amount_doc

    def ref(self) -> str:
        return f"{self.company_code}/{self.fiscal_year}/{self.doc_no}/{self.line_no:03d}"


@dataclass
class OpenItem:
    kind: str                    # "AR" | "AP"
    company_code: str
    fiscal_year: int
    doc_no: str
    line_no: int
    partner: str
    partner_name: str
    posting_date: date
    document_date: date
    due_date: date
    payment_terms_days: int
    amount_local: Decimal        # + invoice, - credit memo
    local_currency: str
    amount_doc: Decimal
    doc_currency: str
    reference: str = ""
    clearing_date: Optional[date] = None
    clearing_doc: Optional[str] = None

    def is_open_at(self, key_date: date) -> bool:
        return self.posting_date <= key_date and (self.clearing_date is None or self.clearing_date > key_date)

    def ref(self) -> str:
        return f"{self.company_code}/{self.fiscal_year}/{self.doc_no}/{self.line_no:03d}"


@dataclass
class PeriodTotal:
    company_code: str
    fiscal_year: int
    gl_account: str
    period: int                  # 0 = balance carried forward into the first loaded period
    debit: Decimal
    credit: Decimal


@dataclass
class CloseTask:
    company_code: str
    fiscal_year: int
    period: int
    task_key: str
    name: str
    phase: str
    owner_role: str
    due_date: date
    status: str                  # completed | in_progress | not_started
    completed_on: Optional[date] = None
    depends_on: list[str] = field(default_factory=list)
    is_reconciliation: bool = False
    milestone: Optional[str] = None


@dataclass
class Partner:
    partner_id: str
    name: str
    kind: str                    # customer | vendor
    company_code: str
    payment_terms_days: int


def to_plain(obj):
    """Dataclass -> JSON-friendly dict (Decimal and date become strings)."""
    if hasattr(obj, "__dataclass_fields__"):
        obj = asdict(obj)
    if isinstance(obj, dict):
        return {k: to_plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_plain(v) for v in obj]
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    return obj

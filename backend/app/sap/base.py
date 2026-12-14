"""SAP finance read port.

Agents and calculations depend only on this interface. It is deliberately
read-only: there is no method that posts, clears, pays or changes master data.
Concrete adapters (ECC, S/4HANA RISE, mock) translate whatever interface the
client approves (RFC/BAPI, Gateway OData, extracts, middleware) into these
calls. No SAP object names are assumed here.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from decimal import Decimal
from typing import Optional

from ..domain import CloseTask, CompanyCode, DocHeader, GLAccount, LineItem, OpenItem, PeriodTotal


class AdapterNotConfigured(RuntimeError):
    pass


class FinanceReadPort(ABC):
    source_system: str = "UNKNOWN"
    synthetic: bool = False

    @abstractmethod
    def company_codes(self) -> list[CompanyCode]: ...

    @abstractmethod
    def gl_accounts(self, company_code: str) -> list[GLAccount]: ...

    @abstractmethod
    def available_periods(self, company_code: str) -> list[tuple[int, int]]: ...

    @abstractmethod
    def first_loaded_period(self, company_code: str) -> tuple[int, int]: ...

    @abstractmethod
    def period_totals(self, company_code: str, fiscal_year: int) -> list[PeriodTotal]: ...

    @abstractmethod
    def line_items(self, company_code: str, fiscal_year: int, period: int) -> list[LineItem]: ...

    @abstractmethod
    def open_item_account_lines(self, company_code: str, gl_account: str) -> list[LineItem]:
        """All lines (open and cleared) on an open-item-managed GL account."""

    @abstractmethod
    def doc_headers(self, company_code: str, fiscal_year: int, period: Optional[int] = None) -> list[DocHeader]: ...

    @abstractmethod
    def document(self, company_code: str, fiscal_year: int, doc_no: str) -> tuple[Optional[DocHeader], list[LineItem]]: ...

    @abstractmethod
    def subledger_items(self, company_code: str, kind: str) -> list[OpenItem]:
        """All AR or AP items, open and cleared. Owned by O2C / P2P contracts."""

    @abstractmethod
    def close_tasks(self, company_code: str, fiscal_year: int, period: int) -> Optional[list[CloseTask]]:
        """None when no close-task source holds data for this period."""

    @abstractmethod
    def exchange_rate(self, rate_set: str, from_currency: str, to_currency: str, on: date) -> Optional[Decimal]: ...

    @abstractmethod
    def cost_centres(self, company_code: str) -> dict[str, str]: ...

    @abstractmethod
    def today(self) -> date:
        """Reference date for 'now' (fixed in the mock so results are reproducible)."""

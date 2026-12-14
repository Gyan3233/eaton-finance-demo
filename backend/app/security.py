"""Authentication and authorisation.

Two checks run before any tool executes: the caller's role must include the
tool, and the caller must be assigned the company code. Both are enforced in
the tool executor, so they apply equally to the UI, the agents, and any future
Joule or MCP caller.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

GL = ["get_gl_balance_summary", "analyse_gl_movements", "identify_unusual_postings", "get_open_reconciliation_items",
      "get_gl_line_items", "get_accounting_document", "analyse_cost_centre_movements", "get_financial_exceptions"]
CLOSE = ["get_financial_close_status", "identify_overdue_close_tasks"]
CASH = ["get_receivables_summary", "get_payables_summary", "calculate_expected_cash_inflows",
        "calculate_expected_cash_outflows", "generate_working_capital_summary"]

ROLE_TOOLS: dict[str, set[str]] = {
    "Finance Analyst": set(GL + CLOSE + CASH) | {"record_exception_review"},
    "Finance Manager": set(GL + CLOSE + CASH) | {"view_audit_log", "view_rules", "record_exception_review", "maintain_exchange_rates"},
    "Approver": set(GL + CLOSE + CASH) | {"record_exception_review"},
    "Business User": {"get_financial_close_status"},
    "Procurement User": {"get_payables_summary", "calculate_expected_cash_outflows"},
    "SAP Integration Administrator": {"view_rules"},
    "Platform Administrator": {"view_audit_log", "view_rules", "maintain_exchange_rates"},
}


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass(frozen=True)
class User:
    user_id: str
    name: str
    role: str
    company_codes: frozenset[str]

    def can(self, permission: str) -> bool:
        return permission in ROLE_TOOLS.get(self.role, set())


def _demo_users() -> dict:
    path = os.environ.get("DEMO_USERS_PATH") or Path(__file__).resolve().parents[1] / "config" / "users.demo.json"
    return json.loads(Path(path).read_text())["users"]


def demo_users() -> dict:
    return _demo_users()


def authenticate(headers) -> User:
    mode = os.environ.get("AUTH_MODE", "demo")
    if mode != "demo":
        raise AuthError(501, "auth_not_configured",
                        "AUTH_MODE is not 'demo' and no identity provider integration is configured yet.")
    uid = headers.get("x-demo-user")
    if not uid:
        raise AuthError(401, "unauthenticated", "Missing X-Demo-User header.")
    u = _demo_users().get(uid)
    if not u:
        raise AuthError(401, "unauthenticated", "Unknown demo user.")
    return User(uid, u["name"], u["role"], frozenset(u["company_codes"]))


def authorise(user: User, permission: str, company_code: str | None = None) -> None:
    if not user.can(permission):
        raise AuthError(403, "forbidden_tool", f"Role '{user.role}' is not permitted to use '{permission}'.")
    if company_code is not None and company_code not in user.company_codes:
        raise AuthError(403, "forbidden_company_code", f"User is not assigned company code {company_code}.")
